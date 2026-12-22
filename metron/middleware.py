"""Site-wide middleware."""

from urllib.parse import urlsplit

from django.conf import settings
from django.shortcuts import resolve_url
from django_htmx.http import HttpResponseClientRedirect


class HtmxLoginRedirectMiddleware:
    """Send the browser itself to the login page when an HTMX request is redirected there.

    HTMX follows a redirect and swaps in whatever it gets, so a request made after the
    session expired would put the whole login page where, say, a button was. Answered
    with ``HX-Redirect`` instead, HTMX loads the login page as a page. Needs
    ``django_htmx.middleware.HtmxMiddleware`` before it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        htmx = getattr(request, "htmx", None)
        if htmx and response.status_code in {301, 302} and self._to_login(response):
            return HttpResponseClientRedirect(response["Location"])
        return response

    @staticmethod
    def _to_login(response):
        location = response.get("Location", "")
        login_path = urlsplit(resolve_url(settings.LOGIN_URL)).path
        return urlsplit(location).path == login_path
