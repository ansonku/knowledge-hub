from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("documents", "0030_photo_taken_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="sitesettings",
            name="content_kind",
            field=models.CharField(choices=[("auto", "自動"), ("article", "文章"), ("album", "相簿"), ("mixed", "混合")], default="auto", max_length=8),
        ),
        migrations.AddField(
            model_name="sitesettings",
            name="home_eyebrow",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddField(
            model_name="sitesettings",
            name="home_eyebrow_hidden",
            field=models.BooleanField(default=False),
        ),
    ]
