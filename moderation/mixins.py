"""Hold the website's creates and edits for review."""

from django import forms
from django.contrib import messages
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _

from moderation import conf, held, review


class ModerationMixin:
    """For the create and update views of the reviewed models (``FormsetEditMixin``
    views): hold the contributor's change for review when ``edit_mode`` says so.

    Put it first among the view's bases. A held change is validated like a live one,
    then stored (``held.submit``) instead of saved: ``post`` handles it, so the view's own
    ``form_valid``, which saves, never runs.

    An update view also refuses to open its form, to anyone, while the object has a held
    change waiting: approving it would overwrite the new edit, or the new edit would make
    it stale. Its form carries when the object had last been edited when it was opened
    (``held.BASE_FIELD``), so a held change can't undo an edit saved meanwhile.
    """

    pending_template_name = "moderation/change_pending.html"

    def get(self, request, *args, **kwargs):
        if (response := self._refuse_if_pending()) is not None:
            return response
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if (response := self._refuse_if_pending()) is not None:
            return response
        if not held.is_held(request.user, self.model):
            return super().post(request, *args, **kwargs)
        # As BaseCreateView.post and BaseUpdateView.post do, then hold the change.
        self.object = None if self.creates_object else self.get_object()
        form = self.get_form()
        if not form.is_valid():
            return self.form_invalid(form)
        return self.hold(form)

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if not self.creates_object and conf.enabled():
            form.fields[held.BASE_FIELD] = forms.CharField(
                widget=forms.HiddenInput, required=False, initial=held.sign_base(self.object)
            )
        return form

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
                "can_view_change": review.can_view(self.request.user, changeset),
            },
        )

    def hold(self, form):
        """Store the change in ``form`` and its formsets for review, if they validate."""
        formsets = self.get_formsets(self.request.POST, self.request.FILES)
        if not self.formsets_valid(form, formsets):
            return self.render_to_response(self.get_context_data(form=form, **formsets))
        changed = [name for name in form.changed_data if name != held.BASE_FIELD]
        if not self.creates_object and not (
            changed or any(formset.has_changed() for formset in formsets.values())
        ):
            # Held, it would block the object's edit form until a reviewer decided it.
            form.add_error(None, _("You haven't changed anything."))
            return self.render_to_response(self.get_context_data(form=form, **formsets))
        try:
            changeset = held.submit(self, form, formsets)
        except held.PendingChangeError:
            form.add_error(
                None, _("Someone else has just submitted a change to this. Try again later.")
            )
            return self.render_to_response(self.get_context_data(form=form, **formsets))
        except held.EditedSinceLoadedError:
            form.add_error(
                None,
                _(
                    "Someone else has edited this since you opened the form. Open it again "
                    "to see their changes, then make yours."
                ),
            )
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
