from django.db.models import Prefetch
from django.shortcuts import redirect
from django.views.generic.base import TemplateView

from wiki import models


class DeletedListView(TemplateView):
    template_name = "wiki/deleted_list.html"

    def dispatch(self, request, *args, **kwargs):
        # Let logged in super users continue
        if not request.user.is_superuser:
            return redirect("wiki:root")

        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        # Filtered by the database, each with its revision and paths (with their
        # ancestors), so listing them takes a fixed number of queries.
        deleted_articles = list(
            models.Article.objects.filter(current_revision__deleted=True)
            .select_related("current_revision")
            .prefetch_related(
                Prefetch("urlpath_set", queryset=models.URLPath.objects.select_related_common())
            )
            .order_by("pk")
        )
        models.URLPath.cache_ancestors(
            urlpath for article in deleted_articles for urlpath in article.urlpath_set.all()
        )
        kwargs["deleted_articles"] = deleted_articles
        return super().get_context_data(**kwargs)
