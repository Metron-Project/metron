"""Notifications about watched wiki articles, sent through the ``notifications`` app.

One kind, ``wiki.article``: someone else changed an article the recipient watches. What
they did is in ``data["action"]``. A watcher has at most one unread notification per
article: a later change updates it (its actor, action and time) and counts the changes,
so a burst of edits doesn't flood their notifications. Opening the article reads it.
"""

from django.contrib.contenttypes.models import ContentType
from django.db import models, transaction
from django.db.models import Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from notifications import registry, services
from notifications.models import Notification
from wiki.models import Article, URLPath
from wiki.plugins.watch.models import ArticleWatch

KIND = "wiki.article"


class Action(models.TextChoices):
    """What happened to a watched article: ``data["action"]``."""

    EDITED = "edited", gettext_lazy("Edited")
    DELETED = "deleted", gettext_lazy("Deleted")
    RESTORED = "restored", gettext_lazy("Restored")
    FILE_ADDED = "file_added", gettext_lazy("File attached")
    FILE_REPLACED = "file_replaced", gettext_lazy("File replaced")
    FILE_DELETED = "file_deleted", gettext_lazy("File deleted")
    IMAGE_ADDED = "image_added", gettext_lazy("Image added")


def _title(notification):
    article = notification.target if notification.content_type_id is not None else None
    revision = getattr(article, "current_revision", None)
    if revision is not None and revision.title:
        return revision.title
    return notification.data.get("title") or _("an article")


def message(notification):
    """``notification``'s text, in the active language."""
    data = notification.data if isinstance(notification.data, dict) else {}
    values = {
        "actor": notification.actor.username if notification.actor else _("Someone"),
        "title": _title(notification),
        "file": data.get("file") or _("a file"),
    }
    count = data.get("count", 1)
    if isinstance(count, int) and count > 1:
        values["count"] = count
        return (
            ngettext(
                "%(title)s has changed %(count)d time since you last looked, most recently "
                "by %(actor)s.",
                "%(title)s has changed %(count)d times since you last looked, most recently "
                "by %(actor)s.",
                count,
            )
            % values
        )
    texts = {
        Action.EDITED: _("%(actor)s edited %(title)s."),
        Action.DELETED: _("%(actor)s deleted %(title)s."),
        Action.RESTORED: _("%(actor)s restored %(title)s."),
        Action.FILE_ADDED: _("%(actor)s attached %(file)s to %(title)s."),
        Action.FILE_REPLACED: _("%(actor)s replaced %(file)s on %(title)s."),
        Action.FILE_DELETED: _("%(actor)s deleted %(file)s from %(title)s."),
        Action.IMAGE_ADDED: _("%(actor)s added an image to %(title)s."),
    }
    text = texts.get(data.get("action"), _("%(title)s was changed."))
    return text % values


def url(notification):
    """The article, by id: building its path would cost a query per notification."""
    if notification.object_id is None:
        return ""
    return reverse("wiki:get", kwargs={"article_id": notification.object_id})


class WikiArticleKind(registry.NotificationKind):
    def message(self, notification):
        return message(notification)

    def url(self, notification):
        return url(notification)

    def visibility(self, user):
        """Those about an article ``user`` may still read: as ``Article.can_read`` has it,
        a deleted article only if they may delete it (write to it), which the article
        queryset's ``can_read`` leaves out.

        Not one under a deleted page, for anyone: the wiki shows that page's "deleted"
        page instead of it, so it can't be opened, nor its notification read. They come
        back, unread, if the page is restored.
        """
        deleted_ancestor = URLPath.objects.filter(
            tree_id=OuterRef("urlpath__tree_id"),
            lft__lt=OuterRef("urlpath__lft"),
            rght__gt=OuterRef("urlpath__rght"),
            article__current_revision__deleted=True,
        )
        readable = (
            Article.objects.can_read(user)
            .filter(
                Q(current_revision__deleted=False)
                | Q(pk__in=Article.objects.can_write(user).values("pk"))
            )
            .exclude(Exists(deleted_ancestor))
        )
        return Q(
            content_type=ContentType.objects.get_for_model(Article),
            object_id__in=readable.values("pk"),
        )

    def target_queryset(self):
        return Article.objects.select_related("current_revision")


def register_kinds():
    """Register ``wiki.article`` with ``notifications.registry``."""
    if not registry.is_registered(KIND):
        registry.register(WikiArticleKind(KIND, gettext_lazy("Watched wiki article changed")))


def recipients(article, actor):
    """Who to tell about ``actor``'s change to ``article``: its active watchers, but not
    ``actor``, and only those who may read it as it is now (a deleted article only by
    those who may delete it).

    Their watches are locked until the transaction ends, so two changes to the article at
    once tell each watcher in turn: the second finds the notification the first sent.
    """
    watchers = (
        ArticleWatch.objects.select_for_update(of=("self",))
        .filter(article=article, user__is_active=True)
        .exclude(user=actor)
        .select_related("user")
        .order_by("pk")
    )
    return [watch.user for watch in watchers if article.can_read(watch.user)]


def notify_watchers(article, actor, action, *, file=None):
    """Tell ``article``'s watchers (``recipients``) that ``actor`` did ``action`` to it.

    A watcher's unread notification about the article, if they have one, is updated
    instead of a new one sent: the latest actor and action, the time, and a count of the
    changes. It goes out again in their next email digest.

    Returns:
        How many watchers were told.
    """
    article_type = ContentType.objects.get_for_model(Article)
    data = {"action": action, "title": article.current_revision.title}
    if file:
        data["file"] = file
    told = 0
    with transaction.atomic():
        for user in recipients(article, actor):
            unread = Notification.objects.filter(
                recipient=user,
                kind=KIND,
                content_type=article_type,
                object_id=article.pk,
                read_at__isnull=True,
            ).first()
            updated = 0
            if unread is not None:
                count = unread.data.get("count", 1) if isinstance(unread.data, dict) else 1
                # Only while still unread: if they have just opened the article, this
                # change is new to them, so it gets a notification of its own.
                updated = Notification.objects.filter(pk=unread.pk, read_at__isnull=True).update(
                    data={**data, "count": count + 1},
                    actor=actor,
                    created_on=timezone.now(),
                    emailed_at=None,
                )
            if not updated:
                services.notify(user, KIND, target=article, actor=actor, data={**data, "count": 1})
            told += 1
    return told


def mark_read_on(request, article):
    """Mark the request's user's notifications about ``article`` read: they opened it."""
    return services.mark_read_on(request, target=article, kinds=[KIND])
