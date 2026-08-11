import json

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone

from .models import (
    Theme,
    ThemeAssignment,
    ThemePreviewSession,
    ThemePublication,
    ThemeTokenOverride,
    ThemeVersion,
)
from .services import (
    create_preview,
    duplicate_theme,
    export_theme,
    import_theme,
    publish_theme,
    reset_version,
    resolve_preview,
    rollback_theme,
)


class ThemePublicationAdminForm(forms.Form):
    version = forms.ModelChoiceField(queryset=ThemeVersion.objects.all())
    scope = forms.ChoiceField(choices=ThemeAssignment.Scope.choices)
    target_id = forms.CharField(max_length=120, required=False)
    effective_at = forms.DateTimeField(required=False)
    timing = forms.ChoiceField(choices=(("now", "Now"), ("schedule", "Schedule")))

    def clean(self):
        cleaned = super().clean()
        targeted = {
            ThemeAssignment.Scope.SELLER_STOREFRONT,
            ThemeAssignment.Scope.CAMPAIGN,
            ThemeAssignment.Scope.LANDING_PAGE,
        }
        scope = cleaned.get("scope")
        target_id = (cleaned.get("target_id") or "").strip()
        effective_at = cleaned.get("effective_at")
        if scope in targeted and not target_id:
            self.add_error("target_id", "The selected scope requires a target.")
        if scope and scope not in targeted and target_id:
            self.add_error("target_id", "Application/global scopes have no target.")
        if cleaned.get("timing") == "schedule":
            if not effective_at or effective_at <= timezone.now():
                self.add_error(
                    "effective_at", "Scheduled publication requires a future time."
                )
        else:
            cleaned["effective_at"] = None
        cleaned["target_id"] = target_id
        return cleaned


def _validation_text(error):
    if hasattr(error, "message_dict"):
        return "; ".join(
            f"{field}: {', '.join(values)}"
            for field, values in error.message_dict.items()
        )
    return "; ".join(error.messages)


