"""Ролі користувачів CRM.

* **Суперкористувач** — суперкористувач Django: бачить і робить усе, і лише він бачить фінанси — суми
  виставлених рахунків і оплат, квитанції — та «Перенесення даних»; лише він призначає й змінює суперкористувачів.
* **Адміністратор** — співробітник (доступ до «Адмінки») у групі «Адміністратор»: усе, що є в CRM, зокрема
  «Команда», етап «Знайдено кандидата» / «Виконано» (стан оплати без сум), але без фінансів.
* **Рекрутер** — член групи «Рекрутер»: повний доступ до «Дашборду» й «Вакансій» (вакансії,
  кандидати, статуси, імпорт, синхронізація з Work.ua), «Підприємства» — лише перегляд,
  без «Адмінки» та «Команди».

Права груп — звичайні дозволи Django; синхронізуються після кожного `migrate` (див. apps.py),
тож списки нижче — єдине джерело правди.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission

RECRUITER_GROUP = "Рекрутер"
ADMIN_GROUP = "Адміністратор"

SUPERUSER = "superuser"
ADMIN = "admin"
RECRUITER = "recruiter"
ROLE_CHOICES = [(SUPERUSER, "Суперкористувач"), (ADMIN, "Адміністратор"), (RECRUITER, "Рекрутер")]
ROLE_LABELS = dict(ROLE_CHOICES)

# model → дії (view/add/change/delete) для рекрутера
RECRUITER_PERMISSIONS = {
    "vacancy": ("view", "add", "change"),
    "candidate": ("view", "add", "change"),
    "application": ("view", "add", "change"),
    "applicationevent": ("view", "add"),
    "company": ("view",),  # «Підприємства» — лише перегляд
}

# Адміністратор має всі права CRM, крім фінансів (квитанції про оплату бачить лише суперкористувач).
FINANCE_MODELS = {"paymentreceipt"}


def recruiter_codenames() -> list[str]:
    return [f"{action}_{model}" for model, actions in RECRUITER_PERMISSIONS.items() for action in actions]


def ensure_roles(**kwargs) -> Group:
    """Створює/оновлює групи «Рекрутер» і «Адміністратор» з потрібними правами (ідемпотентно)."""
    group, _ = Group.objects.get_or_create(name=RECRUITER_GROUP)
    group.permissions.set(
        Permission.objects.filter(content_type__app_label="recruiting", codename__in=recruiter_codenames())
    )
    admins, _ = Group.objects.get_or_create(name=ADMIN_GROUP)
    admins.permissions.set(
        Permission.objects.filter(content_type__app_label="recruiting").exclude(content_type__model__in=FINANCE_MODELS)
    )
    return group


def _in_group(user, name: str) -> bool:
    return bool(user.pk) and user.groups.filter(name=name).exists()


def role_of(user) -> str:
    if user.is_superuser:
        return SUPERUSER
    if _in_group(user, ADMIN_GROUP):
        return ADMIN
    if _in_group(user, RECRUITER_GROUP):
        return RECRUITER
    return ""


def role_label(user) -> str:
    return ROLE_LABELS.get(role_of(user), "Без ролі")


def set_role(user, role: str) -> None:
    """Призначає роль (користувач має бути збережений)."""
    ensure_roles()
    recruiters, admins = Group.objects.get(name=RECRUITER_GROUP), Group.objects.get(name=ADMIN_GROUP)
    if role == SUPERUSER:
        user.is_superuser = True
        user.is_staff = True  # доступ до «Адмінки»
        user.groups.remove(recruiters, admins)
    elif role == ADMIN:
        user.is_superuser = False  # без фінансів
        user.is_staff = True  # доступ до «Адмінки» (лише до моделей CRM, без користувачів і квитанцій)
        user.groups.remove(recruiters)
        user.groups.add(admins)
    elif role == RECRUITER:
        user.is_superuser = False
        user.is_staff = False  # без «Адмінки»
        user.groups.remove(admins)
        user.groups.add(recruiters)
    else:
        raise ValueError(f"Невідома роль: {role}")
    user.save(update_fields=["is_superuser", "is_staff"])


def is_admin(user) -> bool:
    """Адміністратор або суперкористувач: «Команда», етап після найму, налаштування."""
    if not (user and user.is_authenticated and user.is_active):
        return False
    return user.is_superuser or _in_group(user, ADMIN_GROUP)


def sees_finance(user) -> bool:
    """Суми рахунків і оплат, квитанції, «Перенесення даних» — лише суперкористувач."""
    return bool(user and user.is_authenticated and user.is_active and user.is_superuser)


def active_superusers_count() -> int:
    return get_user_model().objects.filter(is_active=True, is_superuser=True).count()


def active_admins_count() -> int:
    """Активні адміністратори й суперкористувачі (хтось має лишатися, щоб керувати командою)."""
    from django.db.models import Q

    return (
        get_user_model().objects.filter(is_active=True)
        .filter(Q(is_superuser=True) | Q(groups__name=ADMIN_GROUP)).distinct().count()
    )
