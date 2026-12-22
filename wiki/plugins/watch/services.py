"""Watching wiki articles."""

from wiki.plugins.watch.models import ArticleWatch


def watch(user, article):
    """Make ``user`` watch ``article``, if they don't already.

    Returns:
        Whether they weren't watching it before.
    """
    _, created = ArticleWatch.objects.get_or_create(user=user, article=article)
    return created


def unwatch(user, article):
    """Stop ``user`` watching ``article``.

    Returns:
        Whether they were watching it.
    """
    deleted, _ = ArticleWatch.objects.filter(user=user, article=article).delete()
    return bool(deleted)


def is_watching(user, article):
    if not user.is_authenticated:
        return False
    return ArticleWatch.objects.filter(user=user, article=article).exists()


def button_context(request, article, next_url):
    """What the Watch/Unwatch button (``wiki/plugins/watch/watch_button.html``) needs: it
    is shown to a logged-in user who may read ``article``, and goes back to ``next_url``
    without JavaScript.
    """
    user = getattr(request, "user", None)
    shown = bool(user and user.is_authenticated and article.can_read(user))
    return {
        "shown": shown,
        "article": article,
        "watching": shown and is_watching(user, article),
        "next": next_url,
    }
