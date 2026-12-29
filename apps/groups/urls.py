from django.urls import path

from . import views

app_name = "groups"
urlpatterns = [
    path("", views.group_list, name="group_list"),
    path("attendance/", views.attendance_hub, name="attendance_hub"),
    path("<int:group_id>/", views.group_detail, name="group_detail"),
    path("create/", views.group_create, name="group_create"),
    path("<int:group_id>/edit/", views.group_edit, name="group_edit"),
    path("<int:group_id>/session/", views.session_log, name="session_log"),
    path("session/<int:session_id>/edit/", views.session_edit, name="session_edit"),
    path("session/<int:session_id>/delete/", views.session_delete, name="session_delete"),
    path("<int:group_id>/member/add/", views.membership_add, name="membership_add"),
    path("<int:group_id>/member/paste/", views.membership_paste, name="membership_paste"),
    path("member/<int:membership_id>/remove/", views.membership_remove, name="membership_remove"),
    path("<int:group_id>/attendance/", views.attendance_report, name="attendance_report"),
]
