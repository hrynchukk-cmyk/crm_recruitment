from django.db import migrations
from django.utils import timezone


def _hired_keys(apps):
    CustomStage = apps.get_model("recruiting", "CustomStage")
    return ["hired"] + [f"c{pk}" for pk in CustomStage.objects.filter(kind="hired").values_list("pk", flat=True)]


def forwards(apps, schema_editor):
    """Наявні дані під нове правило: дата виходу для тих, хто вже працює; заповнені вакансії — у «Знайдено кандидата»."""
    Application = apps.get_model("recruiting", "Application")
    Vacancy = apps.get_model("recruiting", "Vacancy")
    hired_keys = _hired_keys(apps)

    for application in Application.objects.filter(stage__in=hired_keys, started_on__isnull=True):
        changed = application.stage_changed_at or application.updated_at
        application.started_on = timezone.localtime(changed).date() if changed else timezone.localdate()
        application.save(update_fields=["started_on"])

    for vacancy in Vacancy.objects.filter(status__in=["open", "paused"]):
        started = list(
            Application.objects.filter(vacancy=vacancy, stage__in=hired_keys).values_list("started_on", flat=True)
        )
        if started and len(started) >= max(vacancy.headcount, 1):
            vacancy.status = "found"
            vacancy.found_on = max(d for d in started if d) if any(started) else timezone.localdate()
            vacancy.save(update_fields=["status", "found_on"])


def backwards(apps, schema_editor):
    Vacancy = apps.get_model("recruiting", "Vacancy")
    Vacancy.objects.filter(status__in=["found", "completed"]).update(status="open", found_on=None, completed_on=None)


class Migration(migrations.Migration):
    dependencies = [
        ("recruiting", "0009_order_tracking"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
