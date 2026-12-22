"""HtmxLoginRedirectMiddleware: HTMX requests redirected to log in go there as a page."""

from http import HTTPStatus

from django.http import HttpResponse, HttpResponseRedirect
from django.test import RequestFactory
from django_htmx.middleware import HtmxMiddleware

from metron.middleware import HtmxLoginRedirectMiddleware


def respond(response, **headers):
    middleware = HtmxMiddleware(HtmxLoginRedirectMiddleware(lambda request: response))
    return middleware(RequestFactory().get("/", **headers))


HTMX = {"HTTP_HX_REQUEST": "true"}


def test_an_htmx_redirect_to_log_in_becomes_hx_redirect():
    response = respond(HttpResponseRedirect("/accounts/login/?next=/wiki/"), **HTMX)

    assert response.status_code == HTTPStatus.OK
    assert response["HX-Redirect"] == "/accounts/login/?next=/wiki/"


def test_after_logging_in_it_returns_to_the_page_the_user_was_on():
    # Not to the URL HTMX asked for, which may be a fragment or only take a POST.
    response = respond(
        HttpResponseRedirect("/accounts/login/?next=/wiki/_plugin/watch/5/"),
        HTTP_HX_CURRENT_URL="http://testserver/wiki/guide/?tab=1",
        **HTMX,
    )

    assert response["HX-Redirect"] == "/accounts/login/?next=/wiki/guide/%3Ftab%3D1"


def test_a_current_page_on_another_site_is_not_returned_to():
    response = respond(
        HttpResponseRedirect("/accounts/login/?next=/wiki/"),
        HTTP_HX_CURRENT_URL="https://evil.example/phish/",
        **HTMX,
    )

    assert response["HX-Redirect"] == "/accounts/login/?next=/wiki/"


def test_other_htmx_redirects_are_left_alone():
    response = respond(HttpResponseRedirect("/wiki/"), **HTMX)

    assert response.status_code == HTTPStatus.FOUND
    assert "HX-Redirect" not in response


def test_redirects_without_htmx_are_left_alone():
    response = respond(HttpResponseRedirect("/accounts/login/"))

    assert response.status_code == HTTPStatus.FOUND


def test_other_responses_are_left_alone():
    response = respond(HttpResponse("ok"), **HTMX)

    assert response.content == b"ok"
