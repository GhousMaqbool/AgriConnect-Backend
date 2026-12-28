"""Database-only constraints on Django's existing auth.User table."""
from django.db import migrations
from django.db.models import Count
from django.db.models.functions import Lower


def audit_users(users):
    duplicates = list(
        users.exclude(email="").annotate(email_key=Lower("email"))
        .values("email_key").annotate(total=Count("pk")).filter(total__gt=1)
    )
    groups = [
        list(users.annotate(email_key=Lower("email")).filter(
            email_key=row["email_key"],
        ).values_list("pk", flat=True))
        for row in duplicates
    ]
    padded = [pk for pk, email in users.values_list("pk", "email").iterator()
              if email != email.strip()]
    return groups, padded


def install(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        raise RuntimeError("M-14 requires PostgreSQL email constraints.")
    users = apps.get_model("auth", "User").objects.using(schema_editor.connection.alias)
    # Keep audit and enforcement atomic even while other workers are writing.
    schema_editor.execute("LOCK TABLE auth_user IN SHARE ROW EXCLUSIVE MODE")
    duplicates, padded = audit_users(users)
    if duplicates or padded:
        raise RuntimeError(
            "M-14 blocked. Review account IDs using audit_account_emails. "
            "No records were changed."
        )
    schema_editor.execute(
        "CREATE UNIQUE INDEX auth_user_email_ci_unique "
        "ON auth_user (LOWER(email)) WHERE email <> ''"
    )
    schema_editor.execute(
        "ALTER TABLE auth_user ADD CONSTRAINT auth_user_email_no_padding "
        "CHECK (email !~ '^[[:space:]]|[[:space:]]$')"
    )


def uninstall(apps, schema_editor):
    schema_editor.execute("ALTER TABLE auth_user DROP CONSTRAINT auth_user_email_no_padding")
    schema_editor.execute("DROP INDEX auth_user_email_ci_unique")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0006_email_verification"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]
    operations = [migrations.RunPython(install, uninstall)]
