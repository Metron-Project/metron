from django.conf import settings
from django.db import models
from django.db.models.functions import Now
from django.utils.translation import gettext_lazy as _


class ArticleWatch(models.Model):
    """A user watching a wiki article: they are told when someone else changes it."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="wiki_watches"
    )
    article = models.ForeignKey("wiki.Article", on_delete=models.CASCADE, related_name="watches")
    created_on = models.DateTimeField(db_default=Now())

    class Meta:
        verbose_name = _("Article Watch")
        verbose_name_plural = _("Article Watches")
        constraints = [
            models.UniqueConstraint(fields=["user", "article"], name="one_watch_per_user_article")
        ]

    def __str__(self) -> str:
        return f"{self.user} watching article #{self.article_id}"
