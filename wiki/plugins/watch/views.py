from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views import View

from wiki.decorators import get_article
from wiki.plugins.watch import services


class WatchView(LoginRequiredMixin, View):
    """POST ``action`` ``watch`` or ``unwatch``: start or stop watching an article, then
    go back to ``next`` (the article, by default). Only for an article the user may read.
    """

    http_method_names = ["post"]

    @method_decorator(get_article(can_read=True))
    def dispatch(self, request, article, *args, **kwargs):
        self.article = article
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        article = self.article
        action = request.POST.get("action")
        if action == "watch":
            services.watch(request.user, article)
        elif action == "unwatch":
            services.unwatch(request.user, article)
        else:
            return HttpResponseBadRequest()
        if request.htmx:
            # The button swaps itself for its new state: that says what happened.
            return render(
                request,
                "wiki/plugins/watch/watch_button.html",
                services.button_context(request, article, request.POST.get("next", "")),
            )
        title = article.current_revision.title if article.current_revision else ""
        if action == "watch":
            messages.success(
                request,
                _("You are watching %(title)s: you will be told when someone else changes it.")
                % {"title": title},
            )
        else:
            messages.success(request, _("You are no longer watching %(title)s.") % {"title": title})
        return redirect(self._next(request, article))

    @staticmethod
    def _next(request, article):
        url = request.POST.get("next", "")
        if url and url_has_allowed_host_and_scheme(
            url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return url
        return reverse("wiki:get", kwargs={"article_id": article.pk})
