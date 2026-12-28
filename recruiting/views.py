from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .dashboard import build_dashboard
from .forms import (
    AddCandidateForm,
    CandidateForm,
    CompanyForm,
    ImportForm,
    NoteForm,
    NoteInlineForm,
    ReceiptForm,
    StartForm,
    CustomStageForm,
    GuaranteeForm,
    StageForm,
    TeamUserForm,
    TransferImportForm,
    VacancyForm,
)
from .importer import import_csv
from .integrations.workua import WorkUaError, get_client, sync_all, sync_one
from .models import (
    WORKUA_EXPIRING_DAYS,
    Application,
    BoardTemplate,
    Candidate,
    Company,
    CustomStage,
    PaymentReceipt,
    Vacancy,
    workua_expiring_q,
    workua_inactive_q,
)
from .roles import is_admin, role_label, role_of, sees_finance
from .orders import (
    complete_if_done,
    mark_done_placements,
    mark_found_if_filled,
    order_status,
    placement_map,
    refresh_orders,
    status_from_annotated,
    with_order_data,
)
from .services import add_note, attach_candidate, change_stage, find_existing_candidate
from .stages import KIND_LABELS, active_keys, all_stages, board_columns, get_stage, keys_of_kind, stage_map
from .stages import is_valid as stage_is_valid
from .transfer import MAX_SIZE as TRANSFER_MAX_SIZE, TransferError, current_counts, export_data, import_data

VACANCY_VIEWS = ("list", "board")

# Кнопки швидкого результату дзвінка на картці кандидата.
QUICK_STAGES = [
    Application.Stage.NO_ANSWER,
    Application.Stage.VIBER,
    Application.Stage.CALLBACK,
    Application.Stage.THINKING,
    Application.Stage.INTERVIEW,
    Application.Stage.REJECTED_BY_US,
    Application.Stage.REJECTED_BY_CANDIDATE,
]


def _safe_next(request, fallback: str) -> str:
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return fallback


def _channel_count(channel: str, *, new_only: bool = False) -> Count:
    condition = Q(applications__channel=channel)
    if new_only:
        condition &= Q(applications__stage__in=[Application.Stage.ADDED, Application.Stage.NEW])
    return Count("applications", filter=condition)


@login_required
@permission_required("recruiting.view_vacancy", raise_exception=True)
def vacancy_list(request):
    status = request.GET.get("status", Vacancy.Status.OPEN)
    admin = is_admin(request.user)
    # «Знайдено кандидата» й «Виконано» — етап після пошуку, його бачить лише адміністратор.
    if not admin and status in Vacancy.ORDER_STATUSES:
        status = Vacancy.Status.OPEN
    if admin and status in (Vacancy.Status.FOUND, "all"):
        refresh_orders()
    C = Application.Channel
    vacancies = Vacancy.objects.select_related("company", "recruiter").annotate(
        responses=_channel_count(C.RESPONSE),
        responses_new=_channel_count(C.RESPONSE, new_only=True),
        recommended=_channel_count(C.RECOMMENDED),
        recommended_new=_channel_count(C.RECOMMENDED, new_only=True),
        sourced=_channel_count(C.SOURCED),
        sourced_new=_channel_count(C.SOURCED, new_only=True),
        interviews=Count("applications", filter=Q(applications__stage=Application.Stage.INTERVIEW)),
        hired=Count("applications", filter=Q(applications__stage__in=keys_of_kind("hired"))),
    ).order_by("status", "-created_at", "-pk")  # явно: запит з підрахунками не бере сортування з моделі
    if not admin:
        vacancies = vacancies.exclude(status__in=Vacancy.ORDER_STATUSES)
    if status != "all":
        vacancies = vacancies.filter(status=status)
    order_view = status in Vacancy.ORDER_STATUSES
    if order_view:
        vacancies = with_order_data(vacancies.order_by("-found_on", "-pk"))
    if request.GET.get("mine"):
        vacancies = vacancies.filter(recruiter=request.user)
    unassigned_only = request.GET.get("company") == "none"
    if unassigned_only:
        vacancies = vacancies.filter(company__isnull=True)
    # Відкриті в CRM вакансії, чиє оголошення на Work.ua вже не працює або скоро закінчиться.
    workua_filter = request.GET.get("workua")
    if workua_filter == "inactive":
        vacancies = vacancies.filter(workua_inactive_q())
    elif workua_filter == "expiring":
        vacancies = vacancies.filter(workua_expiring_q())
    else:
        workua_filter = ""
    open_vacancies = Vacancy.objects.filter(status=Vacancy.Status.OPEN)
    rows = [(v, status_from_annotated(v)) for v in vacancies] if order_view else None
    order_counts = dict(
        Vacancy.objects.filter(status__in=Vacancy.ORDER_STATUSES).values_list("status").annotate(n=Count("pk"))
    ) if admin else {}
    return render(
        request,
        "recruiting/vacancy_list.html",
        {
            "vacancies": vacancies,
            "order_rows": rows,
            "order_counts": order_counts,
            "status": status,
            "statuses": [
                (value, label, order_counts.get(value)) for value, label in Vacancy.Status.choices
                if admin or value not in Vacancy.ORDER_STATUSES
            ],
            "unassigned_only": unassigned_only,
            "unassigned_count": Vacancy.objects.filter(company__isnull=True).exclude(status=Vacancy.Status.CLOSED).count(),
            "workua_filter": workua_filter,
            "workua_inactive_count": open_vacancies.filter(workua_inactive_q()).count(),
            "workua_expiring_count": open_vacancies.filter(workua_expiring_q()).count(),
            "workua_expiring_days": WORKUA_EXPIRING_DAYS,
        },
    )


