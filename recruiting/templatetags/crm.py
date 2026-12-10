from django import template

register = template.Library()


def uk_plural(n: int, one: str, few: str, many: str) -> str:
    """Українська множина: 1 день, 2 дні, 5 днів, 11 днів, 21 день."""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


@register.filter
def days(n) -> str:
    """{{ 12|days }} → «12 днів»."""
    return f"{n} {uk_plural(n, 'день', 'дні', 'днів')}"


@register.filter
def plural(n, forms: str) -> str:
    """{{ n|plural:"вакансія,вакансії,вакансій" }} → форма слова для числа n (без самого числа)."""
    one, few, many = forms.split(",")
    return uk_plural(n, one, few, many)


@register.filter
def stage_label(key) -> str:
    """{{ event.to_stage|stage_label }} → назва статусу (вбудованого або власного)."""
    from recruiting.stages import get_stage

    return get_stage(key or "").label if key else ""


@register.filter
def stage_css(key) -> str:
    """{{ a.stage|stage_css }} → клас кольору статусу."""
    from recruiting.stages import get_stage

    return get_stage(key or "").css


@register.filter
def stage_kind(key) -> str:
    """{{ value|stage_kind }} → етап воронки статусу (to_call / working / interview / hired / dropped)."""
    from recruiting.stages import get_stage

    return get_stage(key or "").kind
