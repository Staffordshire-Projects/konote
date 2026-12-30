"""Tests for konote.ai module — prompt content and validation."""
import json
from unittest.mock import Mock, patch

import pytest

from konote.ai import _call_openrouter, _call_participant_ai, _validate_suggest_target_response


@pytest.mark.django_db
def test_suggest_target_prompt_includes_validation_criteria():
    """The suggest_target prompt should include all 8 validation criteria."""
    with patch("konote.ai._call_participant_ai") as mock_call:
        mock_call.return_value = json.dumps({
            "name": "Test",
            "description": "Test description",
            "client_goal": "Test goal",
            "suggested_section": "Test",
            "metrics": [],
            "custom_metric": None,
        })
        from konote.ai import suggest_target
        suggest_target("test words", "Test Program", [], [])

        # Check the system prompt (first arg to _call_participant_ai)
        system_prompt = mock_call.call_args[0][0]
        assert "Observable behaviour" in system_prompt
        assert "Time-bound" in system_prompt
        assert "Causally linked" in system_prompt
        assert "Participant-meaningful" in system_prompt
        assert "custom_metric" in system_prompt.lower() or "target-specific metric" in system_prompt.lower()


def test_suggest_target_parses_reasoning_wrapped_json():
    """suggest_target should tolerate reasoning text around the JSON payload."""
    from konote.ai import suggest_target

    wrapped_response = """
<think>I should draft a SMART target.</think>
Here is the JSON:
```json
{
  "name": "Build friendships",
  "description": "Participant will attend one community activity each week for the next 8 weeks to build a new friendship.",
  "client_goal": "I want to make a friend",
  "suggested_section": "Social",
  "metrics": [],
  "custom_metric": null
}
```
"""

    with patch("konote.ai._call_participant_ai", return_value=wrapped_response):
        result = suggest_target("I want to make a friend", "Test Program", [], [])

    assert result is not None
    assert result["name"] == "Build friendships"
    assert result["suggested_section"] == "Social"


@pytest.mark.django_db
def test_call_openrouter_disables_reasoning_output(settings):
    """OpenRouter requests should opt out of reasoning-heavy output."""
    settings.OPENROUTER_API_KEY = "test-key"

    mock_response = Mock(is_redirect=False)
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {
        "choices": [{"message": {"content": "{\"ok\": true}"}}],
    }

    with patch("konote.ai.requests.post", return_value=mock_response) as mock_post:
        result = _call_openrouter("Return JSON", "Return JSON", max_tokens=128)

    assert result == '{"ok": true}'
    payload = mock_post.call_args.kwargs["json"]
    assert payload["reasoning"] == {"enabled": False}
    assert payload["include_reasoning"] is False


