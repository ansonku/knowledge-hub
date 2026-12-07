from django.db import migrations, models


def number_siblings(apps, schema_editor):
    """Keep the order people see today: by name within each parent."""
    Category = apps.get_model("documents", "Category")
    following = {}
    for category in Category.objects.order_by("name", "id"):
        position = following.get(category.parent_id, 0)
        following[category.parent_id] = position + 1
        Category.objects.filter(pk=category.pk).update(position=position)


class Migration(migrations.Migration):
    dependencies = [("documents", "0026_html_run")]
    operations = [
        migrations.AddField("category", "position", models.PositiveIntegerField(default=0, editable=False)),
        migrations.AlterModelOptions("category", {"ordering": ["position", "name", "id"]}),
        migrations.RunPython(number_siblings, migrations.RunPython.noop),
    ]
