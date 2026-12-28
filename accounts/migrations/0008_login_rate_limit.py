from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0007_user_email_integrity")]
    operations = [
        migrations.CreateModel(
            name="LoginRateLimit",
            fields=[
                ("key", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("window_start", models.DateTimeField(db_index=True)),
                ("requests", models.PositiveIntegerField(default=0)),
            ],
        ),
    ]