@login_required
@permission_required("recruiting.change_vacancy", raise_exception=True)
@require_POST
def workua_sync_all(request):
    """Кнопка «Синхронізувати з Work.ua»: вакансії, відгуки, збережені кандидати."""
    try:
        result = sync_all(user=request.user)
    except WorkUaError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, result.summary())
        for error in result.errors[:5]:
            messages.warning(request, error)
    return redirect(_safe_next(request, reverse("recruiting:vacancy_list")))


@login_required
@permission_required("recruiting.view_vacancy", raise_exception=True)
def dashboard(request):
    include_paused = bool(request.GET.get("paused"))
    mine = bool(request.GET.get("mine"))
    data = build_dashboard(include_paused=include_paused, recruiter=request.user if mine else None)
    return render(
        request,
        "recruiting/dashboard.html",
        {
            "data": data,
            "include_paused": include_paused,
            "mine": mine,
            "pipeline": list(KIND_LABELS.items()),
        },
    )


@login_required
@permission_required("recruiting.view_company", raise_exception=True)
def company_list(request):
    companies = Company.objects.annotate(
        open_vacancies=Count("vacancies", filter=Q(vacancies__status=Vacancy.Status.OPEN)),
        all_vacancies=Count("vacancies"),
    )
    return render(request, "recruiting/company_list.html", {"companies": companies})


@login_required
@permission_required("recruiting.view_company", raise_exception=True)
def company_form(request, pk=None):
    company = get_object_or_404(Company, pk=pk) if pk else None
    can_edit = request.user.has_perm("recruiting.change_company" if company else "recruiting.add_company")
    if not can_edit:
        if company is None or request.method == "POST":
            raise PermissionDenied("Змінювати підприємства може лише адміністратор.")
        # Рекрутер: картка підприємства лише для перегляду.
        return render(
            request,
            "recruiting/company_detail.html",
            {"company": company, "vacancies": company.vacancies.exclude(status=Vacancy.Status.CLOSED)},
        )
    form = CompanyForm(request.POST or None, instance=company)
    if request.method == "POST" and form.is_valid():
        company = form.save()
        messages.success(
            request,
            f"Підприємство «{company}» збережено."
            + ("" if company.has_location else " Точку на карті не вказано — на дашборді його не буде видно."),
        )
        return redirect(_safe_next(request, reverse("recruiting:company_list")))
    return render(
        request,
        "recruiting/company_form.html",
        {"form": form, "company": company, "next": request.GET.get("next", "")},
    )


@login_required
def vacancy_form(request, pk=None):
    vacancy = get_object_or_404(Vacancy, pk=pk) if pk else None
    if not request.user.has_perm("recruiting.change_vacancy" if vacancy else "recruiting.add_vacancy"):
        raise PermissionDenied
    form = VacancyForm(
        request.POST or None,
        instance=vacancy,
        initial=None if vacancy else {"recruiter": request.user},
        can_add_company=request.user.has_perm("recruiting.add_company"),
        can_manage_orders=is_admin(request.user),
    )
    if request.method == "POST" and form.is_valid():
        vacancy = form.save()
        messages.success(request, f"Вакансію «{vacancy.title}» збережено.")
        # Після збереження — на вкладку «Вакансії», на фільтр зі статусом цієї вакансії, з підсвіченим рядком.
        return redirect(f"{reverse('recruiting:vacancy_list')}?status={vacancy.status}&saved={vacancy.pk}")
    return render(request, "recruiting/vacancy_form.html", {"form": form, "vacancy": vacancy})


def _order_context(request, vacancy) -> dict:
    """Блок «Замовлення» (працівники, гарантійний термін, рахунки й оплата) — для адміністратора.

    З'являється, щойно хтось із кандидатів вакансії на підприємстві (стажування чи робота), навіть поки вакансія
    ще відкрита: підприємство платить за кожного окремо.
    """
    if not is_admin(request.user):
        return {}
    complete_if_done(vacancy)
    order = order_status(vacancy)
    if not (vacancy.is_order_stage or order.placements):
        return {}
    receipts = list(vacancy.receipts.defer("data"))
    for placement in order.placements:  # у кожного кандидата — свої квитанції
        placement.receipts = [r for r in receipts if r.application_id == placement.application.pk]
    return {
        "order": order,
        "order_back": vacancy.get_absolute_url() + "#order",
        "loose_receipts": [r for r in receipts if r.application_id is None],
        "today": timezone.localdate(),
    }


def _placement_context(request, application) -> dict:
    """Картка кандидата: його гарантійний термін і оплата — для адміністратора, щойно він на підприємстві."""
    if not (is_admin(request.user) and application.started_on):
        return {}
    vacancy = application.vacancy
    mark_done_placements(vacancy)
    placement = placement_map(vacancy).get(application.pk)
    if placement is None:
        return {}
    placement.receipts = list(application.receipts.defer("data"))
    return {"placement": placement, "today": timezone.localdate(),
            "placement_back": application.get_absolute_url() + "#payment"}


