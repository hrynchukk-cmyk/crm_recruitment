import os

from django.conf import settings
from django.db import migrations

ADMIN_GROUP = "Адміністратор"


def forwards(apps, schema_editor):
    """Фінанси бачить лише суперкористувач: ним лишається головний акаунт, решта адміністраторів — «Адміністратор».

    Головний акаунт — логін з DJANGO_SUPERUSER_USERNAME (так його створює ensure_admin на Railway) або «admin».
    Якщо такого суперкористувача немає, нікого не змінюємо, щоб ніхто не втратив доступу до CRM.
    """
    app_label, model_name = settings.AUTH_USER_MODEL.split(".")
    User = apps.get_model(app_label, model_name)
    Group = apps.get_model("auth", "Group")
    owners = {os.environ.get("DJANGO_SUPERUSER_USERNAME", "").strip() or "admin", "admin"}
    superusers = User.objects.filter(is_superuser=True)
    if not superusers.filter(username__in=owners).exists():
        return
    group, _ = Group.objects.get_or_create(name=ADMIN_GROUP)  # права групі дасть ensure_roles після migrate
    for user in superusers.exclude(username__in=owners):
        user.is_superuser = False
        user.is_staff = True
        user.save(update_fields=["is_superuser", "is_staff"])
        user.groups.add(group)


def backwards(apps, schema_editor):
    app_label, model_name = settings.AUTH_USER_MODEL.split(".")
    User = apps.get_model(app_label, model_name)
    for user in User.objects.filter(groups__name=ADMIN_GROUP, is_superuser=False):
        user.is_superuser = True
        user.save(update_fields=["is_superuser"])


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("recruiting", "0014_invoice_status"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
