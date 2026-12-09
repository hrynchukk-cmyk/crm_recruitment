"""Статуси кандидата: вбудовані (Application.Stage) і власні колонки дошки (CustomStage).

Усе, що показує чи перевіряє статуси (списки, дошка, дашборд, форми), бере їх звідси, щоб власні
статуси працювали так само, як вбудовані.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from django.core.signals import request_started
from django.db.models.signals import post_delete, post_save

from .models import Application, CustomStage

S = Application.Stage

# Етапи воронки (як на дашборді) у порядку руху кандидата.
KIND_LABELS = {
    "to_call": "Зателефонувати",
    "working": "У роботі",
    "interview": "Співбесіди",
    "hired": "Вийшли на роботу",
    "dropped": "Відмови та резерв",
}
KIND_ORDER = list(KIND_LABELS)
ACTIVE_KINDS = ("to_call", "working", "interview")

BUILTIN_KINDS = {
    S.ADDED: "to_call",
    S.NEW: "to_call",
    S.NO_ANSWER: "working",
    S.VIBER: "working",
    S.CALLBACK: "working",
    S.THINKING: "working",
    S.NO_SHOW: "working",
    S.INTERVIEW: "interview",
    S.PASSED: "interview",
    S.INTERNSHIP: "hired",
    S.HIRED: "hired",
    S.QUIT: "dropped",
    S.RESERVE: "dropped",
    S.REJECTED_BY_US: "dropped",
    S.REJECTED_BY_CANDIDATE: "dropped",
}


@dataclass(frozen=True)
class StageInfo:
    key: str
    label: str
    kind: str  # to_call / working / interview / hired / dropped
    css: str  # клас кольору для позначок і колонок
    custom: bool = False
    custom_id: int | None = None

    @property
    def active(self) -> bool:
        return self.kind in ACTIVE_KINDS

    @property
    def closed(self) -> bool:
        return not self.active

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, "")


BUILTIN = [StageInfo(value, label, BUILTIN_KINDS[value], f"stage-{value}") for value, label in S.choices]

# Власні статуси читаємо з бази не частіше ніж раз на запит (і не рідше ніж раз на кілька секунд у фонових процесах).
_local = threading.local()
_TTL = 5.0


def clear_cache(**kwargs) -> None:
    _local.custom = None


def _custom() -> list[StageInfo]:
    cached = getattr(_local, "custom", None)
    if cached is not None and time.monotonic() - cached[0] < _TTL:
        return cached[1]
    items = [
        StageInfo(c.key, c.name, c.kind, f"stage-c-{c.color}", custom=True, custom_id=c.pk)
        for c in CustomStage.objects.order_by("pk")
    ]
    _local.custom = (time.monotonic(), items)
    return items


request_started.connect(clear_cache, dispatch_uid="recruiting_stages_request")
post_save.connect(clear_cache, sender=CustomStage, dispatch_uid="recruiting_stages_save")
post_delete.connect(clear_cache, sender=CustomStage, dispatch_uid="recruiting_stages_delete")


def all_stages() -> list[StageInfo]:
    """Усі статуси в порядку за замовчуванням: спершу ті, що в роботі, потім закриті; власні — після вбудованих свого типу."""
    custom = _custom()
    active = [s for s in BUILTIN if s.active] + [s for s in custom if s.active]
    closed = [s for s in BUILTIN if s.closed] + [s for s in custom if s.closed]
    return active + closed


def stage_map() -> dict[str, StageInfo]:
    return {s.key: s for s in all_stages()}


def get_stage(key: str) -> StageInfo:
    """Інформація про статус; для невідомого (наприклад, видаленого) — нейтральний запис, щоб нічого не ламалося."""
    return stage_map().get(key) or StageInfo(key, key or "—", "working", "stage-c-grey", custom=True)


def is_valid(key: str) -> bool:
    return key in stage_map()


def choices() -> list[tuple[str, str]]:
    return [(s.key, s.label) for s in all_stages()]


def keys_of_kind(*kinds: str) -> list[str]:
    return [s.key for s in all_stages() if s.kind in kinds]


def active_keys() -> list[str]:
    return keys_of_kind(*ACTIVE_KINDS)


def board_columns(template_keys: list[str] | None, present_keys=()) -> list[tuple[StageInfo, bool]]:
    """Колонки дошки: (статус, чи це «зайва» колонка поза виглядом).

    Без вигляду — усі статуси. З виглядом — його колонки в його порядку, а в кінці ті статуси, де на цій вакансії
    є кандидати, але яких немає у вигляді, щоб нікого не загубити.
    """
    by_key = stage_map()
    if not template_keys:
        return [(s, False) for s in all_stages()]
    columns = [(by_key[k], False) for k in dict.fromkeys(template_keys) if k in by_key]
    shown = {s.key for s, _ in columns}
    extra = [k for k in by_key if k in set(present_keys) and k not in shown]
    unknown = [k for k in dict.fromkeys(present_keys) if k not in by_key]
    return columns + [(by_key[k], True) for k in extra] + [(get_stage(k), True) for k in unknown]