@login_required
@permission_required("recruiting.view_vacancy", raise_exception=True)
def vacancy_detail(request, pk):
    vacancy = get_object_or_404(Vacancy.objects.select_related("company", "recruiter", "board_template"), pk=pk)
    stage = request.GET.get("stage", "active")
    query = request.GET.get("q", "").strip()
    # Вигляд «Список» або «Дошка» запам'ятовуємо для користувача, щоб не перемикати на кожній вакансії.
    view = request.GET.get("view")
    if view in VACANCY_VIEWS:
        request.session["vacancy_view"] = view
    else:
        view = request.session.get("vacancy_view", "list")
        if view not in VACANCY_VIEWS:
            view = "list"

    all_applications = vacancy.applications.all()
    counts: dict[tuple[str, str], int] = {
        (ch, st): n
        for ch, st, n in all_applications.values_list("channel", "stage").annotate(n=Count("id")).values_list(
            "channel", "stage", "n"
        )
    }

    def count(ch=None, stages=None):
        return sum(n for (c, s), n in counts.items() if (ch is None or c == ch) and (stages is None or s in stages))

    # Розділи (Відгуки / Рекомендовані / Підібрані) — не окремі вкладки: на сторінці завжди всі кандидати вакансії,
    # а звідки людина, видно на картці й у колонці «Розділ».
    summary = {
        "total": count(),
        "to_call": count(None, [Application.Stage.NEW]),
        "added": count(None, [Application.Stage.ADDED]),
        "by_channel": [(label, count(value)) for value, label in Application.Channel.choices if count(value)],
    }
    known_stages = all_stages()
    stage_tabs = [("active", "Усі в роботі", count(None, active_keys()))]
    stage_tabs += [(s.key, s.label, count(None, [s.key])) for s in known_stages]
    stage_tabs.append(("all", "Усі", count()))

    applications = all_applications.select_related("candidate")
    if query:
        applications = applications.filter(
            Q(candidate__full_name__icontains=query)
            | Q(candidate__phone__icontains=query)
            | Q(note__icontains=query)
        )

    columns = []
    if view == "board":
        # Дошка: колонки з вигляду вакансії (або всі статуси), зверху — ті, кого перемістили останніми.
        by_stage: dict[str, list] = {}
        for application in applications.order_by("-stage_changed_at", "-pk"):
            by_stage.setdefault(application.stage, []).append(application)
        template_keys = vacancy.board_template.columns if vacancy.board_template else None
        present = [st for (ch, st), n in counts.items() if n]
        columns = [
            {"stage": info, "items": by_stage.get(info.key, []), "extra": extra}
            for info, extra in board_columns(template_keys, present)
        ]
        if is_admin(request.user):
            # Адміністратору на картках працевлаштованих — гарантійний термін і оплата по кожному окремо.
            placements_by_app = placement_map(vacancy)
            for column in columns:
                for application in column["items"]:
                    application.placement = placements_by_app.get(application.pk)
    elif stage == "active":
        applications = applications.filter(stage__in=active_keys())
    elif stage in {s.key for s in known_stages}:
        applications = applications.filter(stage=stage)

    return render(
        request,
        "recruiting/vacancy_detail.html",
        {
            "vacancy": vacancy,
            "applications": applications,
            "summary": summary,
            "stage_tabs": stage_tabs,
            "stage": stage,
            "query": query,
            "stage_choices": [(s.key, s.label) for s in known_stages],
            "stage_css": {s.key: s.css for s in known_stages},
            "district_labels": dict(Candidate.District.choices),
            "view": view,
            "columns": columns,
            "board_templates": BoardTemplate.objects.all() if view == "board" else [],
            **_order_context(request, vacancy),
        },
    )


@login_required
@permission_required("recruiting.change_vacancy", raise_exception=True)
@require_POST
def vacancy_sync_workua(request, pk):
    vacancy = get_object_or_404(Vacancy, pk=pk)
    try:
        result = sync_one(vacancy, user=request.user)
    except WorkUaError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, result.summary())
    return redirect(vacancy)


@login_required
@permission_required("recruiting.add_candidate", raise_exception=True)
def vacancy_add_candidate(request, pk):
    vacancy = get_object_or_404(Vacancy, pk=pk)
    initial = {"city": vacancy.city}
    if request.GET.get("channel") in Application.Channel.values:
        initial["channel"] = request.GET["channel"]
    form = AddCandidateForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        response_id = form.workua_response_id()
        existing = response_id and vacancy.applications.filter(workua_response_id=response_id).first()
        if existing:
            messages.warning(request, f"Це посилання вже є на вакансії: {existing.candidate}.")
            return redirect(existing)
        candidate = find_existing_candidate(
            phone=data["phone"], email=data["email"], workua_resume_id=form.workua_resume_id()
        )
        if candidate:
            messages.info(request, f"Кандидат уже є в базі ({candidate}), додано наявного — без дубліката.")
        else:
            candidate = form.save()
        application, created = attach_candidate(
            vacancy,
            candidate,
            channel=data["channel"],
            source=candidate.source,
            user=request.user,
            workua_response_id=response_id,
            stage=Application.Stage.ADDED,  # додані вручну — окрема колонка «Доданий», а не «Зателефонувати»
        )
        if not created:
            messages.warning(
                request, f"Цей кандидат уже є на вакансії (розділ «{application.get_channel_display()}»)."
            )
        elif data["note"]:
            application.note = data["note"]
            application.save(update_fields=["note", "updated_at"])
        if "add_another" in request.POST:
            messages.success(request, f"Додано: {candidate}.")
            return redirect(reverse("recruiting:vacancy_add_candidate", args=[vacancy.pk]) + f"?channel={data['channel']}")
        return redirect(application)
    return render(request, "recruiting/candidate_form.html", {"form": form, "vacancy": vacancy})


@login_required
@permission_required("recruiting.add_candidate", raise_exception=True)
def vacancy_import(request, pk):
    vacancy = get_object_or_404(Vacancy, pk=pk)
    form = ImportForm(request.POST or None, request.FILES or None)
    result = None
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        if upload.size > 5 * 1024 * 1024:
            form.add_error("file", "Файл завеликий (максимум 5 МБ).")
        else:
            try:
                result = import_csv(
                    vacancy, upload.read(), default_channel=form.cleaned_data["channel"], user=request.user
                )
            except ValueError as exc:
                form.add_error("file", str(exc))
            else:
                if not result.errors:
                    messages.success(request, result.summary())
                    return redirect(vacancy.get_absolute_url() + "?channel=all")
    return render(request, "recruiting/vacancy_import.html", {"vacancy": vacancy, "form": form, "result": result})


