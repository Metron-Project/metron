"""The review queue, changeset pages and review actions."""

from dataclasses import dataclass
from datetime import timedelta
from io import BytesIO

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.contenttypes.prefetch import GenericPrefetch
from django.contrib.messages.constants import DEFAULT_TAGS
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied
from django.db.models import Case, Prefetch, When
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext as _, ngettext
from django.views import View
from django.views.generic import DetailView, ListView
from django_htmx.http import HttpResponseClientRefresh
from PIL import Image

from comicsdb.models import Issue
from moderation import conf, diff, flags, held, notifications, permissions, review, scoring
from moderation.forms import (
    FlagForm,
    QueueFilterForm,
    ResolveFlagForm,
    ReviewCommentForm,
    error_messages,
)
from moderation.models import (
    ChangeSet,
    ContributorProfile,
    Flag,
    ReviewComment,
    ScoreEvent,
)
from moderation.services import (
    reviewable_changesets,
    root_content_types,
    tier_from_scores,
    tier_progress,
)

#: Changeset targets are shown by name; issue names include their series.
TARGET_PREFETCH = GenericPrefetch(
    "content_object", [Issue.objects.select_related("series__series_type")]
)


@dataclass(frozen=True)
class Feedback:
    """A message shown in an HTMX response, as ``partials/messages.html`` expects one."""

    tags: str
    message: str

    def __str__(self):
        return self.message


class ModerationEnabledMixin:
    """404 while the review system is switched off (``settings.MODERATION_ENABLED``)."""

    def dispatch(self, request, *args, **kwargs):
        if not conf.enabled():
            raise Http404
        return super().dispatch(request, *args, **kwargs)


class ReviewQueueView(ModerationEnabledMixin, LoginRequiredMixin, UserPassesTestMixin, ListView):
    """Pending changes the user may review: held changes first, then Publisher, Series and
    Imprint changes, then the oldest.
    """

    template_name = "moderation/queue.html"
    context_object_name = "changesets"
    paginate_by = 25

    def test_func(self):
        return permissions.for_request(self.request).is_reviewer

    @cached_property
    def filter_form(self):
        return QueueFilterForm(self.request.GET or None)

    @cached_property
    def filtered(self):
        """Whether a filter narrows the queue: a blank form submitted, or only a page
        number, filters nothing.
        """
        form = self.filter_form
        return form.is_bound and form.is_valid() and any(form.cleaned_data.values())

    def get_queryset(self):
        queryset = (
            reviewable_changesets(self.request.user, permissions.for_request(self.request).tier)
            .select_related("contributor", "content_type")
            .prefetch_related(TARGET_PREFETCH)
        )
        form = self.filter_form
        if form.is_bound and form.is_valid():
            data = form.cleaned_data
            if data["mode"]:
                queryset = queryset.filter(mode=data["mode"])
            if data["model"]:
                queryset = queryset.filter(
                    content_type__app_label="comicsdb", content_type__model=data["model"]
                )
            if data["contributor"]:
                queryset = queryset.filter(contributor__username__iexact=data["contributor"])
            if data["age"]:
                cutoff = timezone.now() - timedelta(days=int(data["age"]))
                queryset = queryset.filter(created_on__lte=cutoff)
        # Held changes first: nothing of them is live until they are reviewed.
        held_first = Case(When(mode=ChangeSet.Mode.HELD, then=0), default=1)
        return queryset.order_by(held_first, "-high_impact", "created_on", "pk")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["filter_form"] = self.filter_form
        context["filtered"] = self.filtered
        user_permissions = permissions.for_request(self.request)
        if user_permissions.can_resolve_any:
            context["open_flags"] = flags.resolvable_flags(
                self.request.user, user_permissions.tier
            ).count()
        return context


class ChangeSetMixin(ModerationEnabledMixin, LoginRequiredMixin):
    """Loads the changeset, for those who may see it (``permissions.can_view``): its
    contributor and reviewer, those who may review its model, and, once it has been
    reviewed, anyone who may flag it. Views that act on it check their own permission
    as well (e.g. ``permissions.can_comment``, ``can_review``).
    """

    def get_changeset(self):
        changeset = get_object_or_404(
            ChangeSet.objects.select_related(
                "contributor", "content_type", "reviewer", "reverted_by"
            ),
            pk=self.kwargs["pk"],
        )
        if not permissions.for_request(self.request).can_view(changeset):
            raise PermissionDenied
        return changeset


