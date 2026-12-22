import logging

from django.contrib.contenttypes.fields import GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.contrib.sites.models import Site
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.db.models.signals import post_save
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy as _
from mptt.fields import TreeForeignKey
from mptt.models import MPTTModel

from wiki import managers
from wiki.conf import settings
from wiki.core.exceptions import MultipleRootURLs, NoRootURL
from wiki.decorators import disable_signal_for_loaddata
from wiki.models.article import Article, ArticleForObject, ArticleRevision

__all__ = [
    "URLPath",
]


log = logging.getLogger(__name__)


class URLPath(MPTTModel):
    """
    Strategy: Very few fields go here, as most has to be managed through an
    article's revision. As a side-effect, the URL resolution remains slim and swift.
    """

    # Tells django-wiki that permissions from a this object's article
    # should be inherited to children's articles. In this case, it's a static
    # property.. but you can also use a BooleanField.
    INHERIT_PERMISSIONS = True

    objects = managers.URLPathManager()

    # Do not use this because of
    # https://github.com/django-mptt/django-mptt/issues/369
    # _default_manager = objects

    articles = GenericRelation(
        ArticleForObject,
        content_type_field="content_type",
        object_id_field="object_id",
    )

    # Do NOT modify this field - it is updated with signals whenever
    # ArticleForObject is changed.
    article = models.ForeignKey(
        Article,
        on_delete=models.CASCADE,
        verbose_name=_("article"),
        help_text=_(
            "This field is automatically updated, but you need to populate "
            "it when creating a new URL path."
        ),
    )

    SLUG_MAX_LENGTH = 50

    # NULL for the root, which has no slug.
    slug = models.SlugField(  # noqa: DJ001
        verbose_name=_("slug"),
        null=True,
        blank=True,
        max_length=SLUG_MAX_LENGTH,
    )
    site = models.ForeignKey(Site, on_delete=models.CASCADE)
    parent = TreeForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="children",
        help_text=_("Position of URL path in the tree."),
    )
    moved_to = TreeForeignKey(
        "self",
        verbose_name=_("Moved to"),
        help_text=_("Article path was moved to this location"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="moved_from",
    )

    @property
    def cached_ancestors(self):
        """
        This urlpath's ancestors, root first: set by whoever looked it up (e.g.
        ``get_by_path``) when it can, so they cost no query, otherwise read from the
        database once, with ``select_related_common``, and kept.
        """
        if not hasattr(self, "_cached_ancestors"):
            # An unsaved (or just deleted, as from the admin) urlpath has no tree to ask,
            # and a root has no ancestors: neither needs a query.
            if not self.pk or self.is_root_node():
                self._cached_ancestors = []
            else:
                self._cached_ancestors = list(self.get_ancestors().select_related_common())
        return self._cached_ancestors

    @cached_ancestors.setter
    def cached_ancestors(self, ancestors):
        self._cached_ancestors = ancestors

    def set_cached_ancestors_from_parent(self, parent):
        self.cached_ancestors = [*parent.cached_ancestors, parent]

    @classmethod
    def cache_ancestors(cls, urlpaths):
        """Give each of ``urlpaths`` its ancestors, all read in one query, so a list of
        them (e.g. search results) can show their paths without a query for each.
        """
        pending = [urlpath for urlpath in urlpaths if not hasattr(urlpath, "_cached_ancestors")]
        below_root = [urlpath for urlpath in pending if urlpath.parent_id is not None]
        ancestors = []
        if below_root:
            around = Q()
            for urlpath in below_root:
                around |= Q(tree_id=urlpath.tree_id, lft__lt=urlpath.lft, rght__gt=urlpath.rght)
            # In tree order, so each one's ancestors come root first.
            ancestors = list(cls.objects.filter(around).select_related_common())
        for urlpath in pending:
            urlpath.cached_ancestors = [
                ancestor
                for ancestor in ancestors
                if ancestor.tree_id == urlpath.tree_id
                and ancestor.lft < urlpath.lft
                and ancestor.rght > urlpath.rght
            ]

    @property
    def path(self):
        if not self.parent:
            return ""

        # All ancestors except roots
        ancestors = list(
            filter(
                lambda ancestor: ancestor.parent is not None,
                self.cached_ancestors,
            )
        )
        slugs = [obj.slug if obj.slug else "" for obj in [*ancestors, self]]

        return "/".join(slugs) + "/"

    def is_deleted(self):
        """
        Returns True if this article or any of its ancestors have been deleted
        """
        return self.first_deleted_ancestor() is not None

    def first_deleted_ancestor(self):
        for ancestor in [*self.cached_ancestors, self]:
            if ancestor.article.current_revision.deleted:
                return ancestor
        return None

    @transaction.atomic
    def _delete_subtree(self):
        for descendant in self.get_descendants(include_self=True).order_by("-level"):
            descendant.article.delete()

    def delete_subtree(self):
        """
        NB! This deletes this urlpath, its children, and ALL of the related
        articles. This is a purged delete and CANNOT be undone.
        """
        self._delete_subtree()

    @classmethod
    def root(cls):
        site = Site.objects.get_current()
        root_nodes = cls.objects.root_nodes().filter(site=site).select_related_common()
        # We fetch the nodes as a list and use len(), not count() because we need
        # to get the result out anyway. This only takes one sql query
        no_paths = len(root_nodes)
        if no_paths == 0:
            raise NoRootURL(f"You need to create a root article on site '{site}'")
        if no_paths > 1:
            raise MultipleRootURLs(f"Somehow you have multiple roots on {site}")
        return root_nodes[0]

    class MPTTMeta:
        pass

    def __str__(self):
        path = self.path
        return path if path else gettext("(root)")

    def delete(self, *args, **kwargs):
        if self.parent and self.get_children():
            raise ValueError("You cannot delete a root article with children.")
        super().delete(*args, **kwargs)

    class Meta:
        verbose_name = _("URL path")
        verbose_name_plural = _("URL paths")
        unique_together = ("site", "parent", "slug")

    def clean(self, *args, **kwargs):
        if self.slug and not self.parent:
            raise ValidationError(_("Sorry but you cannot have a root article with a slug."))
        if not self.slug and self.parent:
            raise ValidationError(_("A non-root note must always have a slug."))
        if not self.parent and (
            URLPath.objects.root_nodes().filter(site=self.site).exclude(id=self.id)
        ):
            raise ValidationError(_("There is already a root node on %s") % self.site)

    @classmethod
    def get_by_path(cls, path):
        """
        Strategy: Don't handle all kinds of weird cases. Be strict.
        Accepts paths both starting with and without '/'

        Each urlpath on the way is looked up from its parent, so each knows its
        ancestors without another query.
        """
        lookup = "slug" if settings.URL_CASE_SENSITIVE else "slug__iexact"
        parent = cls.root()
        path = path.strip("/")
        if not path:
            return parent
        for slug in path.split("/"):
            child = parent.get_children().select_related_common().get(**{lookup: slug})
            child.set_cached_ancestors_from_parent(parent)
            parent = child
        return parent

    def get_absolute_url(self):
        return reverse("wiki:get", kwargs={"path": self.path})

    @classmethod
    def create_root(cls, site=None, title="Root", request=None, **kwargs):
        if not site:
            site = Site.objects.get_current()
        root_nodes = cls.objects.root_nodes().filter(site=site)
        if not root_nodes:
            article = Article()
            revision = ArticleRevision(title=title, **kwargs)
            if request:
                revision.set_from_request(request)
            article.add_revision(revision, save=True)
            article.save()
            root = cls.objects.create(site=site, article=article)
            article.add_object_relation(root)
        else:
            root = root_nodes[0]
        return root

    @classmethod
    @transaction.atomic
    def create_urlpath(  # noqa: PLR0913, PLR0917 (called positionally)
        cls,
        parent,
        slug,
        site=None,
        title="Root",
        article_kwargs=None,
        request=None,
        article_w_permissions=None,
        **revision_kwargs,
    ):
        """
        Utility function:
        Creates a new urlpath with an article and a new revision for the
        article

        :returns: A new URLPath instance
        """
        if article_kwargs is None:
            article_kwargs = {}
        if not site:
            site = Site.objects.get_current()
        article = Article(**article_kwargs)
        article.add_revision(ArticleRevision(title=title, **revision_kwargs), save=True)
        article.save()
        newpath = cls.objects.create(site=site, parent=parent, slug=slug, article=article)
        article.add_object_relation(newpath)
        return newpath

    @classmethod
    def _create_urlpath_from_request(  # noqa: PLR0913, PLR0917 (called positionally)
        cls,
        request,
        perm_article,
        parent_urlpath,
        slug,
        title,
        content,
        summary,
    ):
        """
        Creates a new URLPath, using meta data from ``request`` and copies in
        the permissions from ``perm_article``.

        This interface is internal because it's rather sloppy
        """
        user = None
        ip_address = None
        if not request.user.is_anonymous:
            user = request.user
            if settings.LOG_IPS_USERS:
                ip_address = request.META.get("REMOTE_ADDR", None)
        elif settings.LOG_IPS_ANONYMOUS:
            ip_address = request.META.get("REMOTE_ADDR", None)

        return cls.create_urlpath(
            parent_urlpath,
            slug,
            title=title,
            content=content,
            user_message=summary,
            user=user,
            ip_address=ip_address,
            article_kwargs={
                "owner": user,
                "group": perm_article.group,
                "group_read": perm_article.group_read,
                "group_write": perm_article.group_write,
                "other_read": perm_article.other_read,
                "other_write": perm_article.other_write,
            },
        )


######################################################
# SIGNAL HANDLERS
######################################################


@disable_signal_for_loaddata
def on_article_relation_save(**kwargs):
    instance = kwargs["instance"]
    # ContentType caches this lookup.
    if instance.content_type == ContentType.objects.get_for_model(URLPath):
        URLPath.objects.filter(id=instance.object_id).update(article=instance.article)


post_save.connect(on_article_relation_save, ArticleForObject)


def lost_and_found(site, root):
    """The "lost and found" page, made if there is none yet: where deleting an article
    moves its children.
    """
    try:
        return URLPath.objects.get(slug=settings.LOST_AND_FOUND_SLUG, parent=root, site=site)
    except URLPath.DoesNotExist:
        article = Article(
            group_read=True,
            group_write=False,
            other_read=False,
            other_write=False,
        )
        article.add_revision(
            ArticleRevision(
                content=_(
                    "Articles who lost their parents\n"
                    "===============================\n\n"
                    "The children of this article have had their parents deleted."
                    " You should probably find a new home for them."
                ),
                title=_("Lost and found"),
            )
        )
        found = URLPath.objects.create(
            slug=settings.LOST_AND_FOUND_SLUG, parent=root, site=site, article=article
        )
        article.add_object_relation(found)
        return found


def free_slug(child, target):
    """A slug ``child`` can have under ``target``: its own, or, if one of ``target``'s
    children has that, ``slug-1``, ``slug-2``... (cut to fit), whichever neither
    ``target`` nor ``child``'s own parent has yet. Compared as URLs are looked up:
    ignoring case unless they're case-sensitive.
    """

    def fold(slug):
        return slug if settings.URL_CASE_SENSITIVE else slug.lower()

    def slugs_below(parent_id, exclude=None):
        slugs = URLPath.objects.filter(parent_id=parent_id).exclude(pk=exclude)
        return {fold(slug) for slug in slugs.values_list("slug", flat=True)}

    at_target = slugs_below(target.pk)
    if fold(child.slug) not in at_target:
        return child.slug
    # Renamed before it moves, so the name must be free where it is now too.
    taken = at_target | slugs_below(child.parent_id, exclude=child.pk)
    number = 0
    candidate = child.slug
    while fold(candidate) in taken:
        number += 1
        suffix = f"-{number}"
        candidate = child.slug[: URLPath.SLUG_MAX_LENGTH - len(suffix)] + suffix
    return candidate


def rehome_children(articles):
    """Move the children of ``articles``' urlpaths, with all below them, to "lost and
    found" (made the first time it's needed), or, if lost and found is among them, all
    to the root. The root's are left: deleting it deletes the wiki. A child whose slug
    is taken where it goes gets a free one (see ``free_slug``).

    Called before ``articles`` are deleted, not from ``pre_delete``: by then, Django has
    collected everything below their urlpaths to be deleted with them, by cascade.
    """
    site = Site.objects.get_current()
    article_pks = {article.pk for article in articles}
    pks = list(
        URLPath.objects.filter(article__in=article_pks, site=site, parent__isnull=False)
        .order_by()
        .values_list("pk", flat=True)
    )
    if not pks:
        return
    # Decided once, before anything moves: so it doesn't matter which comes first.
    found = URLPath.objects.filter(
        slug=settings.LOST_AND_FOUND_SLUG, parent=URLPath.root(), site=site
    ).first()
    to_root = found is not None and found.article_id in article_pks
    for pk in pks:
        while child := URLPath.objects.filter(parent_id=pk).first():
            # Each move shifts the tree's positions: both ends are read fresh for it.
            root = URLPath.root()
            target = root if to_root else lost_and_found(site, root)
            slug = free_slug(child, target)
            if slug != child.slug:
                URLPath.objects.filter(pk=child.pk).update(slug=slug)
                child.slug = slug
            child.move_to(target, "last-child")
