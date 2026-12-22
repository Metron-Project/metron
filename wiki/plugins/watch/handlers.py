"""Signal handlers: watch what you edit, and tell watchers about changes.

Watchers are told once the change commits: at once when there is no transaction (as in
the wiki's views, since requests aren't atomic), so a rolled-back change tells nobody.
Either way, the article is judged as it is after the change (e.g. a deleted one only by
those who may still read it), using the new revision, not what the database holds yet:
``post_save`` comes before ``Article.add_revision`` points the article at it.
"""

import logging

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db.models.signals import post_delete, post_save
from django.db.transaction import on_commit

from notifications.models import Notification
from wiki.models import Article, ArticleRevision
from wiki.plugins.attachments.models import AttachmentRevision
from wiki.plugins.images.models import ImageRevision
from wiki.plugins.watch import notifications, services
from wiki.plugins.watch.notifications import Action
from wiki.signals import article_revision_changed, article_viewed, attachment_revision_changed

LOGGER = logging.getLogger(__name__)


def _notify_on_commit(article_id, actor, action, *, file=None, revision=None):
    """Tell ``article_id``'s watchers of ``action`` once the change commits.

    ``revision`` is the article revision the change made, if it made one: the article is
    judged with it, unless a later one is already current. A failure is logged, not
    raised: it mustn't undo, or interrupt, the change it reports.
    """
    actor_id = actor.pk if actor is not None else None

    def send():
        try:
            article = (
                Article.objects.select_related("current_revision").filter(pk=article_id).first()
            )
            if article is None:
                return
            current = article.current_revision
            if revision is not None and (
                current is None or current.revision_number < revision.revision_number
            ):
                article.current_revision = revision
            if article.current_revision is None:
                return
            user = get_user_model().objects.filter(pk=actor_id).first() if actor_id else None
            notifications.notify_watchers(article, user, action, file=file)
        except Exception:
            LOGGER.exception("Telling the watchers of article %s failed", article_id)

    on_commit(send)


def _article_action(revision, previous):
    """What switching ``article`` from ``previous`` to ``revision`` did, or ``None`` if a
    reader sees no difference (e.g. only its lock changed).
    """
    if _only_lock_changed(revision, previous):
        return None
    if revision.deleted and not previous.deleted:
        return Action.DELETED
    if previous.deleted and not revision.deleted:
        return Action.RESTORED
    if revision.deleted:
        return None
    return Action.EDITED


def _notify_attachment(attachment, actor, action, revision):
    """Tell the watchers of every article ``attachment`` is attached to: one file can be
    shared by several.
    """
    file = attachment.original_filename or revision.get_filename()
    article_ids = {attachment.article_id, *attachment.articles.values_list("pk", flat=True)}
    for article_id in sorted(article_ids - {None}):
        _notify_on_commit(article_id, actor, action, file=file)


def _only_lock_changed(revision, previous):
    """Whether ``revision`` changes nothing a reader sees: e.g. it locks the article."""
    return (
        revision.content == previous.content
        and revision.title == previous.title
        and revision.deleted == previous.deleted
    )


def article_revision_saved(sender, instance, created, raw=False, **kwargs):
    """A new article revision: its author watches the article, and its watchers are told
    of an edit, a deletion or a restoration (not of its creation: nobody watches it yet).

    Not a revision that changes nothing a reader sees, such as locking the article.
    """
    if raw or not created:
        return
    actor = instance.user
    previous = instance.previous_revision
    if previous is not None and _only_lock_changed(instance, previous):
        return
    if actor is not None and not instance.deleted:
        services.watch(actor, instance.article)
    if previous is None:
        return
    action = _article_action(instance, previous)
    if action is not None:
        _notify_on_commit(instance.article_id, actor, action, revision=instance)


def attachment_revision_saved(sender, instance, created, raw=False, **kwargs):
    """A new attachment revision: a file attached, replaced or deleted, on every article
    it is attached to (one file can be shared by several).

    Told apart by the attachment's current revision, not ``previous_revision``: replacing
    a file saves the new revision before setting that.
    """
    if raw or not created:
        return
    attachment = instance.attachment
    if instance.deleted:
        action = Action.FILE_DELETED
    elif attachment.current_revision_id in (None, instance.pk):
        action = Action.FILE_ADDED
    else:
        action = Action.FILE_REPLACED
    _notify_attachment(attachment, instance.user, action, instance)


def image_revision_saved(sender, instance, created, raw=False, **kwargs):
    """A new image: its first revision (later ones replace or delete it, unannounced)."""
    if raw or not created or instance.deleted or instance.previous_revision_id is not None:
        return
    _notify_on_commit(instance.plugin.article_id, instance.user, Action.IMAGE_ADDED)


def article_deleted(sender, instance, **kwargs):
    """A purged article's notifications go with it (its watches do, by cascade)."""
    Notification.objects.filter(
        kind=notifications.KIND,
        content_type=ContentType.objects.get_for_model(Article),
        object_id=instance.pk,
    ).delete()


def _actor(request):
    return request.user if request.user.is_authenticated else None


def article_revision_was_changed(sender, request, article, revision, previous, **kwargs):
    """An article switched to another revision, e.g. back to an older one: an edit (or a
    deletion or restoration), as when a revision is saved. Already saved, so the article
    is read back as it is.
    """
    if previous is None:
        return
    action = _article_action(revision, previous)
    if action is not None:
        _notify_on_commit(article.pk, _actor(request), action)


def attachment_revision_was_changed(sender, request, attachment, revision, previous, **kwargs):
    """An attachment switched to another revision: its file replaced, deleted, or (from a
    deleted revision) attached again.
    """
    if revision.deleted:
        action = Action.FILE_DELETED
    elif previous is not None and previous.deleted:
        action = Action.FILE_ADDED
    else:
        action = Action.FILE_REPLACED
    _notify_attachment(attachment, _actor(request), action, revision)


def article_was_viewed(sender, request, article, **kwargs):
    """Opening an article reads its notifications."""
    notifications.mark_read_on(request, article)


def connect():
    post_save.connect(
        article_revision_saved, sender=ArticleRevision, dispatch_uid="wiki_watch_article"
    )
    post_save.connect(
        attachment_revision_saved,
        sender=AttachmentRevision,
        dispatch_uid="wiki_watch_attachment",
    )
    post_save.connect(image_revision_saved, sender=ImageRevision, dispatch_uid="wiki_watch_image")
    post_delete.connect(article_deleted, sender=Article, dispatch_uid="wiki_watch_purge")
    article_viewed.connect(article_was_viewed, dispatch_uid="wiki_watch_viewed")
    article_revision_changed.connect(
        article_revision_was_changed, dispatch_uid="wiki_watch_article_revision_changed"
    )
    attachment_revision_changed.connect(
        attachment_revision_was_changed, dispatch_uid="wiki_watch_attachment_revision_changed"
    )