@login_required
@permission_required("recruiting.view_application", raise_exception=True)
def application_detail(request, pk):
    application = get_object_or_404(
        Application.objects.select_related("candidate", "vacancy__company"), pk=pk
    )
    other_applications = application.candidate.applications.exclude(pk=application.pk).select_related(
        "vacancy__company"
    )
    stage_labels = dict(Application.Stage.choices)
    initial_stage = request.GET.get("stage")
    if not stage_is_valid(initial_stage or ""):
        initial_stage = application.stage
    return render(
        request,
        "recruiting/application_detail.html",
        {
            "application": application,
            "candidate": application.candidate,
            "events": application.events.select_related("author"),
            **_placement_context(request, application),
            "can_edit_start": request.user.has_perm("recruiting.change_application")
            and (application.started_on is not None or application.stage in keys_of_kind("hired")),
            "stage_form": StageForm(
                initial={"stage": initial_stage, "interview_at": application.interview_at,
                         "started_on": application.started_on, "start_time": application.start_time}
            ),
            "note_form": NoteForm(),
            "quick_stages": [(s.value, stage_labels[s]) for s in QUICK_STAGES],
            "channel_choices": Application.Channel.choices,
            "other_applications": other_applications,
        },
    )


@login_required
@permission_required("recruiting.change_application", raise_exception=True)
@require_POST
def application_stage(request, pk):
    application = get_object_or_404(Application.objects.select_related("candidate"), pk=pk)
    # Дошка кандидатів змінює статус перетягуванням картки і чекає відповідь JSON, а не перехід на іншу сторінку.
    wants_json = request.headers.get("X-Requested-With") == "fetch"
    form = StageForm(request.POST)
    if not form.is_valid():
        if wants_json:
            return JsonResponse({"ok": False, "error": "Невірні дані статусу."}, status=400)
        messages.error(request, "Невірні дані статусу.")
        return redirect(application)

    new_stage = form.cleaned_data["stage"]
    interview_at = form.cleaned_data["interview_at"]
    comment = form.cleaned_data["comment"].strip()
    fix_on_card = reverse("recruiting:application_detail", args=[pk]) + f"?stage={new_stage}#status"

    # Запросили на співбесіду без дати — відкриваємо картку, щоб рекрутер її вказав.
    if new_stage == Application.Stage.INTERVIEW and not interview_at and not application.interview_at:
        if wants_json:
            return JsonResponse(
                {"ok": False, "error": "Вкажіть дату і час співбесіди.", "need_interview_at": True}, status=400
            )
        messages.info(request, f"{application.candidate}: вкажіть дату і час співбесіди.")
        return redirect(fix_on_card)


    if interview_at and interview_at != application.interview_at:
        application.interview_at = interview_at
        application.save(update_fields=["interview_at", "updated_at"])
        when = timezone.localtime(interview_at).strftime("%d.%m.%Y %H:%M")
        comment = f"Співбесіда: {when}" + (f"\n{comment}" if comment else "")

    # Перший день (стажування) з часом: вказують у вікні зміни статусу; без дати — сьогодні.
    started_on, start_time = form.cleaned_data["started_on"], form.cleaned_data["start_time"]
    entering_site = new_stage in keys_of_kind("hired") and (started_on or start_time)
    if entering_site:
        day = (started_on or application.started_on or timezone.localdate()).strftime("%d.%m.%Y")
        comment = f"Перший день: {day}" + (f" о {start_time:%H:%M}" if start_time else "") + (f"\n{comment}" if comment else "")

    changed = change_stage(application, new_stage, user=request.user, comment=comment)
    if entering_site and not application.placement_completed_on:
        _set_start(application, started_on, start_time)
    vacancy_message = ""
    if changed and mark_found_if_filled(application.vacancy):
        vacancy_message = (
            f"Вакансію «{application.vacancy.title}» перенесено в «Знайдено кандидата»: усі місця закрито. "
            "Далі оплату й гарантійний термін веде адміністратор."
        )
    if wants_json:
        interview = timezone.localtime(application.interview_at) if application.interview_at else None
        return JsonResponse({
            "ok": True,
            "stage": application.stage,
            "label": application.get_stage_display(),
            "interview_at": interview.isoformat() if interview else "",
            "interview_display": interview.strftime("%d.%m %H:%M") if interview else "",
            "start_display": application.start_short if application.stage in keys_of_kind("hired") else "",
            "vacancy_message": vacancy_message,
        })
    if vacancy_message:
        messages.info(request, vacancy_message)
    if changed:
        messages.success(request, f"{application.candidate}: статус «{application.get_stage_display()}».")
    elif comment:
        messages.success(request, "Збережено.")
    return redirect(_safe_next(request, application.get_absolute_url()))


def _set_start(application, started_on, start_time) -> None:
    fields = []
    if started_on and started_on != application.started_on:
        application.started_on = started_on
        fields.append("started_on")
    if start_time != application.start_time:
        application.start_time = start_time
        fields.append("start_time")
    if fields:
        application.save(update_fields=[*fields, "updated_at"])


@login_required
@permission_required("recruiting.change_application", raise_exception=True)
@require_POST
def application_start(request, pk):
    """Змінити перший день (стажування) і час — з картки кандидата."""
    application = get_object_or_404(Application.objects.select_related("candidate"), pk=pk)
    form = StartForm(request.POST)
    if not application.started_on and application.stage not in keys_of_kind("hired"):
        messages.error(request, "Перший день вказують, коли кандидат іде на стажування чи виходить на роботу.")
    elif form.is_valid():
        old = application.start_display
        _set_start(application, form.cleaned_data["started_on"], form.cleaned_data["start_time"])
        if application.start_display != old:
            add_note(application, f"Перший день змінено: {old or '—'} → {application.start_display}", request.user)
        messages.success(request, f"{application.candidate}: перший день — {application.start_display}.")
        if application.vacancy.status == Vacancy.Status.FOUND:
            complete_if_done(application.vacancy)
    else:
        messages.error(request, "Вкажіть дату першого дня.")
    return redirect(_safe_next(request, application.get_absolute_url() + "#status"))


