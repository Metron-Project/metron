"""Hold the website's creates and edits for review."""

from django import forms
from django.contrib import messages
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy

from moderation import conf, held, permissions

#: Why a submitted edit form is refused when the object was edited after it was opened.
EDITED_SINCE_MESSAGE = gettext_lazy(
    "Someone else has edited this since you opened the form. Open it again to see their "
    "changes, then make yours."
)

#: Why a submitted edit form isn't saved while the user's own change to it waits for review.
OWN_PENDING_MESSAGE = gettext_lazy("You've already submitted a change to this for review.")

#: Why a submitted edit form isn't saved while someone else's change to it waits for review.
OTHER_PENDING_MESSAGE = gettext_lazy(
    "Someone else has just submitted a change to this. Try again later."
)


class ModerationMixin:
    """For the create and update views of the reviewed models (``FormsetEditMixin``
    views): hold the contributor's change for review when ``edit_mode`` says so.

    Put it first among the view's bases. A held change is validated like a live one,
    then stored (``held.submit``) instead of saved: ``post`` handles it, so the view's own
    ``form_valid``, which saves, never runs.

    An update view also refuses to open its form, to anyone, while the object has a held
    change waiting: approving it would overwrite the new edit, or the new edit would make
    it stale. Its form carries when the object had last been edited when it was opened
    (``held.BASE_FIELD``), so neither a held change nor a live edit submitted from it
    can undo an edit saved meanwhile. A form submitted while a change is waiting is shown
    again with what was typed, or, if the change is the user's own (e.g. Back and Save
    again), they are sent to the object.
    """

    pending_template_name = "moderation/change_pending.html"

    def get(self, request, *args, **kwargs):
        if (response := self._refuse_if_pending()) is not None:
            return response
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if (response := self._refuse_pending_post()) is not None:
            return response
        if not held.is_held(permissions.for_request(request), self.model):
            try:
                return super().post(request, *args, **kwargs)
            except held.EditedSinceLoadedError:
                # Raised by save_forms, inside the view's transaction: nothing was saved.
                # The form shown again keeps its old base on purpose, so saving it again
                # is refused too: it still holds the values from before the other edit,
                # which it would undo. The user has to open the form again to see them.
                form = self.get_form()
                form.is_valid()
                form.add_error(None, str(EDITED_SINCE_MESSAGE))
                return self.form_invalid(form)
        # As BaseCreateView.post and BaseUpdateView.post do, then hold the change.
        self.object = None if self.creates_object else self.get_object()
        form = self.get_form()
        if not form.is_valid():
            return self.form_invalid(form)
        return self.hold(form)

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if not self.creates_object and conf.enabled():
            # A bound form shows the base it was submitted with, never the initial one,
            # so only an unbound form (opening it) reads, and locks, the object.
            form.fields[held.BASE_FIELD] = forms.CharField(
                widget=forms.HiddenInput,
                required=False,
                initial=None if form.is_bound else held.sign_base(self.object),
            )
        return form

    def save_forms(self, form, formsets, user):
        """Save a live edit, unless the object was edited after its form was opened (by
        someone else's edit, or an approved held change), which saving it would undo:
        then raise ``held.EditedSinceLoadedError`` (``post`` shows it on the form). The
        user's own edits since don't count, e.g. from a double-clicked Save.

        Checked in the view's save transaction with the object's rows locked
        (``held.lock_object``), so no edit can commit between the check and the save.
        Not when replaying an approved held change: that view has no request, and its
        staleness was checked by the review.
        """
        request = getattr(self, "request", None)
        if request is not None and not self.creates_object and conf.enabled():
            held.lock_object(type(self.object), self.object.pk)
            if held.edited_since_loaded(request.POST, self.object, request.user):
                raise held.EditedSinceLoadedError
        return super().save_forms(form, formsets, user)

    def _refuse_pending_post(self):
        """Don't save a submitted edit form while a change to its object is waiting."""
        if self.creates_object or not conf.enabled():
            return None
        self.object = self.get_object()
        changeset = held.pending_change(self.object)
        if changeset is None:
            return None
        if changeset.contributor_id == self.request.user.pk:
            messages.info(self.request, str(OWN_PENDING_MESSAGE))
            return HttpResponseRedirect(self.object.get_absolute_url())
        # Shown again, so what they typed isn't lost. It keeps its old base, so once the
        # change is approved, saving it again is refused as edited since.
        form = self.get_form()
        form.is_valid()
        form.add_error(None, str(OTHER_PENDING_MESSAGE))
        return self.form_invalid(form)

    def _refuse_if_pending(self):
        if self.creates_object or not conf.enabled():
            return None
        obj = self.get_object()
        changeset = held.pending_change(obj)
        if changeset is None:
            return None
        return render(
            self.request,
            self.pending_template_name,
            {
                "object": obj,
                "changeset": changeset,
                "can_view_change": permissions.for_request(self.request).can_view(changeset),
            },
        )

    def hold(self, form):
        """Store the change in ``form`` and its formsets for review, if they validate."""
        formsets = self.get_formsets(self.request.POST, self.request.FILES)
        if not self.formsets_valid(form, formsets):
            return self.render_to_response(self.get_context_data(form=form, **formsets))
        try:
            changeset = self._submit(form, formsets)
        except _RefusedError as refused:
            if refused.redirect_to:
                messages.info(self.request, refused.message)
                return HttpResponseRedirect(refused.redirect_to)
            form.add_error(None, refused.message)
            return self.render_to_response(self.get_context_data(form=form, **formsets))
        if self.creates_object:
            messages.success(
                self.request,
                _(
                    "Submitted for review. It will be added once a reviewer approves it, "
                    "and can't be linked to until then."
                ),
            )
            return HttpResponseRedirect(reverse("moderation:detail", args=[changeset.pk]))
        messages.success(
            self.request,
            _("Submitted for review. Your change will show here once a reviewer approves it."),
        )
        return HttpResponseRedirect(self.object.get_absolute_url())

    def _submit(self, form, formsets):
        """``held.submit`` the validated change; raise ``_RefusedError`` if it isn't held."""
        changed = [name for name in form.changed_data if name != held.BASE_FIELD]
        if not self.creates_object and not (
            changed or any(formset.has_changed() for formset in formsets.values())
        ):
            # Held, it would block the object's edit form until a reviewer decided it.
            raise _RefusedError(_("You haven't changed anything."))
        try:
            return held.submit(self, form, formsets)
        except held.PendingChangeError as exc:
            pending = held.pending_change(self.object)
            if pending is not None and pending.contributor_id == self.request.user.pk:
                # Their own, e.g. a double-clicked Save.
                raise _RefusedError(
                    str(OWN_PENDING_MESSAGE),
                    redirect_to=self.object.get_absolute_url(),
                ) from exc
            raise _RefusedError(str(OTHER_PENDING_MESSAGE)) from exc
        except held.DuplicateChangeError as exc:
            # Their own, e.g. a double-clicked Save.
            raise _RefusedError(
                _("You've already submitted this for review."),
                redirect_to=reverse("moderation:detail", args=[exc.changeset.pk]),
            ) from exc
        except held.FormOutOfDateError as exc:
            raise _RefusedError(
                _("This form is out of date. Open it again, then make your change.")
            ) from exc
        except held.EditedSinceLoadedError as exc:
            raise _RefusedError(str(EDITED_SINCE_MESSAGE)) from exc


class _RefusedError(Exception):
    """A change ``ModerationMixin`` won't hold: ``message`` says why. With
    ``redirect_to``, it is shown on that page; otherwise on the form.
    """

    def __init__(self, message, *, redirect_to=None):
        super().__init__(message)
        self.message = message
        self.redirect_to = redirect_to
