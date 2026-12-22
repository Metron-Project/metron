from django.db import models, transaction
from django.db.models import Exists, OuterRef, Q
from django.db.models.query import QuerySet
from mptt.managers import TreeManager


def in_group(user, group_field):
    """Whether ``user`` is in the group the row's ``group_field`` names: a subquery, so
    the filter needs no join through the group's members, and no GROUP BY to undo it.
    """
    return Exists(user.groups.filter(pk=OuterRef(group_field)))


class ArticleQuerySet(QuerySet):
    def can_read(self, user):
        """Filter objects so only the ones with a user's reading access
        are included"""
        if user.has_perm("wiki.moderate"):
            return self
        if user.is_anonymous:
            q = self.filter(other_read=True)
        else:
            q = self.filter(
                Q(other_read=True) | Q(owner=user) | (Q(group_read=True) & in_group(user, "group"))
            )
        return q

    def can_write(self, user):
        """Filter objects so only the ones with a user's writing access
        are included"""
        if user.has_perm("wiki.moderate"):
            return self
        if user.is_anonymous:
            q = self.filter(other_write=True)
        else:
            q = self.filter(
                Q(other_write=True)
                | Q(owner=user)
                | (Q(group_write=True) & in_group(user, "group"))
            )
        return q

    def active(self):
        return self.filter(current_revision__deleted=False)

    def delete(self):
        """Delete the articles, as ``Article.delete`` does one: what's below their
        urlpaths moves to "lost and found" first. (The admin's bulk delete comes here.)
        """
        # Circular: wiki.models.urlpath imports the models, which import this module.
        from wiki.models.urlpath import rehome_children  # noqa: PLC0415

        with transaction.atomic():
            rehome_children(list(self))
            return super().delete()


class ArticleFkQuerySet(QuerySet):
    """The same filters as ``ArticleQuerySet``, for objects with an ``article``."""

    def can_read(self, user):
        """Filter objects so only the ones with a user's reading access
        are included"""
        if user.has_perm("wiki.moderate"):
            return self
        if user.is_anonymous:
            q = self.filter(article__other_read=True)
        else:
            q = self.filter(
                Q(article__other_read=True)
                | Q(article__owner=user)
                | (Q(article__group_read=True) & in_group(user, "article__group"))
            )
        return q

    def can_write(self, user):
        """Filter objects so only the ones with a user's writing access
        are included"""
        if user.has_perm("wiki.moderate"):
            return self
        if user.is_anonymous:
            q = self.filter(article__other_write=True)
        else:
            q = self.filter(
                Q(article__other_write=True)
                | Q(article__owner=user)
                | (Q(article__group_write=True) & in_group(user, "article__group"))
            )
        return q

    def active(self):
        return self.filter(article__current_revision__deleted=False)


class URLPathQuerySet(ArticleFkQuerySet):
    def select_related_common(self):
        return self.select_related("parent", "article__current_revision", "article__owner")

    def default_order(self):
        """Returns elements by there article order"""
        return self.order_by("article__current_revision__title")


ArticleManager = models.Manager.from_queryset(ArticleQuerySet)
ArticleFkManager = models.Manager.from_queryset(ArticleFkQuerySet)
# TreeManager keeps the tree order (tree id, then left) on every queryset it makes.
URLPathManager = TreeManager.from_queryset(URLPathQuerySet)
