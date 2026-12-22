"""Email each user who asked for one their digest of notifications."""

import logging

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from notifications import digests

LOGGER = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        "Email notification digests to the users whose daily or weekly digest is "
        "due. Run it once a day."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--base-url",
            default=settings.SITE_URL,
            help="Site URL the emailed links start with (default: settings.SITE_URL, %(default)s).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List who would get a digest, without sending anything.",
        )

    def handle(self, *args, **options):
        now = timezone.now()
        base_url = options["base_url"].rstrip("/")
        sent = failed = 0
        for user in digests.due_users(now):
            if options["dry_run"]:
                if count := digests.pending(user).count():
                    self.stdout.write(f"Would email {user.username}: {count} notification(s)")
                continue
            try:
                emailed = digests.send_digest(user, now, base_url)
            except Exception:
                # One user's failure (a bad address, the mail server) mustn't stop the rest;
                # their notifications stay unsent, for the next run.
                LOGGER.exception("Sending the notification digest to %s failed", user.username)
                failed += 1
            else:
                # 0: nothing new (their period doesn't restart, so the next digest goes as
                # soon as there is something), or another run is sending it.
                sent += bool(emailed)
        self.stdout.write(f"Sent {sent} notification digest(s); {failed} failed.")
