from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect
from django.views import View
from django.views.generic import ListView

from notifications import services


class NotificationListView(LoginRequiredMixin, ListView):
    """The user's notifications, newest first; unread ones are highlighted."""

    template_name = "notifications/list.html"
    context_object_name = "notifications"
    paginate_by = 25

    def get_queryset(self):
        return services.for_display(services.visible(self.request.user))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for notification in context["notifications"]:
            notification.message = services.message(notification)
            notification.link = services.url(notification)
        return context


class MarkAllReadView(LoginRequiredMixin, View):
    """POST: mark all the user's notifications read."""

    def post(self, request):
        services.mark_read(request.user)
        return redirect("notifications:list")