@login_required
@permission_required("recruiting.change_application", raise_exception=True)
@require_POST
def application_note(request, pk):
    application = get_object_or_404(Application, pk=pk)
    form = NoteForm(request.POST)
    if form.is_valid():
        add_note(application, form.cleaned_data["text"], user=request.user)
    return redirect(application)


@login_required
@permission_required("recruiting.change_application", raise_exception=True)
@require_POST
def application_note_inline(request, pk):
    """Зберігає «Примітку» прямо з таблиці кандидатів (як клітинку в Google Таблиці)."""
    application = get_object_or_404(Application, pk=pk)
    form = NoteInlineForm(request.POST)
    if not form.is_valid():
        if request.headers.get("X-Requested-With") == "fetch":
            return JsonResponse({"ok": False}, status=400)
        messages.error(request, "Примітка задовга.")
        return redirect(application)
    application.note = form.cleaned_data["note"].strip()
    application.save(update_fields=["note", "updated_at"])
    if request.headers.get("X-Requested-With") == "fetch":
        return JsonResponse({"ok": True})
    return redirect(_safe_next(request, application.get_absolute_url()))


@login_required
@permission_required("recruiting.view_application", raise_exception=True)
def application_workua_file(request, pk):
    """Файл резюме з відгуку на Work.ua: отримуємо тимчасове посилання (≈5 хв) і одразу переходимо."""
    application = get_object_or_404(Application.objects.select_related("vacancy"), pk=pk)
    response_id = application.workua_response_id
    if not (application.workua_has_file and application.vacancy.workua_job_id and response_id.isdigit()):
        messages.error(request, "Для цього кандидата немає файлу резюме на Work.ua.")
        return redirect(application)
    try:
        url = get_client().response_file_url(application.vacancy.workua_job_id, response_id)
    except WorkUaError as exc:
        messages.error(request, str(exc))
        return redirect(application)
    return redirect(url)


@login_required
@permission_required("recruiting.change_application", raise_exception=True)
@require_POST
def application_channel(request, pk):
    """Перенести кандидата в інший розділ вакансії (якщо потрапив не туди)."""
    application = get_object_or_404(Application, pk=pk)
    channel = request.POST.get("channel")
    if channel in Application.Channel.values and channel != application.channel:
        old = application.get_channel_display()
        application.channel = channel
        application.save(update_fields=["channel", "updated_at"])
        add_note(application, f"Перенесено з розділу «{old}» у «{application.get_channel_display()}».", request.user)
    return redirect(application)


@login_required
@permission_required("recruiting.change_candidate", raise_exception=True)
def candidate_edit(request, pk):
    candidate = get_object_or_404(Candidate, pk=pk)
    form = CandidateForm(request.POST or None, instance=candidate)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Дані кандидата збережено.")
        return redirect(_safe_next(request, "recruiting:vacancy_list"))
    return render(
        request,
        "recruiting/candidate_form.html",
        {"form": form, "candidate": candidate, "next": request.GET.get("next", "")},
    )


# ----------------------------------------------------------------- Команда (лише адміністратор)


def admin_required(view):
    """Лише для адміністраторів і суперкористувача."""

    @login_required
    def wrapper(request, *args, **kwargs):
        if not is_admin(request.user):
            raise PermissionDenied("Керувати командою може лише адміністратор.")
        return view(request, *args, **kwargs)

    wrapper.__name__ = view.__name__
    return wrapper


def finance_required(view):
    """Суми рахунків і оплат, квитанції, «Перенесення даних» — лише суперкористувач."""

    @login_required
    def wrapper(request, *args, **kwargs):
        if not sees_finance(request.user):
            raise PermissionDenied("Рахунки й оплати бачить лише суперкористувач.")
        return view(request, *args, **kwargs)

    wrapper.__name__ = view.__name__
    return wrapper


@admin_required
def team_list(request):
    users = get_user_model().objects.order_by("-is_active", "-is_superuser", "first_name", "username").prefetch_related("groups")
    me_finance = sees_finance(request.user)
    rows = [
        {"user": u, "role": role_label(u), "role_key": role_of(u), "can_edit": me_finance or not u.is_superuser}
        for u in users
    ]
    return render(request, "recruiting/team_list.html", {"rows": rows})


@admin_required
def team_user_form(request, pk=None):
    target = get_object_or_404(get_user_model(), pk=pk) if pk else None
    if target is not None and target.is_superuser and not sees_finance(request.user):
        raise PermissionDenied("Суперкористувача може змінювати лише суперкористувач.")
    form = TeamUserForm(request.POST or None, instance=target, acting_user=request.user)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        if user == request.user and form.cleaned_data.get("password1"):
            update_session_auth_hash(request, user)  # не розлогінювати себе після зміни пароля
        messages.success(request, f"Користувача «{user.get_full_name() or user.username}» збережено ({role_label(user)}).")
        return redirect("recruiting:team_list")
    return render(request, "recruiting/team_form.html", {"form": form, "target": target})


@finance_required
def data_transfer(request):
    """Перенесення всіх даних між копіями CRM (з комп'ютера в хмару) файлом — без прямого доступу до бази."""
    form = TransferImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        if upload.size > TRANSFER_MAX_SIZE:
            form.add_error("file", "Файл завеликий (максимум 50 МБ).")
        else:
            try:
                result = import_data(upload.read())
            except TransferError as exc:
                form.add_error("file", str(exc))
            else:
                # Пароль адміністратора міг змінитися на той, що у файлі, — не розлогінюємо його посеред роботи.
                request.user.refresh_from_db()
                update_session_auth_hash(request, request.user)
                messages.success(request, result.summary() + " Паролі користувачів тепер такі самі, як у CRM, з якої вивантажено файл.")
                if result.weak_password_users:
                    messages.warning(
                        request,
                        "У цих користувачів пароль збігається з логіном: " + ", ".join(result.weak_password_users)
                        + ". Задайте їм надійні паролі в «Команді» або вимкніть доступ.",
                    )
                return redirect("recruiting:data_transfer")
    return render(request, "recruiting/data_transfer.html", {"form": form, "counts": current_counts()})