@admin.register(Theme)
class ThemeAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "slug",
        "is_builtin",
        "is_enabled",
        "accessibility_status",
        "performance_level",
    )
    change_list_template = "admin/themes/theme/change_list.html"

    def get_urls(self):
        return [
            path(
                "control/",
                self.admin_site.admin_view(self.control_view),
                name="themes_theme_control",
            ),
            *super().get_urls(),
        ]

    def _handle_control_action(self, request):
        action = request.POST.get("action")
        if action == "publish":
            form = ThemePublicationAdminForm(request.POST)
            if not form.is_valid():
                raise ValidationError(
                    {
                        field: [item["message"] for item in errors]
                        for field, errors in form.errors.get_json_data().items()
                    }
                )
            assignment, _ = publish_theme(
                version=form.cleaned_data["version"],
                scope=form.cleaned_data["scope"],
                target_id=form.cleaned_data["target_id"],
                effective_at=form.cleaned_data["effective_at"],
                actor=request.user,
            )
            messages.success(
                request,
                (
                    f"{assignment.version.theme.name} is "
                    f"{assignment.get_state_display().lower()} for "
                    f"{assignment.get_scope_display()}."
                ),
            )
        elif action == "preview":
            version = ThemeVersion.objects.get(pk=request.POST.get("version"))
            preview = create_preview(
                version=version,
                actor=request.user,
                mode=request.POST.get("mode", "light"),
            )
            return f"{reverse('admin:themes_theme_control')}?preview={preview.pk}"
        elif action == "rollback":
            assignment = ThemeAssignment.objects.get(pk=request.POST.get("assignment"))
            restored, _ = rollback_theme(assignment=assignment, actor=request.user)
            messages.success(
                request,
                f"Restored {restored.version.theme.name} for {restored.scope}.",
            )
        elif action == "duplicate":
            source = Theme.objects.get(pk=request.POST.get("theme"))
            duplicate, _ = duplicate_theme(
                source=source,
                slug=request.POST.get("slug", "").strip(),
                name=request.POST.get("name", "").strip(),
                actor=request.user,
            )
            messages.success(
                request,
                f"Created {duplicate.name} as an accessibility-review draft.",
            )
        elif action == "reset":
            version = ThemeVersion.objects.get(pk=request.POST.get("version"))
            reset_version(version)
            messages.success(request, f"Reset draft {version} to its source defaults.")
        elif action == "toggle":
            theme = Theme.objects.get(pk=request.POST.get("theme"))
            theme.is_enabled = request.POST.get("enabled") == "true"
            theme.save(update_fields=("is_enabled", "updated_at"))
            messages.success(
                request,
                f"{theme.name} is now {'enabled' if theme.is_enabled else 'disabled'}.",
            )
        elif action == "export":
            theme = Theme.objects.get(pk=request.POST.get("theme"))
            response = JsonResponse(
                export_theme(theme), json_dumps_params={"indent": 2}
            )
            response["Content-Disposition"] = (
                f'attachment; filename="{theme.slug}-theme.json"'
            )
            return response
        elif action == "import":
            try:
                payload = json.loads(request.POST.get("configuration", ""))
            except json.JSONDecodeError as error:
                raise ValidationError({"configuration": "Enter valid JSON."}) from error
            theme, _ = import_theme(data=payload, actor=request.user)
            messages.success(
                request,
                f"Imported {theme.name} as an accessibility-review draft.",
            )
        else:
            raise ValidationError({"action": "Choose a supported theme action."})
        return None

    def control_view(self, request):
        if not request.user.is_superuser:
            raise PermissionDenied
        if request.method == "POST":
            try:
                result = self._handle_control_action(request)
                if isinstance(result, JsonResponse):
                    return result
                return redirect(result or reverse("admin:themes_theme_control"))
            except (
                Theme.DoesNotExist,
                ThemeVersion.DoesNotExist,
                ThemeAssignment.DoesNotExist,
                ValidationError,
                TypeError,
            ) as error:
                text = (
                    _validation_text(error)
                    if isinstance(error, ValidationError)
                    else str(error)
                )
                messages.error(request, text)
                return redirect(reverse("admin:themes_theme_control"))

        assignments = list(
            ThemeAssignment.objects.select_related("version__theme")
            .filter(
                state__in=(
                    ThemeAssignment.State.ACTIVE,
                    ThemeAssignment.State.SCHEDULED,
                )
            )
            .order_by("scope", "target_id", "-starts_at")
        )
        assignments_by_theme = {}
        for assignment in assignments:
            assignments_by_theme.setdefault(assignment.version.theme_id, []).append(
                assignment
            )
        cards = []
        for theme in Theme.objects.prefetch_related("versions").all():
            version = theme.versions.order_by("-number").first()
            if not version:
                continue
            colors = version.tokens.get("colors", {})
            cards.append(
                {
                    "theme": theme,
                    "version": version,
                    "light": colors.get("light", {}),
                    "dark": colors.get("dark", {}),
                    "assignments": assignments_by_theme.get(theme.pk, []),
                }
            )
        preview_payload = None
        preview_id = request.GET.get("preview")
        if preview_id:
            try:
                preview_payload = resolve_preview(preview_id, actor=request.user)
            except ValidationError as error:
                messages.error(request, _validation_text(error))
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Theme control",
            "cards": cards,
            "assignments": assignments,
            "versions": ThemeVersion.objects.select_related("theme").order_by(
                "theme__name", "-number"
            ),
            "scopes": ThemeAssignment.Scope.choices,
            "preview_payload": preview_payload,
        }
        return TemplateResponse(
            request,
            "admin/themes/theme/control.html",
            context,
        )


@admin.register(ThemeVersion)
class ThemeVersionAdmin(admin.ModelAdmin):
    list_display = ("theme", "number", "state", "created_at")


@admin.register(ThemeTokenOverride)
class ThemeTokenOverrideAdmin(admin.ModelAdmin):
    list_display = ("version", "category", "token")


@admin.register(ThemeAssignment)
class ThemeAssignmentAdmin(admin.ModelAdmin):
    list_display = (
        "scope",
        "target_id",
        "version",
        "state",
        "starts_at",
    )


@admin.register(ThemePreviewSession)
class ThemePreviewSessionAdmin(admin.ModelAdmin):
    list_display = ("version", "created_by", "mode", "expires_at")


@admin.register(ThemePublication)
class ThemePublicationAdmin(admin.ModelAdmin):
    list_display = ("action", "assignment", "version", "effective_at")
    readonly_fields = tuple(field.name for field in ThemePublication._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
