from django.urls import path

from moderation import views

app_name = "moderation"
urlpatterns = [
    path("", views.ReviewQueueView.as_view(), name="queue"),
    path("mine/", views.MyContributionsView.as_view(), name="mine"),
    path("flags/", views.FlagQueueView.as_view(), name="flags"),
    path("notifications/", views.NotificationListView.as_view(), name="notifications"),
    path(
        "notifications/read/",
        views.MarkNotificationsReadView.as_view(),
        name="notifications_read",
    ),
    path("notifications/<int:pk>/", views.NotificationView.as_view(), name="notification"),
    path("flags/<int:pk>/resolve/", views.ResolveFlagView.as_view(), name="resolve_flag"),
    path("<int:pk>/", views.ChangeSetDetailView.as_view(), name="detail"),
    path("<int:pk>/flag/", views.FlagView.as_view(), name="flag"),
    path("<int:pk>/revert-flagged/", views.RevertFlaggedView.as_view(), name="revert_flagged"),
    path("<int:pk>/approve/", views.ApproveView.as_view(), name="approve"),
    path("<int:pk>/revert/", views.RevertView.as_view(), name="revert"),
    path("<int:pk>/reject/", views.RejectView.as_view(), name="reject"),
    path("<int:pk>/withdraw/", views.WithdrawView.as_view(), name="withdraw"),
    path("<int:pk>/comment/", views.CommentView.as_view(), name="comment"),
]
