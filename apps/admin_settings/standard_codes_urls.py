"""Standard codes (mounted at /manage/standard-codes/)."""
from django.urls import path

from . import standard_codes_views as views

app_name = "standard_codes"
urlpatterns = [
    path("", views.code_list, name="list"),
    path("load/", views.load_lists, name="load"),
    path("suggest/", views.suggest_codes, name="suggest"),
    path("review/<int:mapping_id>/", views.review_code, name="review"),
    path("pick/<int:item_id>/", views.pick_code, name="pick"),
]
