from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404
from django.utils.functional import cached_property
from django.views.generic import ListView

from comicsdb import history_diff
from comicsdb.models.attribution import Attribution
from moderation import permissions
from moderation.history import attach_reviews

#: ``related_histories`` entry for the source attributions every catalog model can have.
ATTRIBUTION_HISTORY = (Attribution, "content_object", "source")


class HistoryListView(LoginRequiredMixin, ListView):
    """Generic view to display edit history for models with django-simple-history.

    The timeline merges the object's history with its children's (``related_histories``)
    and shows each edit as one entry (see ``comicsdb.history_diff.merge_records``).
    """

    template_name = "comicsdb/history_list.html"
    paginate_by = 25
    context_object_name = "history_list"
    #: ``(child_model, fk_name)`` or ``(child_model, fk_name, label_field)`` entries whose
    #: history is merged into this object's timeline, e.g. ``[(Credits, "issue", "creator")]``.
    #: See ``comicsdb.history_diff`` for what each part means.
    related_histories = ()
    #: An object's records by the same user this close together are shown as one change,
    #: e.g. a credit's save followed by its role updates.
    merge_window = history_diff.DEFAULT_MERGE_WINDOW

    @cached_property
    def obj(self):
        """The object whose history is shown, loaded once.

        Loaded on first use rather than in ``setup()``, which runs before
        ``LoginRequiredMixin`` checks the login: an anonymous visitor is sent to log in
        without a query, whether or not the slug exists.
        """
        return get_object_or_404(self.model, slug=self.kwargs["slug"])

    def get_queryset(self):
        """Return the object's and its children's history (deleted children included) as a
        list of merged edits, newest first.
        """
        records = history_diff.collect_records(self.obj, self.related_histories)
        return history_diff.merge_records(records, self.merge_window)

    def get_context_data(self, **kwargs):
        """
        Add the object and delta information to the context.
        Computing deltas only for the current page is more efficient.
        """
        context = super().get_context_data(**kwargs)
        context["object"] = self.obj
        context["model_name"] = self.model._meta.verbose_name

        history_list = list(context["history_list"])
        history_diff.describe_records(history_list, self.model, self.related_histories)

        context["history_list"] = history_list
        # Each edit's review status and comments, and held changes never applied.
        context.update(
            attach_reviews(self.obj, history_list, permissions.for_request(self.request))
        )
        return context
