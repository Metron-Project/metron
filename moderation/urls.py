from django.urls import path

from moderation import views

app_name = "moderation"
urlpatterns = [
    path("", views.ReviewQueueView.as_view(), name="queue"),
    path("<int:pk>/", views.ChangeSetDetailView.as_view(), name="detail"),
    path("<int:pk>/approve/", views.ApproveView.as_view(), name="approve"),
    path("<int:pk>/revert/", views.RevertView.as_view(), name="revert"),
    path("<int:pk>/reject/", views.RejectView.as_view(), name="reject"),
    path("<int:pk>/withdraw/", views.WithdrawView.as_view(), name="withdraw"),
    path("<int:pk>/comment/", views.CommentView.as_view(), name="comment"),
]
