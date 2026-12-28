from django.contrib import admin

from .models import (
    Application,
    ApplicationEvent,
    BoardTemplate,
    Candidate,
    Company,
    CustomStage,
    PaymentReceipt,
    Vacancy,
    WorkUaSyncState,
)


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ["name", "contact_person", "phone", "email"]
    search_fields = ["name", "contact_person", "phone"]


@admin.register(Vacancy)
class VacancyAdmin(admin.ModelAdmin):
    list_display = ["title", "company", "city", "status", "recruiter", "workua_job_id", "created_at"]
    list_filter = ["status", "company", "recruiter"]
    search_fields = ["title", "company__name", "workua_job_id"]


@admin.register(Candidate)
class CandidateAdmin(admin.ModelAdmin):
    list_display = ["full_name", "phone", "email", "city", "source", "created_at"]
    list_filter = ["source", "city"]
    search_fields = ["full_name", "phone", "email", "workua_resume_id"]


class ApplicationEventInline(admin.TabularInline):
    model = ApplicationEvent
    extra = 0
    readonly_fields = ["kind", "author", "from_stage", "to_stage", "text", "created_at"]
    can_delete = False


FINANCE_FIELDS = ("invoice_amount", "invoice_note")


@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ["candidate", "vacancy", "stage", "source", "applied_at"]
    list_filter = ["stage", "source", "vacancy__company"]
    search_fields = ["candidate__full_name", "candidate__phone", "vacancy__title"]
    autocomplete_fields = ["candidate", "vacancy"]
    inlines = [ApplicationEventInline]

    def get_exclude(self, request, obj=None):
        # Суми й номери рахунків бачить лише суперкористувач.
        excluded = list(super().get_exclude(request, obj) or [])
        return excluded if request.user.is_superuser else excluded + list(FINANCE_FIELDS)


@admin.register(WorkUaSyncState)
class WorkUaSyncStateAdmin(admin.ModelAdmin):
    list_display = ["__str__", "last_success_at", "last_run_at", "last_summary", "last_error"]
    readonly_fields = ["last_run_at", "last_success_at", "last_summary", "last_error"]
    exclude = ["auth_failed_fingerprint"]

    def has_add_permission(self, request):
        return False


@admin.register(CustomStage)
class CustomStageAdmin(admin.ModelAdmin):
    list_display = ["name", "kind", "color", "created_by", "created_at"]


@admin.register(BoardTemplate)
class BoardTemplateAdmin(admin.ModelAdmin):
    list_display = ["name", "created_by", "updated_at"]


@admin.register(PaymentReceipt)
class PaymentReceiptAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):  # квитанції — лише суперкористувач
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    list_display = ["file_name", "vacancy", "paid_on", "amount", "uploaded_by", "uploaded_at"]
    exclude = ["data"]  # сам файл відкривається з блоку «Замовлення» на сторінці вакансії
    readonly_fields = ["file_name", "content_type", "size", "uploaded_by", "uploaded_at"]