def review_panel_context(
    changeset, user_permissions, objects=None, held_diff=None, reject_form=None
):
    """Context for the review panel: the changeset's status and the actions the user of
    ``user_permissions`` (their request's ``Permissions``) can take on it.

    ``objects`` (a live changeset's ``diff.object_changes``) and ``held_diff`` (a held
    one's ``held.describe``) are computed if needed and not given. ``reject_form`` is a
    refused rejection's form, shown again so the reviewer keeps what they wrote.
    """
    reviewable = user_permissions.can_review(changeset)
    context = {
        "changeset": changeset,
        "can_review": reviewable,
        "can_withdraw": user_permissions.can_withdraw(changeset),
        "seen_refs": len(changeset.history_refs),
    }
    if changeset.mode == ChangeSet.Mode.HELD:
        if reviewable:
            if held_diff is None:
                held_diff = held.describe(changeset)
            context["problems"] = held_diff.problems
            context["reject_form"] = reject_form or ReviewCommentForm(prefix="reject")
    elif reviewable:
        if objects is None:
            objects = diff.object_changes(changeset)
        context["points"] = scoring.score_changes(changeset, objects)
        context["conflicts"] = [changes for changes in objects if changes.conflicted]
    return context


def comments_context(changeset, user_permissions, form=None):
    return {
        "changeset": changeset,
        "comments": changeset.comments.select_related("author", "guideline"),
        "comment_form": form or ReviewCommentForm(),
        "can_comment": user_permissions.can_comment(changeset),
    }


def flags_context(changeset, user_permissions, flag_form=None):
    """Context for the flags section: the changeset's flags, what the user of
    ``user_permissions`` may flag, and which flags they may resolve.
    """
    changeset_flags = list(changeset.flags.select_related("reporter", "resolved_by"))
    for flag in changeset_flags:
        flag.changeset = changeset
        flag.resolvable = user_permissions.can_resolve(flag)
        flag.revertible = flag.resolvable and flags.can_revert(flag)
    targets = user_permissions.flaggable_targets(changeset)
    return {
        "flags": changeset_flags,
        "flag_form": flag_form or (FlagForm(targets=targets) if targets else None),
        "can_revert_flagged": user_permissions.can_revert_flagged(changeset),
    }


class ChangeSetDetailView(ChangeSetMixin, DetailView):
    """A changeset's net changes, its review panel and its comments."""

    template_name = "moderation/changeset_detail.html"
    context_object_name = "changeset"

    def get_object(self, queryset=None):
        try:
            return self.get_changeset()
        except PermissionDenied:
            # Someone who has lost access since (e.g. demoted below the tier that
            # reviews it) still has their notifications about it marked read, or
            # nothing would ever clear them but "Mark all as read".
            changeset = ChangeSet.objects.filter(pk=self.kwargs["pk"]).first()
            if changeset is not None:
                notifications.mark_read_on(self.request, changeset)
            raise

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        changeset = self.object
        user_permissions = permissions.for_request(self.request)
        objects = held_diff = None
        context["records"], context["hidden_records"] = [], 0
        # A stale content type (its model removed or renamed) has nothing left to show.
        model_exists = changeset.content_type.model_class() is not None
        if model_exists and (changeset.mode == ChangeSet.Mode.LIVE or changeset.history_refs):
            # A held change, once approved, has the history records its replay wrote.
            objects = diff.object_changes(changeset)
            context["records"], context["hidden_records"] = diff.describe(changeset, objects)
        elif (
            model_exists
            and changeset.mode == ChangeSet.Mode.HELD
            and changeset.status != ChangeSet.Status.APPROVED
        ):
            # Waiting, or rejected or withdrawn: what it proposes, or proposed.
            held_diff = context["held_diff"] = held.describe(changeset)
        context.update(review_panel_context(changeset, user_permissions, objects, held_diff))
        context.update(comments_context(changeset, user_permissions))
        context.update(flags_context(changeset, user_permissions))
        context["is_reviewer"] = user_permissions.is_reviewer
        # Seen now. Before the page renders, so the navbar's unread count includes it.
        notifications.mark_read_on(self.request, changeset)
        return context