@finance_required
def data_transfer_export(request):
    response = HttpResponse(export_data(), content_type="application/json; charset=utf-8")
    filename = f"crm-data-{timezone.localdate():%Y-%m-%d}.json"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "no-store"
    return response


# --------------------------------------------------------------------------- колонки дошки


def _back(request, fallback: str) -> str:
    return _safe_next(request, fallback)


@login_required
@permission_required("recruiting.change_vacancy", raise_exception=True)
@require_POST
def vacancy_board_template(request, pk):
    """Вибір вигляду дошки (набору колонок) для вакансії."""
    vacancy = get_object_or_404(Vacancy, pk=pk)
    template_id = request.POST.get("template") or ""
    template = get_object_or_404(BoardTemplate, pk=template_id) if template_id.isdigit() else None
    vacancy.board_template = template
    vacancy.save(update_fields=["board_template", "updated_at"])
    messages.success(request, f"Колонки дошки: «{template.name if template else 'усі статуси'}».")
    return redirect(vacancy.get_absolute_url() + "?view=board")


@login_required
@permission_required("recruiting.change_vacancy", raise_exception=True)
def board_settings(request, pk):
    """Налаштування колонок дошки: які статуси показувати, порядок, власні колонки; збереження вигляду."""
    vacancy = get_object_or_404(Vacancy.objects.select_related("board_template"), pk=pk)
    templates = list(BoardTemplate.objects.all())
    editing = vacancy.board_template
    start_from = request.GET.get("template", "")
    if start_from == "all":
        editing = None  # почати з усіх статусів
    elif start_from.isdigit():
        editing = next((t for t in templates if t.pk == int(start_from)), editing)
    by_key = stage_map()

    if request.method == "POST":
        keys = [k for k in dict.fromkeys(request.POST.getlist("columns")) if k in by_key]
        mode = request.POST.get("save_as", "new")
        name = " ".join(request.POST.get("name", "").split())[:80]
        errors = []
        if not keys:
            errors.append("Залиште на дошці хоча б одну колонку.")
        target = None
        if mode == "update":
            target = next((t for t in templates if str(t.pk) == request.POST.get("template_id")), None)
            if target is None:
                errors.append("Вигляд, який ви змінювали, не знайдено — збережіть як новий.")
        else:
            if not name:
                errors.append("Вкажіть назву нового вигляду.")
            elif BoardTemplate.objects.filter(name__iexact=name).exists():
                errors.append(f"Вигляд «{name}» уже є — виберіть іншу назву або оновіть наявний.")
        if errors:
            for error in errors:
                messages.error(request, error)
        else:
            if target is None:
                target = BoardTemplate.objects.create(name=name, columns=keys, created_by=request.user)
            else:
                target.columns = keys
                target.save(update_fields=["columns", "updated_at"])
            ids = {vacancy.pk} | {int(v) for v in request.POST.getlist("apply_to") if v.isdigit()}
            applied = Vacancy.objects.filter(pk__in=ids).update(board_template=target, updated_at=timezone.now())
            others = applied - 1
            messages.success(
                request,
                f"Вигляд «{target.name}» збережено"
                + (f" і застосовано ще до {others} " + ("вакансії" if others == 1 else "вакансій") if others > 0 else "")
                + ".",
            )
            return redirect(vacancy.get_absolute_url() + "?view=board")
        # при помилці показуємо форму з тим порядком, який надіслали
        order = keys or (editing.columns if editing else [s.key for s in all_stages()])
    else:
        order = editing.columns if editing else [s.key for s in all_stages()]

    shown = [by_key[k] for k in dict.fromkeys(order) if k in by_key]
    hidden = [s for s in all_stages() if s.key not in {x.key for x in shown}]
    used = dict(
        Application.objects.filter(stage__in=[s.key for s in all_stages() if s.custom])
        .values_list("stage").annotate(n=Count("id")).values_list("stage", "n")
    )
    rows = [{"stage": s, "shown": True, "used": used.get(s.key, 0)} for s in shown]
    rows += [{"stage": s, "shown": False, "used": used.get(s.key, 0)} for s in hidden]
    other_vacancies = (
        Vacancy.objects.exclude(pk=vacancy.pk)
        .exclude(status=Vacancy.Status.CLOSED)
        .select_related("company", "board_template")
        .order_by("title")
    )
    return render(
        request,
        "recruiting/board_settings.html",
        {
            "vacancy": vacancy,
            "rows": rows,
            "templates": templates,
            "editing": editing,
            "stage_form": CustomStageForm(),
            "other_vacancies": other_vacancies,
            "kind_choices": CustomStage.Kind.choices,
            "color_choices": CustomStage.Color.choices,
        },
    )


@login_required
@permission_required("recruiting.change_vacancy", raise_exception=True)
@require_POST
def stage_create(request):
    """Нова колонка дошки (власний статус). З дошки — через fetch (JSON), без JS — звичайна форма."""
    form = CustomStageForm(request.POST)
    wants_json = request.headers.get("X-Requested-With") == "fetch"
    if form.is_valid():
        stage = form.save(commit=False)
        stage.created_by = request.user
        stage.save()
        info = get_stage(stage.key)
        if wants_json:
            return JsonResponse({"ok": True, "key": info.key, "label": info.label, "css": info.css,
                                 "kind": info.kind, "kind_label": info.kind_label})
        messages.success(request, f"Колонку «{stage.name}» додано. Не забудьте зберегти вигляд дошки.")
    else:
        error = "; ".join(e for errors in form.errors.values() for e in errors)
        if wants_json:
            return JsonResponse({"ok": False, "error": error}, status=400)
        messages.error(request, error)
    return redirect(_back(request, reverse("recruiting:vacancy_list")))


