from django.db import migrations

ADDED = "added"
NEW = "new"


def add_column(apps, schema_editor):
    """Новий вбудований статус «Доданий» — у збережені вигляди дошки, одразу перед «Зателефонувати»."""
    BoardTemplate = apps.get_model("recruiting", "BoardTemplate")
    for template in BoardTemplate.objects.all():
        columns = list(template.columns or [])
        if ADDED in columns:
            continue
        position = columns.index(NEW) if NEW in columns else 0
        columns.insert(position, ADDED)
        template.columns = columns
        template.save(update_fields=["columns"])


def remove_column(apps, schema_editor):
    BoardTemplate = apps.get_model("recruiting", "BoardTemplate")
    for template in BoardTemplate.objects.all():
        if ADDED in (template.columns or []):
            template.columns = [key for key in template.columns if key != ADDED]
            template.save(update_fields=["columns"])


class Migration(migrations.Migration):
    dependencies = [
        ("recruiting", "0007_custom_stages_board_templates"),
    ]

    operations = [
        migrations.RunPython(add_column, remove_column),
    ]
