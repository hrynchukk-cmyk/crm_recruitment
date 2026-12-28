"""Етап після пошуку: окремо по кожному працевлаштованому кандидату — стажування, робота, гарантійний термін, оплата.

- Працевлаштований кандидат (placement) — той, хто вже був на підприємстві: має перший день (`started_on`).
  Його етап видно зі статусу: «Стажування», «Вийшов на роботу», «Звільнився».
- Гарантійний термін рахується з першого дня (стажування), за замовчуванням 30 днів або узгоджений для вакансії.
- Підприємство платить за кожного окремо: по кандидату виконано, коли є його квитанція і він відпрацював термін.
- Вакансія переходить у «Знайдено кандидата», коли на підприємстві стільки людей, скільки потрібно,
  і у «Виконано», коли виконано стільки кандидатів, скільки потрібно.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Count, Max, Prefetch
from django.utils import timezone

from .models import Application, Vacancy
from .stages import keys_of_kind
from .templatetags.crm import uk_plural


def hired_keys() -> list[str]:
    """Статуси «на підприємстві»: «Стажування», «Вийшов на роботу» і власні колонки з етапом «Вийшли на роботу»."""
    return keys_of_kind("hired")


def format_uah(amount) -> str:
    """12000 → «12 000», 1250.5 → «1 250,50» — як пишуть суми в гривнях."""
    text = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    return text[:-3] if text.endswith(",00") else text


def _days(n: int) -> str:
    return f"{n} {uk_plural(n, 'день', 'дні', 'днів')}"


def _placements_queryset():
    return (
        Application.objects.filter(started_on__isnull=False)
        .select_related("candidate")
        .annotate(receipts_total=Count("receipts"), last_paid_on=Max("receipts__paid_on"))
        .order_by("started_on", "pk")
    )


@dataclass
class Placement:
    """Один працевлаштований кандидат: його етап, гарантійний термін і оплата."""

    application: Application
    guarantee_days: int
    active: bool  # зараз на підприємстві (стажування чи робота)
    receipts_count: int
    paid_on: date | None

    @property
    def started_on(self) -> date:
        return self.application.started_on

    @property
    def left_on(self) -> date | None:
        return None if self.active else (self.application.left_on or timezone.localdate())

    @property
    def guarantee_end(self) -> date:
        return self.started_on + timedelta(days=self.guarantee_days)

    @property
    def worked_days(self) -> int:
        end = timezone.localdate() if self.active else self.left_on
        return max((end - self.started_on).days, 0)

    @property
    def days_left(self) -> int:
        return max(self.guarantee_days - self.worked_days, 0)

    @property
    def served(self) -> bool:
        return self.worked_days >= self.guarantee_days

    @property
    def paid(self) -> bool:
        return self.receipts_count > 0

    @property
    def invoiced(self) -> bool:
        return bool(self.application.invoice_sent_on)

    @property
    def payment_state(self) -> str:
        """none — рахунок ще не виставлено; invoiced — виставлено, чекаємо оплату; paid — є квитанція."""
        if self.paid:
            return "paid"
        return "invoiced" if self.invoiced else "none"

    @property
    def done(self) -> bool:
        return bool(self.application.placement_completed_on) or (self.paid and self.served)

    @property
    def failed(self) -> bool:
        """Пішов, не відпрацювавши гарантійний термін — потрібна заміна."""
        return not self.done and not self.active and not self.served

    @property
    def progress(self) -> int:
        if not self.guarantee_days:
            return 100
        return max(0, min(100, round(100 * self.worked_days / self.guarantee_days)))

    @property
    def state(self) -> str:
        if self.done:
            return "done"
        if self.failed:
            return "failed"
        if self.served:
            return "waiting_payment"
        return "guarantee"

    @property
    def label(self) -> str:
        return {
            "done": "Виконано",
            "failed": "Пішов під час гарантійного терміну",
            "waiting_payment": "Відпрацював — чекаємо оплату",
            "guarantee": "Гарантійний термін триває",
        }[self.state]

    @property
    def guarantee_text(self) -> str:
        if self.served:
            return f"відпрацював {_days(self.guarantee_days)} (до {self.guarantee_end:%d.%m.%Y})"
        if not self.active:
            return f"відпрацював {_days(self.worked_days)} з {self.guarantee_days}"
        return f"{self.worked_days} з {self.guarantee_days} днів, залишилось {_days(self.days_left)}"

    @property
    def payment_status_text(self) -> str:
        """Стан оплати без сум і приміток — для тих, хто не бачить фінансів (адміністратори)."""
        if self.paid:
            return f"оплачено {self.paid_on:%d.%m.%Y}" if self.paid_on else "оплачено"
        if self.invoiced:
            return f"рахунок виставлено {self.application.invoice_sent_on:%d.%m.%Y} — чекаємо оплату"
        return "рахунок ще не виставлено"

    @property
    def payment_text(self) -> str:
        if self.paid:
            return f"оплачено {self.paid_on:%d.%m.%Y}" if self.paid_on else "оплачено"
        if self.invoiced:
            amount = self.application.invoice_amount
            money = f" на {format_uah(amount)} грн" if amount else ""
            return f"рахунок виставлено {self.application.invoice_sent_on:%d.%m.%Y}{money} — чекаємо оплату"
        return "рахунок ще не виставлено"


@dataclass
class OrderStatus:
    """Підсумок по вакансії: скільки людей потрібно і скільки по кому вже виконано."""

    vacancy: Vacancy
    placements: list[Placement]

    @property
    def needed(self) -> int:
        return max(self.vacancy.headcount, 1)

    @property
    def guarantee_days(self) -> int:
        return self.vacancy.guarantee_days

    @property
    def done_count(self) -> int:
        return sum(p.done for p in self.placements)

    @property
    def active_count(self) -> int:
        return sum(p.active and not p.done for p in self.placements)

    @property
    def done(self) -> bool:
        return self.done_count >= self.needed

    @property
    def missing(self) -> int:
        """Скільки місць зараз ніким не закрито (хтось пішов і його ще не замінили)."""
        return max(self.needed - self.done_count - self.active_count, 0)

    @property
    def searching(self) -> bool:
        """Вакансія ще відкрита: на підприємстві менше людей, ніж потрібно (кандидатів ведемо вже зараз)."""
        return self.vacancy.status in (Vacancy.Status.OPEN, Vacancy.Status.PAUSED)

    @property
    def state(self) -> str:
        if self.vacancy.status == Vacancy.Status.COMPLETED or self.done:
            return "done"
        if self.searching:
            return "searching"
        if self.missing:
            return "needs_replacement"
        if any(p.state == "waiting_payment" for p in self.placements):
            return "waiting_payment"
        return "guarantee"

    @property
    def label(self) -> str:
        return {
            "done": "Замовлення виконано",
            "searching": "Пошук триває",
            "needs_replacement": "Потрібна заміна",
            "waiting_payment": "Чекаємо оплату",
            "guarantee": "Гарантійний термін триває",
        }[self.state]

    @property
    def summary(self) -> str:
        if self.searching:
            on_site = self.done_count + self.active_count
            return f"на підприємстві {on_site} з {self.needed}, виконано по {self.done_count}"
        return f"виконано по {self.done_count} з {self.needed}"


def placements(vacancy: Vacancy, applications=None) -> list[Placement]:
    hired = set(hired_keys())
    applications = applications if applications is not None else list(_placements_queryset().filter(vacancy=vacancy))
    return [
        Placement(a, vacancy.guarantee_days, a.stage in hired, getattr(a, "receipts_total", 0) or 0,
                  getattr(a, "last_paid_on", None))
        for a in applications
    ]


def order_status(vacancy: Vacancy, applications=None) -> OrderStatus:
    return OrderStatus(vacancy, placements(vacancy, applications))


def with_order_data(vacancies):
    """Для списку вакансій: працевлаштовані кандидати з оплатами одним запитом (без самих файлів квитанцій)."""
    return vacancies.prefetch_related(Prefetch("applications", queryset=_placements_queryset(), to_attr="placement_apps"))


def status_from_annotated(vacancy: Vacancy) -> OrderStatus:
    return order_status(vacancy, vacancy.placement_apps)


def placement_map(vacancy: Vacancy) -> dict[int, Placement]:
    """Для дошки: стан гарантійного терміну й оплати на картках працевлаштованих кандидатів."""
    return {p.application.pk: p for p in placements(vacancy)}


def mark_found_if_filled(vacancy: Vacancy) -> bool:
    """На підприємстві (стажування чи робота) стільки людей, скільки потрібно → «Знайдено кандидата»."""
    if vacancy.status not in (Vacancy.Status.OPEN, Vacancy.Status.PAUSED):
        return False
    on_site = vacancy.applications.filter(stage__in=hired_keys()).count()
    done = vacancy.applications.filter(placement_completed_on__isnull=False).exclude(stage__in=hired_keys()).count()
    if on_site and on_site + done >= max(vacancy.headcount, 1):
        vacancy.status = Vacancy.Status.FOUND
        vacancy.save()
        return True
    return False


def mark_done_placements(vacancy: Vacancy) -> OrderStatus:
    """По кожному кандидату: оплачено і відпрацював термін → «виконано» (і поки вакансія ще відкрита)."""
    today = timezone.localdate()
    status = order_status(vacancy)
    for p in status.placements:
        if not p.application.placement_completed_on and p.paid and p.served:
            p.application.placement_completed_on = today
            p.application.save(update_fields=["placement_completed_on", "updated_at"])
    return status


def complete_if_done(vacancy: Vacancy) -> bool:
    """Позначає виконаних кандидатів; вакансія «Виконано», коли їх стільки, скільки потрібно."""
    status = mark_done_placements(vacancy)
    if vacancy.status != Vacancy.Status.FOUND:
        return False
    if status.done:
        vacancy.status = Vacancy.Status.COMPLETED
        vacancy.save()
        return True
    return False


def refresh_orders() -> int:
    """Оновлює виконаних кандидатів і вакансії (сторінки та фоновий процес worker). Повертає, скільки вакансій виконано."""
    pending = Vacancy.objects.filter(
        applications__started_on__isnull=False, applications__placement_completed_on__isnull=True
    )
    vacancies = (Vacancy.objects.filter(status=Vacancy.Status.FOUND) | pending).distinct()
    return sum(complete_if_done(v) for v in vacancies)