@login_required
@permission_required("recruiting.change_vacancy", raise_exception=True)
@require_POST
def stage_update(request, pk):
    stage = get_object_or_404(CustomStage, pk=pk)
    form = CustomStageForm(request.POST, instance=stage)
    if form.is_valid():
        form.save()
        messages.success(request, f"Колонку «{stage.name}» змінено.")
    else:
        messages.error(request, "; ".join(e for errors in form.errors.values() for e in errors))
    return redirect(_back(request, reverse("recruiting:vacancy_list")))


@login_required
@permission_required("recruiting.change_vacancy", raise_exception=True)
@require_POST
def stage_delete(request, pk):
    """Видалити власну колонку можна, лише якщо в ній немає жодного кандидата (на будь-якій вакансії)."""
    stage = get_object_or_404(CustomStage, pk=pk)
    in_use = Application.objects.filter(stage=stage.key).count()
    if in_use:
        messages.error(
            request,
            f"У колонці «{stage.name}» є кандидати ({in_use}). Спершу перенесіть їх в інші статуси, "
            "або просто приберіть колонку з вигляду дошки.",
        )
    else:
        key = stage.key
        for template in BoardTemplate.objects.all():
            if key in template.columns:
                template.columns = [k for k in template.columns if k != key]
                template.save(update_fields=["columns", "updated_at"])
        stage.delete()
        messages.success(request, f"Колонку «{stage.name}» видалено.")
    return redirect(_back(request, reverse("recruiting:vacancy_list")))


@login_required
@permission_required("recruiting.change_vacancy", raise_exception=True)
@require_POST
def board_template_delete(request, pk):
    template = get_object_or_404(BoardTemplate, pk=pk)
    count = template.vacancies.count()
    template.delete()  # вакансії з цим виглядом повертаються до стандартного (усі статуси)
    messages.success(
        request,
        f"Вигляд «{template.name}» видалено" + (f"; {count} вакансій тепер показують усі статуси." if count else "."),
    )
    return redirect(_back(request, reverse("recruiting:vacancy_list")))


# --------------------------------------------------------------------------- замовлення (етап після пошуку)


@finance_required
@require_POST
def vacancy_receipt_upload(request, pk):
    """Квитанція про оплату за конкретного кандидата. Оплачено і відпрацював термін — по ньому виконано."""
    vacancy = get_object_or_404(Vacancy, pk=pk)
    application = get_object_or_404(
        Application, pk=request.POST.get("application") or 0, vacancy=vacancy, started_on__isnull=False
    )
    form = ReceiptForm(request.POST, request.FILES)
    if form.is_valid():
        import os

        upload = form.cleaned_data["file"]
        ext = os.path.splitext(upload.name)[1].lower()
        PaymentReceipt.objects.create(
            vacancy=vacancy,
            application=application,
            file_name=os.path.basename(upload.name)[:255],
            content_type=PaymentReceipt.ALLOWED_TYPES[ext],
            size=upload.size,
            data=upload.read(),
            paid_on=form.cleaned_data["paid_on"],
            amount=form.cleaned_data["amount"],
            note=form.cleaned_data["note"],
            uploaded_by=request.user,
        )
        messages.success(request, f"Квитанцію за «{application.candidate}» додано.")
        if complete_if_done(vacancy):
            messages.success(request, f"Замовлення «{vacancy.title}» виконано: оплачено і гарантійний термін відпрацьовано.")
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
    return redirect(_safe_next(request, vacancy.get_absolute_url() + "#order"))


@finance_required
def vacancy_receipt_file(request, pk, receipt_pk):
    receipt = get_object_or_404(PaymentReceipt, pk=receipt_pk, vacancy_id=pk)
    response = HttpResponse(bytes(receipt.data), content_type=receipt.content_type)
    # PDF і фото відкриваються в браузері; інші дозволені типи (HEIC) — завантажуються.
    inline = receipt.content_type in {"application/pdf", "image/jpeg", "image/png", "image/webp"}
    from urllib.parse import quote

    response["Content-Disposition"] = (
        f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(receipt.file_name)}"
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@finance_required
@require_POST
def vacancy_receipt_delete(request, pk, receipt_pk):
    receipt = get_object_or_404(PaymentReceipt.objects.defer("data"), pk=receipt_pk, vacancy_id=pk)
    receipt.delete()
    messages.success(request, f"Квитанцію «{receipt.file_name}» видалено.")
    return redirect(_safe_next(request, reverse("recruiting:vacancy_detail", args=[pk]) + "#order"))


@admin_required
@require_POST
def vacancy_guarantee(request, pk):
    """Гарантійний термін і дати по кожному кандидату: перший день (стажування) і, якщо пішов, дата звільнення."""
    vacancy = get_object_or_404(Vacancy, pk=pk)
    form = GuaranteeForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Гарантійний термін — від 1 до 365 днів.")
        return redirect(vacancy.get_absolute_url() + "#order")
    vacancy.guarantee_days = form.cleaned_data["guarantee_days"]
    vacancy.save(update_fields=["guarantee_days", "updated_at"])
    from datetime import date, datetime

    def parse(name):
        try:
            return date.fromisoformat(request.POST.get(name, ""))
        except ValueError:
            return None

    for application in vacancy.applications.filter(started_on__isnull=False):
        fields = []
        started, left = parse(f"started_{application.pk}"), parse(f"left_{application.pk}")
        if started and started != application.started_on:
            application.started_on = started
            fields.append("started_on")
        if f"start_time_{application.pk}" in request.POST:
            raw_time = request.POST.get(f"start_time_{application.pk}", "")
            try:
                start_time = datetime.strptime(raw_time, "%H:%M").time() if raw_time else None
            except ValueError:
                start_time = application.start_time
            if start_time != application.start_time:
                application.start_time = start_time
                fields.append("start_time")
        if left and application.left_on and left != application.left_on:
            application.left_on = left
            fields.append("left_on")
        if fields:
            application.save(update_fields=[*fields, "updated_at"])
    messages.success(request, "Гарантійний термін збережено.")
    if complete_if_done(vacancy):
        messages.success(request, f"Замовлення «{vacancy.title}» виконано: оплачено і гарантійний термін відпрацьовано.")
    return redirect(vacancy.get_absolute_url() + "#order")


