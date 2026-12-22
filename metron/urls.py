"""
Metron URL Configuration
"""

from django.conf import settings
from django.conf.urls.static import static as static_url
from django.contrib import admin
from django.templatetags.static import static
from django.urls import include, path
from django.views.generic import RedirectView, TemplateView
from django.views.i18n import JavaScriptCatalog, set_language
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from api import urls as api_urls
from comicsdb.urls import (
    arc as arc_urls,
    character as character_urls,
    creator as creator_urls,
    home as home_urls,
    imprint as imprint_urls,
    issue as issue_urls,
    maintenance as maintenance_urls,
    publisher as publisher_urls,
    series as series_urls,
    team as team_urls,
    universe as universe_urls,
)
from issue_ratings import urls as issue_ratings_urls
from moderation import urls as moderation_urls
from notifications import urls as notifications_urls
from polls import urls as polls_urls
from pull_list import urls as pull_list_urls
from reading_lists import urls as reading_lists_urls
from timeline import urls as timeline_urls
from user_collection import urls as user_collection_urls
from wish_list import urls as wish_list_urls

handler404 = "metron.views.handler404"

urlpatterns = [
    path(
        "favicon.ico",
        RedirectView.as_view(url=static("site/img/favicon.ico"), permanent=True),
    ),
    path(
        "robots.txt",
        TemplateView.as_view(template_name="robots.txt", content_type="text/plain"),
    ),
    path("admin/", admin.site.urls),
    path("api/", include(api_urls)),
    path("api-auth/", include("rest_framework.urls")),
    # heggra's URLs, with a per-user upload limit (see metron/heggra_urls.py).
    path("heggra/", include("metron.heggra_urls")),
    path("izaya/", include("izaya.urls")),
    path("arc/", include(arc_urls)),
    path("character/", include(character_urls)),
    path("creator/", include(creator_urls)),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "docs/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),
    path("", include(home_urls)),
    path("imprint/", include(imprint_urls)),
    path("issue/", include(issue_urls)),
    path("issue-ratings/", include(issue_ratings_urls)),
    path("maintenance/", include(maintenance_urls)),
    path("i18n/setlang/", set_language, name="set_language"),
    path("jsi18n/", JavaScriptCatalog.as_view(), name="javascript-catalog"),
    path("publisher/", include(publisher_urls)),
    path("polls/", include(polls_urls)),
    path("reading-lists/", include(reading_lists_urls)),
    path("collection/", include(user_collection_urls)),
    path("pull-list/", include(pull_list_urls)),
    path("notifications/", include(notifications_urls)),
    path("review/", include(moderation_urls)),
    path("wish-list/", include(wish_list_urls)),
    path("series/", include(series_urls)),
    path("team/", include(team_urls)),
    path("timeline/", include(timeline_urls)),
    path("universe/", include(universe_urls)),
    path("accounts/", include("users.urls")),
    path("accounts/", include("django.contrib.auth.urls")),
    path("wiki/", include("wiki.urls")),
]

if settings.DEBUG:
    import debug_toolbar

    urlpatterns += [path("__debug__/", include(debug_toolbar.urls))]
    urlpatterns += static_url(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
