"""URL patterns for AI-powered HTMX endpoints."""
from django.urls import path

from konote import ai_views

app_name = "ai"
urlpatterns = [
    path("suggest-target/", ai_views.suggest_target_view, name="suggest_target"),
    path("outcome-insights/", ai_views.outcome_insights_view, name="outcome_insights"),
]
