from django.db import migrations


def forwards(apps, schema_editor):
    BoardTemplate = apps.get_model("recruiting", "BoardTemplate")
    PaymentReceipt = apps.get_model("recruiting", "PaymentReceipt")
    Application = apps.get_model("recruiting", "Application")

    # Нові колонки у збережених виглядах дошки: «Стажування» перед «Вийшов на роботу», «Звільнився» — після.
    for template in BoardTemplate.objects.all():
        columns = list(template.columns or [])
        if not columns:
            continue
        hired_at = columns.index("hired") if "hired" in columns else len(columns)
        if "internship" not in columns:
            columns.insert(hired_at, "internship")
            hired_at += 1
        if "quit" not in columns:
            columns.insert(min(hired_at + 1, len(columns)), "quit")
        template.columns = columns
        template.save(update_fields=["columns"])

    # Квитанції, додані до вакансії загалом, — першому працівнику цієї вакансії (оплата тепер за кожного окремо).
    for receipt in PaymentReceipt.objects.filter(application__isnull=True):
        first = (
            Application.objects.filter(vacancy_id=receipt.vacancy_id, started_on__isnull=False)
            .order_by("started_on", "pk")
            .first()
        )
        if first is not None:
            receipt.application_id = first.pk
            receipt.save(update_fields=["application"])


def backwards(apps, schema_editor):
    BoardTemplate = apps.get_model("recruiting", "BoardTemplate")
    for template in BoardTemplate.objects.all():
        columns = [k for k in (template.columns or []) if k not in ("internship", "quit")]
        if columns != template.columns:
            template.columns = columns
            template.save(update_fields=["columns"])


class Migration(migrations.Migration):
    dependencies = [
        ("recruiting", "0011_per_candidate_placements"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
