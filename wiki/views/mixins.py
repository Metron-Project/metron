from django.views.generic.base import TemplateResponseMixin

from wiki.conf import settings
from wiki.core.plugins import registry


class ArticleMixin(TemplateResponseMixin):
    """A mixin that receives an article object as a parameter (usually from a wiki
    decorator) and puts this information as an instance attribute and in the
    template context."""

    def dispatch(self, request, article, *args, **kwargs):
        self.urlpath = kwargs.pop("urlpath", None)
        self.article = article
        self.children_slice = []
        if settings.SHOW_MAX_CHILDREN > 0:
            self.children_slice = self.get_children_slice(
                request.user, settings.SHOW_MAX_CHILDREN + 1
            )
        return super().dispatch(request, *args, **kwargs)

    def get_children_slice(self, user, max_num):
        """Up to ``max_num`` of the article's children ``user`` may read and that aren't
        deleted, by title: in a fixed number of queries, however many there are.
        """
        if self.urlpath is None:
            # An article without a URL path can only have children through another tree.
            return list(
                self.article.get_children(
                    max_num=max_num,
                    articles__article__current_revision__deleted=False,
                    user_can_read=user,
                )
            )
        children = list(
            self.urlpath.get_children()
            .can_read(user)
            .active()
            .select_related_common()
            .order_by("article__current_revision__title")[:max_num]
        )
        # Their paths then need no query for their ancestors.
        for child in children:
            child.set_cached_ancestors_from_parent(self.urlpath)
        return children

    def form_for_context(self, kwargs):
        """The form for a form view's page: the one it was given (e.g. a submitted form,
        with its errors) or, if none, a new one. So a page builds, and validates, its
        form once.
        """
        form = kwargs.get("form")
        return form if form is not None else self.get_form()

    def get_context_data(self, **kwargs):
        kwargs["urlpath"] = self.urlpath
        kwargs["article"] = self.article
        kwargs["article_tabs"] = registry.get_article_tabs()
        kwargs["children_slice"] = self.children_slice[: settings.SHOW_MAX_CHILDREN]
        kwargs["children_slice_more"] = len(self.children_slice) > settings.SHOW_MAX_CHILDREN
        kwargs["plugins"] = registry.get_plugins()
        return kwargs