class PendingFileView(ChangeSetMixin, View):
    """Serve an image a held change uploaded, while it waits for review: it is in the
    private pending storage, so has no public URL. Shown to those who may see the change.
    """

    def get(self, request, pk, name):
        changeset = self.get_changeset()
        path = changeset.files.get(name)
        if changeset.status != ChangeSet.Status.PENDING or path is None:
            raise Http404
        # Read whole (uploads are size-limited), so a decision deleting the file can't
        # break the response halfway, as an object storage's lazy streaming would.
        try:
            with held.pending_storage().open(path, "rb") as stored:
                content = stored.read()
        except FileNotFoundError:
            raise Http404 from None
        # Served as the type Pillow detects, not the one the name suggests: every upload
        # was validated as an image, under any extension Pillow knows.
        try:
            with Image.open(BytesIO(content)) as image:
                content_type = Image.MIME.get(image.format)
        except OSError, ValueError:
            content_type = None
        if content_type is None:
            raise Http404
        response = HttpResponse(content, content_type=content_type)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        # Revalidated each time: once the change is decided, the file is gone.
        response.headers["Cache-Control"] = "private, no-cache"
        return response


class ReviewActionView(ChangeSetMixin, View):
    """POST a review decision. Reloads the page on success, the result in its messages;
    refused, answers HTMX with the review panel and why.
    """

    def act(self, changeset, user, seen_refs):
        """Make the decision; return ``[(level, message), ...]`` for the reviewer."""
        raise NotImplementedError

    def post(self, request, pk):
        changeset = self.get_changeset()
        # Acting on the page: its notifications have been seen.
        notifications.mark_read_on(request, changeset)
        try:
            seen_refs = int(request.POST["seen_refs"])
        except KeyError, ValueError:
            # Without it, a decision could cover edits the reviewer hasn't seen.
            seen_refs = -1
        try:
            feedback = self.act(changeset, request.user, seen_refs)
        except review.StaleReviewError as exc:
            # The changes on the page are out of date: show the reviewer the new ones
            # rather than just the panel, which would let a second click decide them.
            messages.warning(request, str(exc))
            if request.htmx:
                return HttpResponseClientRefresh()
            return redirect("moderation:detail", pk=changeset.pk)
        except review.ReviewError as exc:
            feedback = [(messages.ERROR, str(exc))]
        else:
            # A decision changes the rest of the page too (a rejection adds its comment,
            # an approved held change shows what was saved, the flags section opens), so
            # the page is reloaded, its result shown with the site's other messages.
            for level, text in feedback:
                messages.add_message(request, level, text)
            if request.htmx:
                return HttpResponseClientRefresh()
            return redirect("moderation:detail", pk=changeset.pk)
        # Refused: answer with the panel and why, keeping a refused rejection's form.
        # Reload it: another reviewer may have decided it in the meantime.
        changeset.refresh_from_db()
        if request.htmx:
            context = review_panel_context(
                changeset,
                permissions.for_request(request),
                reject_form=getattr(self, "reject_form", None),
            )
            if seen_refs >= 0:
                # Keep what the reviewer has seen: the changes on the page aren't
                # reloaded, so a newer count would let a second click decide edits made
                # since, which they haven't seen.
                context["seen_refs"] = seen_refs
            context["feedback"] = [Feedback(DEFAULT_TAGS[level], text) for level, text in feedback]
            return render(request, "moderation/partials/review_panel.html", context)
        for level, text in feedback:
            messages.add_message(request, level, text)
        return redirect("moderation:detail", pk=changeset.pk)


class ApproveView(ReviewActionView):
    def act(self, changeset, user, seen_refs):
        points = review.approve(changeset, user, seen_refs)
        if not points:
            return [(messages.SUCCESS, _("Approved."))]
        return [
            (
                messages.SUCCESS,
                ngettext(
                    "Approved. %(contributor)s earned %(points)d point.",
                    "Approved. %(contributor)s earned %(points)d points.",
                    points,
                )
                % {"contributor": changeset.contributor, "points": points},
            )
        ]


