"""Feature switch for surveys."""


def is_surveys_enabled():
    """Check if the surveys feature toggle is enabled."""
    from django.core.cache import cache

    flags = cache.get("feature_toggles")
    if flags is not None:
        return flags.get("surveys", False)

    from apps.admin_settings.models import FeatureToggle

    try:
        toggle = FeatureToggle.objects.filter(feature_key="surveys").first()
        return toggle.is_enabled if toggle else False
    except Exception:
        return False
