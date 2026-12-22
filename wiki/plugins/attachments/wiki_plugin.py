from django.urls import include, re_path
from django.utils.translation import gettext as _

from wiki.core.plugins import registry
from wiki.core.plugins.base import BasePlugin
from wiki.plugins.attachments import settings, views
from wiki.plugins.attachments.markdown_extensions import AttachmentExtension


class AttachmentPlugin(BasePlugin):
    slug = settings.SLUG
    urlpatterns = {"article": [re_path("", include("wiki.plugins.attachments.urls"))]}

    article_tab = (_("Attachments"), "fa fa-file")
    article_view = views.AttachmentView().dispatch

    markdown_extensions = [AttachmentExtension()]


registry.register(AttachmentPlugin)