class RejectView(ReviewActionView):
    def act(self, changeset, user, seen_refs):
        # Kept, so a refused rejection's panel shows what the reviewer wrote.
        form = self.reject_form = ReviewCommentForm(self.request.POST, prefix="reject")
        if not form.is_valid():
            if set(form.errors) == {NON_FIELD_ERRORS}:
                # The form's clean: neither a comment nor a guideline.
                raise review.ReviewError(
                    _("Say why it is rejected: write a comment or pick a guideline.")
                )
            # A field's error, e.g. a guideline deactivated since the page loaded.
            raise review.ReviewError(" ".join(error_messages(form)))
        review.reject(changeset, user, form.cleaned_data["body"], form.cleaned_data["guideline"])
        return [(messages.SUCCESS, _("Rejected."))]


class WithdrawView(ReviewActionView):
    def act(self, changeset, user, seen_refs):
        review.withdraw(changeset, user)
        return [(messages.SUCCESS, _("Withdrawn."))]


class RevertView(ReviewActionView):
    def act(self, changeset, user, seen_refs):
        warnings = review.revert_changeset(changeset, user, seen_refs)
        return [
            (messages.SUCCESS, _("Reverted.")),
            *[(messages.WARNING, warning) for warning in warnings],
        ]


class CommentView(ChangeSetMixin, View):
    """POST a review comment; answers HTMX with the updated comment list."""

    def post(self, request, pk):
        changeset = self.get_changeset()
        user_permissions = permissions.for_request(request)
        if not user_permissions.can_comment(changeset):
            raise PermissionDenied
        # Commenting on the page: its notifications have been seen.
        notifications.mark_read_on(request, changeset)
        form = ReviewCommentForm(request.POST)
        if form.is_valid():
            review.add_comment(
                changeset, request.user, form.cleaned_data["body"], form.cleaned_data["guideline"]
            )
            form = None
        elif not request.htmx:
            # The redirect drops the form, so every error goes in a message: a field's
            # (e.g. a guideline deactivated since the page loaded) named by its label.
            for error in error_messages(form):
                messages.error(request, error)
        if request.htmx:
            return render(
                request,
                "moderation/partials/comments.html",
                comments_context(changeset, user_permissions, form),
            )
        return redirect("moderation:detail", pk=changeset.pk)


class FlagView(ChangeSetMixin, View):
    """POST a flag on a changeset's change or review decision."""

    def post(self, request, pk):
        changeset = self.get_changeset()
        user_permissions = permissions.for_request(request)
        targets = user_permissions.flaggable_targets(changeset)
        form = FlagForm(request.POST, targets=targets)
        if not targets:
            # Not the form's "Select a valid choice": say why, as file_flag would.
            messages.error(request, flags.refusal(request.user, changeset, user_permissions.tier))
        elif not form.is_valid():
            for error in error_messages(form):
                messages.error(request, error)
        else:
            try:
                flags.file_flag(
                    changeset,
                    request.user,
                    form.cleaned_data["target"],
                    form.cleaned_data["reason"],
                )
            except flags.FlagError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, _("Flagged. A senior reviewer will look at it."))
        return redirect("moderation:detail", pk=changeset.pk)


class ResolveFlagView(ModerationEnabledMixin, LoginRequiredMixin, View):
    """POST a flag's resolution: uphold (optionally reverting the change) or dismiss."""

    def post(self, request, pk):
        flag = get_object_or_404(Flag.objects.select_related("changeset"), pk=pk)
        if not permissions.for_request(request).can_resolve(flag):
            if flag.is_open:
                raise PermissionDenied
            messages.error(request, _("This flag has already been resolved."))
            return redirect("moderation:detail", pk=flag.changeset_id)
        form = ResolveFlagForm(request.POST)
        if not form.is_valid():
            for error in error_messages(form):
                messages.error(request, error)
            return redirect("moderation:detail", pk=flag.changeset_id)
        upheld = form.cleaned_data["decision"] == "uphold"
        try:
            warnings = flags.resolve(
                flag,
                request.user,
                upheld=upheld,
                note=form.cleaned_data["note"],
                revert=upheld and form.cleaned_data["revert"],
            )
        except flags.FlagError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, _("Flag upheld.") if upheld else _("Flag dismissed."))
            for warning in warnings:
                messages.warning(request, warning)
        return redirect("moderation:detail", pk=flag.changeset_id)


