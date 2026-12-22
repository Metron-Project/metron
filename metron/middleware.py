"""Site-wide middleware."""

from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import resolve_url
from django.utils.http import url_has_allowed_host_and_scheme
from django_htmx.http import HttpResponseClientRedirect


class HtmxLoginRedirectMiddleware:
    """Send the browser itself to the login page when an HTMX request is redirected there.

    HTMX follows a redirect and swaps in whatever it gets, so a request made after the
    session expired would put the whole login page where, say, a button was. Answered
    with ``HX-Redirect`` instead, HTMX loads the login page as a page. After logging in,
    it returns to the page the user was on (``HX-Current-URL``), not to the URL HTMX
    requested, which may be a fragment or only take a POST. Needs
    ``django_htmx.middleware.HtmxMiddleware`` before it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        htmx = getattr(request, "htmx", None)
        if htmx and response.status_code in {301, 302} and self._to_login(response):
            next_url = self._current_page(request)
            # Otherwise, as the view redirected.
            login = redirect_to_login(next_url) if next_url else response
            return HttpResponseClientRedirect(login["Location"])
        return response

    @staticmethod
    def _to_login(response):
        location = response.get("Location", "")
        login_path = urlsplit(resolve_url(settings.LOGIN_URL)).path
        return urlsplit(location).path == login_path

    @staticmethod
    def _current_page(request):
        """The page the HTMX request came from, as a path, if it is on this site."""
        current = request.htmx.current_url
        if not current or not url_has_allowed_host_and_scheme(
            current, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return None
        parts = urlsplit(current)
        return parts.path + (f"?{parts.query}" if parts.query else "")
