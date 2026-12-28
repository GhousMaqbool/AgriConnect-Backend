from django.db import migrations, models


def invalidate_codes(apps, schema_editor):
    profiles = apps.get_model("accounts", "UserProfile").objects.using(
        schema_editor.connection.alias
    )
    profiles.filter(email_otp__isnull=False).update(email_otp=None, email_otp_expiry=None)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0005_password_reset_security")]

    operations = [
        migrations.AlterField(
            model_name="userprofile",
            name="email_otp",
            field=models.CharField(blank=True, editable=False, max_length=128, null=True),
        ),
        migrations.RunPython(invalidate_codes, invalidate_codes),
        migrations.CreateModel(
            name="EmailVerificationLimit",
            fields=[
                ("key", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("window_start", models.DateTimeField()),
                ("sends", models.PositiveIntegerField(default=0)),
                ("attempts", models.PositiveIntegerField(default=0)),
            ],
        ),
    ]
