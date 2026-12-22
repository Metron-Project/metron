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
