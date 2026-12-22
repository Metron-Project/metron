"""Deprecated: the old name of ``send_notification_digests``, kept so a timer that still
runs it keeps working. Remove it once the deployment runs the new name.
"""

from notifications.management.commands import send_notification_digests


class Command(send_notification_digests.Command):
    help = "Deprecated: use send_notification_digests. " + send_notification_digests.Command.help

    def handle(self, *args, **options):
        self.stderr.write(
            "send_review_digests is deprecated: run send_notification_digests instead."
        )
        super().handle(*args, **options)
