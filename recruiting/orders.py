"""Етап після пошуку: працівник вийшов на роботу → оплата і гарантійний термін → замовлення виконано.

- Вакансія переходить у «Знайдено кандидата», щойно на роботу вийшло стільки людей, скільки потрібно (headcount).
- Замовлення виконано, коли є квитанція про оплату і кожен працівник відпрацював гарантійний термін
  (за замовчуванням 30 днів, або інший узгоджений), рахуючи від дати виходу на роботу.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Count, Max, OuterRef, Prefetch, Subquery
from django.utils import timezone

from .models import Application, PaymentReceipt, Vacancy
from .stages import keys_of_kind
from .templatetags.crm import uk_plural


def hired_keys() -> list[str]:
    """Статуси «вийшов на роботу»: вбудований і власні колонки з етапом «Вийшли на роботу»."""
    return keys_of_kind("hired")


def worker_start(application: Application) -> date:
    if application.started_on:
        return application.started_on
    return timezone.localtime(application.stage_changed_at).date()


def _days(n: int) -> str:
    return f"{n} {uk_plural(n, 'день', 'дні', 'днів')}"


@dataclass
class Worker:
    application: Application
    started_on: date
    guarantee_end: date
    worked_days: int
    days_left: int

    @property
    def done(self) -> bool:
        return self.days_left <= 0


@dataclass
class OrderStatus:
    vacancy: Vacancy
    workers: list[Worker]
    receipts_count: int
    paid_on: date | None

    @property
    def guarantee_days(self) -> int:
        return self.vacancy.guarantee_days

    @property
    def paid(self) -> bool:
        return self.receipts_count > 0

    @property
    def guarantee_end(self) -> date | None:
        return max((w.guarantee_end for w in self.workers), default=None)

    @property
    def days_left(self) -> int:
        return max((w.days_left for w in self.workers), default=0)

    @property
    def worked_ok(self) -> bool:
        return bool(self.workers) and all(w.done for w in self.workers)

    @property
    def done(self) -> bool:
        return self.paid and self.worked_ok

    @property
    def progress(self) -> int:
        """Скільки відсотків гарантійного терміну вже минуло (за працівником, який вийшов останнім)."""
        if not self.workers or not self.guarantee_days:
            return 100 if self.workers else 0
        worked = self.guarantee_days - self.days_left
        return max(0, min(100, round(100 * worked / self.guarantee_days)))

    @property
    def state(self) -> str:
        if self.vacancy.status == Vacancy.Status.COMPLETED:
            return "done"
        if not self.workers:
            return "no_worker"
        if self.done:
            return "done"
        if self.worked_ok:
            return "waiting_payment"
        return "guarantee"

    @property
    def guarantee_text(self) -> str:
        if not self.workers:
            return "—"
        if self.worked_ok:
            return f"відпрацьовано (до {self.guarantee_end:%d.%m.%Y})"
        return f"залишилось {_days(self.days_left)} (до {self.guarantee_end:%d.%m.%Y})"

    @property
    def payment_text(self) -> str:
        if not self.paid:
            return "очікує оплати"
        return f"оплачено {self.paid_on:%d.%m.%Y}" if self.paid_on else "оплачено"

    @property
    def label(self) -> str:
        return {
            "done": "Замовлення виконано",
            "no_worker": "Немає працівника на роботі",
            "waiting_payment": "Термін відпрацьовано — чекаємо оплату",
            "guarantee": "Гарантійний термін триває",
        }[self.state]


def order_status(vacancy: Vacancy, hired: list[Application] | None = None,
                 receipts_count: int | None = None, paid_on: date | None = None) -> OrderStatus:
    if hired is None:
        hired = list(vacancy.applications.filter(stage__in=hired_keys()).select_related("candidate"))
    if receipts_count is None:
        stats = vacancy.receipts.aggregate(n=Count("pk"), last=Max("paid_on"))
        receipts_count, paid_on = stats["n"], stats["last"]
    today = timezone.localdate()
    workers = []
    for application in sorted(hired, key=worker_start):
        started = worker_start(application)
        end = started + timedelta(days=vacancy.guarantee_days)
        workers.append(Worker(application, started, end, max((today - started).days, 0), (end - today).days))
    return OrderStatus(vacancy, workers, receipts_count or 0, paid_on)


def with_order_data(vacancies):
    """Для списку вакансій: працівники та оплата одним запитом (без завантаження самих файлів квитанцій)."""
    receipts = PaymentReceipt.objects.filter(vacancy=OuterRef("pk")).values("vacancy")
    return vacancies.prefetch_related(
        Prefetch(
            "applications",
            queryset=Application.objects.filter(stage__in=hired_keys()).select_related("candidate"),
            to_attr="hired_apps",
        )
    ).annotate(
        receipts_total=Subquery(receipts.annotate(n=Count("pk")).values("n")[:1]),
        last_paid_on=Subquery(receipts.annotate(d=Max("paid_on")).values("d")[:1]),
    )


def status_from_annotated(vacancy: Vacancy) -> OrderStatus:
    return order_status(vacancy, vacancy.hired_apps, vacancy.receipts_total or 0, vacancy.last_paid_on)


def mark_found_if_filled(vacancy: Vacancy) -> bool:
    """Вийшло на роботу стільки людей, скільки потрібно → вакансія переходить у «Знайдено кандидата»."""
    if vacancy.status not in (Vacancy.Status.OPEN, Vacancy.Status.PAUSED):
        return False
    hired = vacancy.applications.filter(stage__in=hired_keys()).count()
    if hired and hired >= max(vacancy.headcount, 1):
        vacancy.status = Vacancy.Status.FOUND
        vacancy.save()
        return True
    return False


def complete_if_done(vacancy: Vacancy) -> bool:
    """Оплачено і гарантійний термін відпрацьовано → «Виконано»."""
    if vacancy.status != Vacancy.Status.FOUND:
        return False
    if order_status(vacancy).done:
        vacancy.status = Vacancy.Status.COMPLETED
        vacancy.save()
        return True
    return False


def refresh_orders() -> int:
    """Переводить у «Виконано» всі знайдені вакансії, де вже є оплата і минув гарантійний термін."""
    return sum(complete_if_done(v) for v in Vacancy.objects.filter(status=Vacancy.Status.FOUND))