def _make_valid_response(**overrides):
    """Build a minimal valid suggest_target response dict."""
    base = {
        "name": "Test target",
        "description": "Test description",
        "client_goal": "Test goal",
        "suggested_section": "Housing",
        "metrics": [],
        "custom_metric": None,
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize("bad_section", [
    None,
    "",
    "   ",
    123,
], ids=["none", "empty", "whitespace", "non-string"])
def test_validate_suggest_target_defaults_missing_section_to_general(bad_section):
    """Missing/empty/non-string suggested_section should default to 'General'."""
    response = _make_valid_response(suggested_section=bad_section)
    result = _validate_suggest_target_response(response, [])
    assert result is not None
    assert result["suggested_section"] == "General"


def test_validate_suggest_target_preserves_valid_section():
    """A valid suggested_section string should pass through unchanged."""
    response = _make_valid_response(suggested_section="Employment")
    result = _validate_suggest_target_response(response, [])
    assert result["suggested_section"] == "Employment"


@pytest.mark.django_db
def test_participant_ai_rejects_remote_http_provider(settings):
    settings.OPENROUTER_API_KEY = "test-key"
    settings.INSIGHTS_API_BASE = "http://example.com/v1"

    with patch("konote.ai.requests.post") as mock_post:
        with patch("konote.ai.logger.error") as mock_error:
            result = _call_participant_ai("system", "user")

    assert result is None
    mock_post.assert_not_called()
    mock_error.assert_called_once()
    assert mock_error.call_args[0][1] == "https"


@pytest.mark.django_db
def test_participant_ai_allows_local_http_provider(settings):
    settings.OPENROUTER_API_KEY = "test-key"
    settings.INSIGHTS_API_BASE = "http://localhost:11434/v1"

    mock_response = Mock(is_redirect=False)
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {
        "choices": [{"message": {"content": "ok"}}],
    }

    with patch("konote.ai.requests.post", return_value=mock_response) as mock_post:
        result = _call_participant_ai("system", "user")

    assert result == "ok"
    mock_post.assert_called_once()


@pytest.mark.django_db
def test_participant_ai_rejects_unapproved_remote_host(settings):
    settings.OPENROUTER_API_KEY = "test-key"
    settings.INSIGHTS_API_BASE = "https://example.com/v1"
    settings.INSIGHTS_ALLOWED_HOSTS = ["approved.example.com"]

    with patch("konote.ai.requests.post") as mock_post:
        with patch("konote.ai.logger.error") as mock_error:
            result = _call_participant_ai("system", "user")

    assert result is None
    mock_post.assert_not_called()
    mock_error.assert_called_once()
    assert mock_error.call_args[0][1] == "host"


@pytest.mark.django_db
def test_participant_ai_allows_approved_remote_host(settings):
    settings.OPENROUTER_API_KEY = "test-key"
    settings.INSIGHTS_API_BASE = "https://sub.ai.agency.ca/v1"
    settings.INSIGHTS_ALLOWED_HOSTS = ["*.agency.ca"]

    mock_response = Mock(is_redirect=False)
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {
        "choices": [{"message": {"content": "ok"}}],
    }

    with patch("konote.ai.requests.post", return_value=mock_response) as mock_post:
        result = _call_participant_ai("system", "user")

    assert result == "ok"
    mock_post.assert_called_once()


@pytest.mark.parametrize("base", ["", "ftp://ai.example.org/v1", "not a url"])
def test_participant_text_never_falls_back_to_openrouter(settings, base):
    """With no usable service set, participant text goes nowhere."""
    settings.OPENROUTER_API_KEY = "test-key"
    settings.INSIGHTS_API_BASE = base

    with patch("konote.ai.requests.post") as mock_post:
        assert _call_participant_ai("system", "user") is None

    mock_post.assert_not_called()


def test_participant_text_goes_only_to_the_chosen_service(settings):
    settings.OPENROUTER_API_KEY = "openrouter-key"
    settings.INSIGHTS_API_BASE = "https://ai.example.org/v1"
    settings.INSIGHTS_API_KEY = "own-key"
    settings.INSIGHTS_ALLOWED_HOSTS = []

    with patch("konote.ai.requests.post", side_effect=OSError("down")) as mock_post:
        assert _call_participant_ai("system", "user") is None

    mock_post.assert_called_once()
    assert mock_post.call_args.args[0] == "https://ai.example.org/v1/chat/completions"
    assert mock_post.call_args.kwargs["headers"]["Authorization"] == "Bearer own-key"


def test_participant_text_does_not_follow_a_redirect(settings):
    settings.INSIGHTS_API_BASE = "https://ai.example.org/v1"
    settings.INSIGHTS_ALLOWED_HOSTS = []
    redirect = Mock(is_redirect=True)
    redirect.raise_for_status.return_value = None

    with patch("konote.ai.requests.post", return_value=redirect) as mock_post:
        assert _call_participant_ai("system", "user") is None

    assert mock_post.call_args.kwargs["allow_redirects"] is False


def test_unreadable_reply_is_not_written_to_the_log(settings, caplog):
    from konote.ai import _parse_ai_json

    assert _parse_ai_json("Jane said she is afraid", "goal draft") is None
    assert _parse_ai_json('{"text": Jane}', "goal draft") is None
    assert "Jane" not in caplog.text


def test_recommendations_returned_as_a_list_become_text():
    from konote.ai import validate_insights_response

    result = validate_insights_response(
        {
            "summary": "Participants asked for evening sessions.", "themes": [],
            "cited_quotes": [], "recommendations": ["Offer evenings.", "Ask again."],
        },
        [],
    )
    assert result["recommendations"] == "Offer evenings. Ask again."
