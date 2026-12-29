"""Views for static pages like help and privacy."""

from django.conf import settings
from django.shortcuts import render


def help_view(request):
    """Render the help page."""
    return render(request, "pages/help.html", {"demo_mode": settings.DEMO_MODE})


def privacy_view(request):
    """Render the privacy policy page."""
    return render(request, "pages/privacy.html")
