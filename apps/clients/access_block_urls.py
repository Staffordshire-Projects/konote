"""Administrator pages for blocking workers from files, under /admin/."""
from django.urls import path

from . import access_block_views

urlpatterns = [
    path("", access_block_views.admin_block_list, name="access_block_admin_list"),
    path("<int:block_id>/lift/", access_block_views.admin_block_lift, name="access_block_admin_lift"),
]
