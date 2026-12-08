"""Email each user who asked for one their digest of review notifications."""

import logging

from django.core.management.base import BaseCommand
from django.utils import timezone

from moderation import conf, digests

LOGGER = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        "Email review notification digests to the users whose daily or weekly digest is "
        "due. Run it once a day."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--base-url",
            default="https://metron.cloud",
            help="Site URL the emailed links start with (default: %(default)s).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List who would get a digest, without sending anything.",
        )

    def handle(self, *args, **options):
        if not conf.enabled():
            self.stdout.write("The review system is off: no digests to send.")
            return
        now = timezone.now()
        base_url = options["base_url"].rstrip("/")
        sent = failed = 0
        for user in digests.due_users(now):
            items = list(digests.pending(user))
            if not items:
                # Nothing new: their period doesn't restart, so the next one is sent as
                # soon as there is something to send.
                continue
            if options["dry_run"]:
                self.stdout.write(f"Would email {user.username}: {len(items)} notification(s)")
                continue
            try:
                digests.send_digest(user, items, now, base_url)
            except Exception:
                # One user's failure (a bad address, the mail server) mustn't stop the rest;
                # their notifications stay unsent, for the next run.
                LOGGER.exception("Sending the review digest to %s failed", user.username)
                failed += 1
            else:
                sent += 1
        self.stdout.write(f"Sent {sent} review digest(s); {failed} failed.")
