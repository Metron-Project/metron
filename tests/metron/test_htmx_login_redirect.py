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
