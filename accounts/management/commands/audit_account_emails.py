from importlib import import_module

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Read-only M-14 preflight. Outputs account IDs, never email addresses."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")

    def handle(self, *args, **options):
        audit = import_module("accounts.migrations.0007_user_email_integrity").audit_users
        users = User.objects.using(options["database"])
        groups, padded = audit(users)
        for group in groups:
            self.stdout.write(f"Duplicate email account IDs {group}")
        if padded:
            self.stdout.write(f"Whitespace-padded email account IDs {padded}")
        self.stdout.write(f"Blank email accounts {users.filter(email='').count()}")
        if groups or padded:
            raise CommandError("Email conflicts require manual review. No records changed.")
        self.stdout.write("Email preflight passed. No records changed.")