@admin_required
@require_POST
def vacancy_reopen(request, pk):
    """Працівник пішов під час гарантійного терміну — повертаємо вакансію в пошук (заміна)."""
    vacancy = get_object_or_404(Vacancy, pk=pk)
    vacancy.status = Vacancy.Status.OPEN
    vacancy.save()
    messages.success(request, f"Вакансію «{vacancy.title}» повернуто в пошук (статус «Відкрита»).")
    return redirect(vacancy.get_absolute_url())


# --------------------------------------------------------------------------- стажування (усі вакансії)

INTERNSHIP_FILTERS = [
    ("all", "Усі на стажуванні"),
    ("today", "Сьогодні"),
    ("upcoming", "Заплановані"),
    ("ongoing", "Тривають"),
]


def _internship_when(started_on, today) -> dict:
    """«сьогодні», «завтра», «через 3 дні» або «4-й день» — для колонки «Перший день»."""
    from .templatetags.crm import uk_plural

    if not started_on:
        return {"when_kind": "", "when_label": "дата не вказана"}
    delta = (started_on - today).days
    if delta == 0:
        return {"when_kind": "today", "when_label": "сьогодні, 1-й день"}
    if delta == 1:
        return {"when_kind": "upcoming", "when_label": "завтра"}
    if delta > 1:
        return {"when_kind": "upcoming", "when_label": f"через {delta} {uk_plural(delta, 'день', 'дні', 'днів')}"}
    return {"when_kind": "ongoing", "when_label": f"{1 - delta}-й день стажування"}


@login_required
@permission_required("recruiting.view_application", raise_exception=True)
def internship_list(request):
    """Усі кандидати зі статусом «Стажування» з усіх вакансій: хто, куди, коли перший день, котрий день триває."""
    today = timezone.localdate()
    when = request.GET.get("when", "all")
    if when not in dict(INTERNSHIP_FILTERS):
        when = "all"
    query = request.GET.get("q", "").strip()
    base = Application.objects.filter(stage=Application.Stage.INTERNSHIP).select_related(
        "candidate", "vacancy__company", "vacancy__recruiter"
    )
    if request.GET.get("mine"):
        base = base.filter(vacancy__recruiter=request.user)
    if query:
        base = base.filter(
            Q(candidate__full_name__icontains=query) | Q(candidate__phone__icontains=query)
            | Q(vacancy__title__icontains=query) | Q(vacancy__company__name__icontains=query)
        )
    filters = {
        "all": Q(),
        "today": Q(started_on=today),
        "upcoming": Q(started_on__gt=today),
        "ongoing": Q(started_on__lt=today),
    }
    counts = {key: base.filter(condition).count() for key, condition in filters.items()}
    applications = base.filter(filters[when]).order_by("started_on", "start_time", "candidate__full_name")
    rows = []
    for application in applications:
        rows.append({"application": application, **_internship_when(application.started_on, today)})
    known_stages = all_stages()
    return render(
        request,
        "recruiting/internship_list.html",
        {
            "rows": rows,
            "when": when,
            "filters": [(key, label, counts[key]) for key, label in INTERNSHIP_FILTERS],
            "query": query,
            "today": today,
            "stage_choices": [(s.key, s.label) for s in known_stages],
        },
    )



@finance_required
@require_POST
def application_invoice(request, pk):
    """Рахунок за працевлаштованого кандидата виставлено → чекаємо оплату (або прибрати цю позначку)."""
    from datetime import date
    from decimal import Decimal, InvalidOperation

    application = get_object_or_404(Application.objects.select_related("candidate", "vacancy"), pk=pk, started_on__isnull=False)
    back = _safe_next(request, application.get_absolute_url() + "#payment")
    if request.POST.get("clear"):
        application.invoice_sent_on, application.invoice_amount, application.invoice_note = None, None, ""
        application.save(update_fields=["invoice_sent_on", "invoice_amount", "invoice_note", "updated_at"])
        messages.success(request, f"{application.candidate}: позначку «рахунок виставлено» прибрано.")
        return redirect(back)
    try:
        sent_on = date.fromisoformat(request.POST.get("invoice_sent_on", ""))
    except ValueError:
        messages.error(request, "Вкажіть дату рахунку.")
        return redirect(back)
    raw_amount = (request.POST.get("invoice_amount") or "").replace(" ", "").replace(",", ".")
    try:
        amount = Decimal(raw_amount) if raw_amount else None
    except InvalidOperation:
        messages.error(request, "Сума — число, напр. 12000.")
        return redirect(back)
    if amount is not None and (amount < 0 or amount >= Decimal("100000000")):
        messages.error(request, "Сума — число, напр. 12000.")
        return redirect(back)
    note = (request.POST.get("invoice_note") or "").strip()[:255]
    application.invoice_sent_on, application.invoice_amount, application.invoice_note = sent_on, amount, note
    application.save(update_fields=["invoice_sent_on", "invoice_amount", "invoice_note", "updated_at"])
    from .orders import format_uah

    details = f"{sent_on:%d.%m.%Y}" + (f" на {format_uah(amount)} грн" if amount is not None else "") + (f" ({note})" if note else "")
    add_note(application, f"Рахунок виставлено {sent_on:%d.%m.%Y} — чекаємо оплату.", request.user)  # без суми: історію бачать усі
    messages.success(request, f"{application.candidate}: рахунок виставлено {details} — чекаємо оплату.")
    return redirect(back)
