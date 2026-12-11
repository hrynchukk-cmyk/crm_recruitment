from django.utils.functional import SimpleLazyObject


def workua(request):
    """Стан інтеграції з Work.ua для шаблонів (запит до БД — лише якщо шаблон його використає)."""
    from django.conf import settings

    from .integrations.workua import is_enabled
    from .models import WorkUaSyncState

    return {
        "workua_enabled": is_enabled(),
        "workua_state": SimpleLazyObject(WorkUaSyncState.get),
        "workua_sync_minutes": settings.WORKUA.get("SYNC_MINUTES", 15),
    }


def nav_counts(request):
    """Лічильник у меню «Стажування»: скільки людей виходить на стажування сьогодні (рахується, лише якщо меню показане)."""
    def internships_today():
        user = getattr(request, "user", None)
        if not (user and user.is_authenticated and user.has_perm("recruiting.view_application")):
            return 0
        from django.utils import timezone

        from .models import Application

        return Application.objects.filter(stage=Application.Stage.INTERNSHIP, started_on=timezone.localdate()).count()

    return {"internships_today": SimpleLazyObject(internships_today)}
