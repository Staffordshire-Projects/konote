from django.urls import path

from . import views

app_name = "notes"
urlpatterns = [
    path("alliance-repair-guide/", views.alliance_repair_guide, name="alliance_repair_guide"),
    path("participant/<int:client_id>/", views.note_list, name="note_list"),
    path("participant/<int:client_id>/quick/", views.quick_note_create, name="quick_note_create"),
    path("participant/<int:client_id>/inline/", views.quick_note_inline, name="quick_note_inline"),
    path("participant/<int:client_id>/new/", views.note_create, name="note_create"),
    path("participant/<int:client_id>/draft/full/", views.note_draft, {"kind": "full"}, name="draft_full"),
    path("participant/<int:client_id>/draft/quick/", views.note_draft, {"kind": "quick"}, name="draft_quick"),
    path("participant/<int:client_id>/check-date/", views.check_note_date, name="check_note_date"),
    path("template/<int:template_id>/preview/", views.template_preview, name="template_preview"),
    path("<int:note_id>/", views.note_detail, name="note_detail"),
    path("<int:note_id>/summary/", views.note_summary, name="note_summary"),
    path("<int:note_id>/follow-up-done/", views.follow_up_done, name="follow_up_done"),
    path("<int:note_id>/cancel/", views.note_cancel, name="note_cancel"),
    path("participant/<int:client_id>/qualitative/", views.qualitative_summary, name="qualitative_summary"),
    path("participant/<int:client_id>/assessment/<int:metric_id>/", views.assessment_create, name="assessment_create"),
]
