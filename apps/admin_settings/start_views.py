"""The start page: five questions that set up a new agency, once.

A starter kit (seeds/starter_kits/*.json) supplies the words, features,
fields and measures. After that, Settings is the only place to change things,
so nothing here can undo a choice an agency has already made.
"""
import json
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import get_language, gettext as _

from apps.audit.models import AuditLog
from apps.auth_app.decorators import admin_required, demo_read_only
from konote.utils import get_client_ip

from .management.commands.apply_setup import apply_setup_config
from .models import InstanceSetting

KIT_DIR = Path(__file__).resolve().parent.parent.parent / "seeds" / "starter_kits"
KIT_ORDER = ("youth-recreation", "counselling", "family-services")
STARTED_KEY = "starter_kit"


def load_kit(key):
    if key not in KIT_ORDER:
        raise ValueError(f"Unknown starter kit: {key}")
    return json.loads((KIT_DIR / f"{key}.json").read_text(encoding="utf-8"))


def kit_choices():
    """The kits in the reader's language, for the first question."""
    lang = "fr" if (get_language() or "en").startswith("fr") else "en"
    choices = []
    for key in KIT_ORDER:
        kit = load_kit(key)
        choices.append((key, kit["name"][lang], kit["description"][lang]))
    return choices


def start_available():
    """Only a new agency can use the start page: no programs, no participants."""
    from apps.clients.models import ClientFile
    from apps.programs.models import Program

    return not (
        Program.objects.exists()
        or ClientFile.objects.exists()
        or InstanceSetting.objects.filter(setting_key=STARTED_KEY).exists()
    )


def set_up_agency(user, *, kit, organization_name, programs, sensitive, role):
    """Apply a kit and the answers to the five questions."""
    from apps.plans.models import MetricDefinition
    from apps.programs.models import Program, UserProgramRole

    config = load_kit(kit)
    config["instance_settings"].update({
        "organization_name": organization_name,
        STARTED_KEY: kit,
    })
    if sensitive:
        config["instance_settings"]["access_tier"] = "3"
    config["programs"] = [
        {"name": name, "service_model": config["service_model"], "is_confidential": sensitive}
        for name in programs
    ]
    # Start with the kit's few measures instead of the whole library
    config["metrics_disabled"] = list(
        MetricDefinition.objects.filter(is_library=True, is_enabled=True)
        .exclude(name__in=config["metrics_enabled"])
        .values_list("name", flat=True)
    )
    with transaction.atomic():
        apply_setup_config(config)
        if role:
            for program in Program.objects.filter(name__in=programs):
                UserProgramRole.objects.create(user=user, program=program, role=role)


@login_required
@admin_required
@demo_read_only
def start(request):
    from .forms import StartForm

    if not start_available():
        messages.info(request, _("KoNote is already set up. Change anything here in Settings."))
        return redirect("admin_settings:dashboard")

    form = StartForm(request.POST or None, kits=kit_choices())
    if request.method == "POST" and form.is_valid():
        answers = form.cleaned_data
        set_up_agency(
            request.user,
            kit=answers["kit"],
            organization_name=answers["organization_name"],
            programs=answers["programs"],
            sensitive=answers["sensitive"] == "yes",
            role=answers["role"],
        )
        AuditLog.objects.using("audit").create(
            event_timestamp=timezone.now(),
            user_id=request.user.pk,
            user_display=request.user.display_name,
            ip_address=get_client_ip(request),
            action="update",
            resource_type="settings",
            metadata={
                "setting": "start_page",
                "kit": answers["kit"],
                "programs": len(answers["programs"]),
                "confidential": answers["sensitive"] == "yes",
                "own_role": answers["role"],
            },
        )
        return redirect("admin_settings:start_done")
    return render(request, "admin_settings/start.html", {"form": form, "nav_active": "admin"})


@login_required
@admin_required
def start_done(request):
    """What to do next. Can be opened again at any time."""
    from apps.programs.models import UserProgramRole

    kit = InstanceSetting.get(STARTED_KEY, "")
    if not kit:
        return redirect("admin_settings:dashboard")
    return render(request, "admin_settings/start_done.html", {
        "uses_groups": load_kit(kit)["features"]["groups"],
        "has_role": UserProgramRole.objects.filter(user=request.user, status="active").exists(),
        "privacy_officer": InstanceSetting.get("privacy_officer_email", ""),
        "nav_active": "admin",
    })
