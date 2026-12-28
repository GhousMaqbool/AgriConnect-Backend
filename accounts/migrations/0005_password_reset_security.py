from django.db import migrations, models


def clear_old_reset_codes(apps, schema_editor):
    apps.get_model('accounts', 'UserProfile').objects.update(
        reset_otp=None, reset_otp_expiry=None, is_reset_otp_verified=False,
    )


class Migration(migrations.Migration):
    dependencies = [('accounts', '0004_userprofile_profile_image')]

    operations = [
        migrations.AlterField(
            model_name='userprofile', name='reset_otp',
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.RunPython(clear_old_reset_codes, migrations.RunPython.noop),
        migrations.CreateModel(
            name='PasswordResetRateLimit',
            fields=[
                ('key', models.CharField(max_length=64, primary_key=True, serialize=False)),
                ('window_start', models.DateTimeField()),
                ('requests', models.PositiveIntegerField(default=0)),
                ('sends', models.PositiveIntegerField(default=0)),
                ('failures', models.PositiveIntegerField(default=0)),
            ],
        ),
    ]