class RevertFlaggedView(ChangeSetMixin, View):
    """POST: revert an approved change a flag was upheld on, which wasn't reverted then."""

    def post(self, request, pk):
        changeset = self.get_changeset()
        try:
            warnings = flags.revert_flagged(changeset, request.user)
        except flags.FlagError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, _("Reverted."))
            for warning in warnings:
                messages.warning(request, warning)
        return redirect("moderation:detail", pk=changeset.pk)


class FlagQueueView(ModerationEnabledMixin, LoginRequiredMixin, UserPassesTestMixin, ListView):
    """Open flags the user may resolve, oldest first."""

    template_name = "moderation/flag_queue.html"
    context_object_name = "flags"
    paginate_by = 25

    def test_func(self):
        return permissions.for_request(self.request).can_resolve_any

    def get_queryset(self):
        return (
            flags.resolvable_flags(self.request.user, permissions.for_request(self.request).tier)
            .select_related("reporter")
            .prefetch_related(
                Prefetch(
                    "changeset",
                    ChangeSet.objects.select_related(
                        "content_type", "contributor", "reviewer"
                    ).prefetch_related(TARGET_PREFETCH),
                )
            )
            .order_by("created_on", "pk")
        )


class MyContributionsView(ModerationEnabledMixin, LoginRequiredMixin, ListView):
    """The user's tier, points and accuracy, progress to the next tier, score ledger, and
    their changesets with their status and comments.
    """

    template_name = "moderation/mine.html"
    context_object_name = "changesets"
    paginate_by = 25
    #: How many of the newest ledger entries to show.
    ledger_size = 50

    def get_queryset(self):
        return (
            # A changeset whose model is gone can't be loaded by name (TARGET_PREFETCH),
            # and has nothing left to show.
            ChangeSet.objects.filter(
                contributor=self.request.user, content_type__in=root_content_types()
            )
            .select_related("content_type", "reviewer", "reverted_by")
            .prefetch_related(
                TARGET_PREFETCH,
                Prefetch(
                    "comments",
                    ReviewComment.objects.select_related("author", "guideline"),
                ),
            )
            .order_by("-created_on", "-pk")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        # A read: don't create a profile for someone who has never been scored. One that
        # doesn't exist yet scores like a new one.
        profile = ContributorProfile.objects.filter(user=user).first() or ContributorProfile(
            user=user
        )
        # From the profile just loaded, and shared with the rest of the page (the navbar),
        # so the tier isn't looked up again.
        tier = tier_from_scores(user, profile.points, profile.accuracy)
        permissions.for_request(self.request).set_tier(tier)
        ledger = list(
            ScoreEvent.objects.filter(user=user)
            .select_related("changeset")
            .order_by("-created_on", "-pk")[: self.ledger_size + 1]
        )
        context.update(
            {
                "profile": profile,
                "tier": tier,
                "progress": tier_progress(profile.points, profile.accuracy, tier),
                "ledger": ledger[: self.ledger_size],
                "ledger_size": self.ledger_size,
                # One more than is shown was fetched, to tell whether there are older ones.
                "ledger_truncated": len(ledger) > self.ledger_size,
                "bonus_every": conf.get("ACCURACY_BONUS_EVERY"),
            }
        )
        # The tier changes are shown here, so they are seen now.
        notifications.mark_read_on(self.request)
        return context


class NotificationListView(ModerationEnabledMixin, LoginRequiredMixin, ListView):
    """The user's review notifications, newest first; unread ones are highlighted."""

    template_name = "moderation/notifications.html"
    context_object_name = "notifications"
    paginate_by = 25

    def get_queryset(self):
        return (
            # Not those on changesets whose model is gone (TARGET_PREFETCH can't load
            # them), as the unread counts don't count them.
            notifications.visible(self.request.user)
            .select_related("actor")
            .prefetch_related(
                Prefetch(
                    "changeset",
                    ChangeSet.objects.select_related("content_type").prefetch_related(
                        TARGET_PREFETCH
                    ),
                )
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for notification in context["notifications"]:
            notification.message = notifications.message(notification)
            notification.link = notifications.url(notification)
        return context


class MarkNotificationsReadView(ModerationEnabledMixin, LoginRequiredMixin, View):
    """POST: mark all the user's notifications read."""

    def post(self, request):
        notifications.mark_read(request.user)
        return redirect("moderation:notifications")
