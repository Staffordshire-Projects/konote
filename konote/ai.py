"""Calls to outside AI services.

Two services, never mixed:

- OpenRouter (``OPENROUTER_API_KEY``) writes metric rationales. It gets the
  definition of a metric and nothing about participants.
- The participant-text service (``INSIGHTS_API_BASE``) gets text about
  participants: goal drafts, feedback summaries and questions about
  suggestions. It has no default and no fallback. If it is missing, wrong or
  down, nothing is sent anywhere.

Callers remove known names and number patterns first (``apps/reports/pii_scrub.py``).
Other identifying details can remain, so treat the text as personal information.
"""
import json
import logging
import re
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.utils.translation import gettext as _

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_OPENROUTER_MODEL = "anthropic/claude-sonnet-5.6"
TIMEOUT_SECONDS = 30
PARTICIPANT_TIMEOUT_SECONDS = 60  # Local models can be slower

# Shared safety instruction appended to all system prompts
_SAFETY_FOOTER = (
    "\n\nIMPORTANT: You are a nonprofit outcome-tracking assistant. "
    "Never ask for, guess, or reference any client identifying information "
    "(names, dates of birth, addresses, or record IDs). "
    "Work only with the program context and metrics provided."
)


def _extract_json_payload(text):
    """Extract the first balanced JSON object or array from model output."""
    if not isinstance(text, str):
        return None

    cleaned = text.strip()
    if not cleaned:
        return None

    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()

    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        lines = [line for line in lines if not line.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()

    start = None
    opener = None
    for index, char in enumerate(cleaned):
        if char in "[{":
            start = index
            opener = char
            break

    if start is None:
        return None

    closer = "}" if opener == "{" else "]"
    depth = 0
    in_string = False
    escape = False

    for index in range(start, len(cleaned)):
        char = cleaned[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
            continue

        if char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return cleaned[start:index + 1]

    return None


def _parse_ai_json(result, log_label):
    """Parse a JSON payload from model output, tolerating wrapper text."""
    text = _extract_json_payload(result)
    if text is None:
        # The reply can repeat a participant's words, so only its length is logged
        logger.warning("Could not find JSON in %s response (%d characters)", log_label, len(str(result)))
        return None

    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        logger.warning("Could not parse %s response (%d characters)", log_label, len(text))
        return None


def is_ai_available():
    """Return True if the OpenRouter API key is configured."""
    return bool(getattr(settings, "OPENROUTER_API_KEY", ""))


def _insights_host_is_allowed(hostname, allowed_hosts):
    """Return True when the insights host matches the configured allowlist."""
    if not hostname:
        return False

    hostname = hostname.lower().rstrip(".")
    for entry in allowed_hosts:
        candidate = entry.lower().strip().rstrip(".")
        if not candidate:
            continue
        if candidate.startswith("*."):
            suffix = candidate[1:]
            if hostname.endswith(suffix):
                return True
            continue
        if candidate.startswith("."):
            if hostname.endswith(candidate):
                return True
            continue
        if hostname == candidate:
            return True
    return False


def participant_provider():
    """Return the service that may receive participant text.

    Returns a dict {url, host, is_local, model, api_key, problem}. ``problem``
    is "" when the service can be used, otherwise one of "missing", "scheme",
    "https" or "host". Nothing may be sent while there is a problem.
    """
    base = (getattr(settings, "INSIGHTS_API_BASE", "") or "").strip()
    url = f"{base.rstrip('/')}/chat/completions" if base else ""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    is_local = host in ("localhost", "127.0.0.1", "::1")
    allowed_hosts = getattr(settings, "INSIGHTS_ALLOWED_HOSTS", []) or []

    if not base:
        problem = "missing"
    elif parsed.scheme not in ("http", "https") or not host:
        problem = "scheme"
    elif parsed.scheme == "http" and not is_local:
        problem = "https"
    elif allowed_hosts and not is_local and not _insights_host_is_allowed(host, allowed_hosts):
        problem = "host"
    else:
        problem = ""

    return {
        "url": url,
        "host": host,
        "is_local": is_local,
        "model": getattr(settings, "INSIGHTS_MODEL", "") or "llama3",
        "api_key": getattr(settings, "INSIGHTS_API_KEY", ""),
        "problem": problem,
    }


def is_participant_ai_configured():
    """Return True if a usable service for participant text is set."""
    return not participant_provider()["problem"]


def _post_chat(url, headers, payload, timeout, label):
    """POST to a chat service. Return the reply text, or None on any failure.

    Redirects are refused: following one would hand the text to another service.
    """
    try:
        resp = requests.post(
            url, headers=headers, json=payload, timeout=timeout, allow_redirects=False,
        )
        resp.raise_for_status()
        if resp.is_redirect:
            logger.error("%s tried to redirect the request. Nothing was sent on.", label)
            return None
        return resp.json()["choices"][0]["message"]["content"]
    except Exception:
        logger.exception("%s call failed", label)
        return None


def _call_openrouter(system_prompt, user_message, max_tokens=1024):
    """Send a request that holds nothing about participants to OpenRouter."""
    if not is_ai_available():
        return None

    return _post_chat(
        OPENROUTER_URL,
        {
            "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": getattr(settings, "OPENROUTER_SITE_URL", ""),
            "X-Title": "KoNote",
        },
        {
            "model": getattr(settings, "OPENROUTER_MODEL", "") or DEFAULT_OPENROUTER_MODEL,
            "messages": [
                {"role": "system", "content": system_prompt + _SAFETY_FOOTER},
                {"role": "user", "content": user_message},
            ],
            "max_tokens": max_tokens,
            "reasoning": {"enabled": False},
            "include_reasoning": False,
        },
        TIMEOUT_SECONDS,
        "OpenRouter",
    )


def _call_participant_ai(system_prompt, user_message, max_tokens=2048):
    """Send participant text to the service in INSIGHTS_API_BASE, or nowhere."""
    provider = participant_provider()
    if provider["problem"]:
        logger.error(
            "Participant-text AI is not usable (%s). Check INSIGHTS_API_BASE and "
            "INSIGHTS_ALLOWED_HOSTS. Nothing was sent.", provider["problem"],
        )
        return None

    headers = {"Content-Type": "application/json"}
    if provider["api_key"]:
        headers["Authorization"] = f"Bearer {provider['api_key']}"
    return _post_chat(
        provider["url"],
        headers,
        {
            "model": provider["model"],
            "messages": [
                {"role": "system", "content": system_prompt + _SAFETY_FOOTER},
                {"role": "user", "content": user_message},
            ],
            "max_tokens": max_tokens,
        },
        PARTICIPANT_TIMEOUT_SECONDS,
        "Participant-text AI",
    )


# ── Public functions ────────────────────────────────────────────────


def generate_metric_rationale(name, definition, category, metric_type, scale_range):
    """Generate a rationale for a metric using AI.

    Returns {"note": "...", "note_fr": "..."} or None on failure.
    """
    system = (
        "You help Canadian nonprofit administrators document why they use specific "
        "outcome metrics. Given a metric name, definition, category, and type, write "
        "a 1-2 sentence rationale explaining why an organisation would track this metric. "
        "If the name matches a known standardized instrument (PHQ-9, GAD-7, K10, OARS, "
        "AUDIT, etc.), include the original citation. Otherwise, describe what it measures "
        "and suggest what evidence or funder requirement might support its use.\n\n"
        'Return a JSON object: {"note": "English rationale", "note_fr": "French rationale"}.\n'
        "Return ONLY the JSON object, no other text."
    )
    user_msg = (
        f"Metric: {name}\n"
        f"Definition: {definition}\n"
        f"Category: {category}\n"
        f"Type: {metric_type}\n"
        f"Scale: {scale_range or 'not specified'}"
    )
    result = _call_openrouter(system, user_msg, max_tokens=512)
    if result is None:
        return None
    parsed = _parse_ai_json(result, "metric rationale")
    if isinstance(parsed, dict) and "note" in parsed:
        return parsed
    return None


def default_metric_rationale(name, category, metric_type, date_str):
    """Template-based rationale fallback when AI is unavailable."""
    category_labels = {
        "mental_health": "mental health",
        "housing": "housing",
        "employment": "employment",
        "substance_use": "substance use",
        "youth": "youth",
        "general": "general",
        "custom": "custom",
    }
    cat = category_labels.get(category, category)
    type_label = "scale" if metric_type == "scale" else "achievement"
    note = (
        f"Added on {date_str} during initial configuration. "
        f"{cat.title()}-category {type_label} metric."
    )
    note_fr = (
        f"Ajouté le {date_str} lors de la configuration initiale. "
        f"Mesure de type {type_label} dans la catégorie {cat}."
    )
    return {"note": note, "note_fr": note_fr}


def suggest_codes(texts, entries, participant_text, limit=2):
    """Match items to the codes of one published list.

    Args:
        texts: {item id: text}. Text about participants must already be scrubbed.
        entries: list of (code, label, description), the whole list.
        participant_text: True sends the request to the agency's own service.

    Returns:
        {item id: [(code, reason)]}, or None if there is no usable answer.
        Codes that are not in the list are dropped.
    """
    system = (
        "You match the programs, measures and goals of a nonprofit to the codes of one "
        "published code list, for funder reports. Use only codes from the list. "
        f"Give each item up to {limit} codes, best first. Give an empty list if nothing "
        "in the list fits well: a wrong code is worse than none. "
        "Items may be in English or French.\n\n"
        'Return ONLY a JSON object: {"items": [{"id": 1, "codes": '
        '[{"code": "...", "reason": "one short sentence"}]}]}'
    )
    # Long lists go without descriptions, so that they fit in one request
    with_details = len(entries) <= 60
    codes = "\n".join(
        f"{code} = {label}" + (f": {detail[:160]}" if with_details and detail else "")
        for code, label, detail in entries
    )
    items = [{"id": item_id, "text": text[:1500]} for item_id, text in texts.items()]
    user_msg = f"Code list:\n{codes}\n\nItems:\n{json.dumps(items, ensure_ascii=False)}"

    call = _call_participant_ai if participant_text else _call_openrouter
    result = call(system, user_msg, max_tokens=2000)
    if result is None:
        return None
    parsed = _parse_ai_json(result, "code suggestions")
    if not isinstance(parsed, dict) or not isinstance(parsed.get("items"), list):
        return None

    known = {code for code, _label, _detail in entries}
    ids = {str(item_id): item_id for item_id in texts}
    found = {}
    for item in parsed["items"]:
        if not isinstance(item, dict) or str(item.get("id")) not in ids:
            continue
        chosen = {}
        for choice in item.get("codes") if isinstance(item.get("codes"), list) else []:
            code = str(choice.get("code", "")) if isinstance(choice, dict) else ""
            if code in known:
                chosen.setdefault(code, str(choice.get("reason") or "")[:300])
        found[ids[str(item["id"])]] = list(chosen.items())[:limit]
    return found


def suggest_target(participant_words, program_name, metric_catalogue, existing_sections):
    """
    Single-turn AI call: turn participant words into a structured target suggestion.

    Args:
        participant_words: str — what the participant said, PII-scrubbed
        program_name: str — the program this client is enrolled in
        metric_catalogue: list of dicts {id, name, definition, category}
        existing_sections: list of str — names of existing plan sections

    Returns:
        dict {name, description, client_goal, suggested_section,
              metrics: [{metric_id, name, reason}]}
        or None on failure.
    """
    system = (
        "You are a goal-setting assistant for a Canadian nonprofit. "
        "A caseworker has written down what a participant wants to work on, "
        "in the participant's own words. Turn this into a structured, "
        "measurable target.\n\n"
        "LANGUAGE PRINCIPLES:\n"
        "- Use strengths-based, positive language: 'Build social connections' "
        "not 'Reduce isolation'\n"
        "- The participant will see this target. Write the description "
        "in plain language they would recognise as their own goal.\n"
        "- Honour the participant's intent — if they say 'make friends "
        "outside this group', don't reframe it as a program engagement goal. "
        "Keep their voice and direction.\n"
        "- Use Canadian English spelling (colour, centre, behaviour).\n\n"
        "VALIDATION CRITERIA — every target must satisfy ALL EIGHT:\n"
        "1. Observable behaviour (Mager): uses an action verb you can see or hear\n"
        "2. Specific (Locke & Latham): two people would agree on whether achieved\n"
        "3. Measurable indicator (Bandura, GAS): has a scale, score, count, or threshold\n"
        "4. Conditions stated (Mager): specifies circumstances — with or without support\n"
        "5. Success threshold (Mager, SMART): defines what level counts as 'met'\n"
        "6. Time-bound (Doran): specifies a deadline or review date\n"
        "7. Causally linked (Weiss): achieving this plausibly leads to the participant's larger goal\n"
        "8. Participant-meaningful (GAS, Outcome Star): defined with the participant, matters to them\n\n"
        "METRIC SELECTION — this is critical:\n"
        "- Do NOT keyword-match. A metric about 'the group' does NOT fit a "
        "goal about life OUTSIDE the group.\n"
        "- For each candidate metric, ask: 'Does tracking this metric actually "
        "measure progress toward what the PARTICIPANT described?' If the answer "
        "is no, do not include it.\n"
        "- It is better to suggest 0 metrics than to suggest misaligned ones. "
        "An empty metrics array is a valid response.\n"
        "- Prefer metrics that measure the participant's own actions or "
        "experiences, not program attendance or generic wellbeing.\n\n"
        "TARGET-SPECIFIC METRIC:\n"
        "In addition to suggesting existing metrics from the catalogue, generate ONE "
        "custom metric specific to this target. This metric should:\n"
        "- Use a 1–5 scale with behaviourally anchored levels\n"
        "- Each level describes an observable state or action, not a feeling\n"
        "- Level 1 = not started or lowest level, Level 5 = sustained mastery or highest level\n"
        "- Be specific to THIS target (not generic)\n"
        "- Use plain language the participant would understand\n"
        "- Format the definition as: '1 = descriptor\\n2 = descriptor\\n...\\n5 = descriptor'\n\n"
        "SECTION SELECTION:\n"
        "- Match the section to the participant's life goal, not just the "
        "program structure.\n"
        "- You MUST provide a section. Only pick an existing section if it genuinely fits. Otherwise "
        "suggest a new section name that reflects the participant's goal.\n\n"
        "REQUIREMENTS:\n"
        "- name: A concise target name (under 80 characters)\n"
        "- description: An outcome statement satisfying all 8 validation criteria above, "
        "written in plain language the participant would understand\n"
        "- client_goal: The participant's own words, preserved closely\n"
        "- suggested_section: You MUST provide a section. Pick from existing or suggest new.\n"
        "- metrics: 0–3 existing metrics from the catalogue that truly "
        "measure progress toward the participant's stated goal. Each with "
        "metric_id, name, and a one-sentence reason. Empty array is fine.\n"
        "- custom_metric: ONE target-specific metric as described above.\n\n"
        f"PROGRAM: {program_name}\n\n"
        f"EXISTING PLAN SECTIONS: "
        f"{json.dumps(existing_sections) if existing_sections else 'None yet — suggest a new section name.'}\n\n"
        f"AVAILABLE METRICS:\n"
        f"{json.dumps(metric_catalogue, indent=2) if metric_catalogue else 'No metrics available.'}\n\n"
        "RESPONSE FORMAT — return ONLY a JSON object:\n"
        "{\n"
        '  "name": "Concise target name",\n'
        '  "description": "Outcome statement satisfying all 8 criteria",\n'
        '  "client_goal": "Participant\'s own words, preserved closely",\n'
        '  "suggested_section": "Section name",\n'
        '  "metrics": [\n'
        '    {"metric_id": <int>, "name": "Metric name", '
        '"reason": "Why this metric fits"}\n'
        "  ],\n"
        '  "custom_metric": {\n'
        '    "name": "Target-specific metric name",\n'
        '    "definition": "1 = Level 1\\n2 = Level 2\\n3 = Level 3\\n4 = Level 4\\n5 = Level 5",\n'
        '    "min_value": 1,\n'
        '    "max_value": 5,\n'
        '    "unit": "score"\n'
        "  }\n"
        "}\n\n"
        "Return ONLY the JSON object, no other text."
    )
    user_msg = f"Participant's words: {participant_words}"
    result = _call_participant_ai(system, user_msg, max_tokens=1024)
    if result is None:
        return None

    parsed = _parse_ai_json(result, "suggest_target")
    if parsed is None:
        return None

    return _validate_suggest_target_response(parsed, metric_catalogue)


def _validate_suggest_target_response(response, metric_catalogue):
    """Validate the structure of a suggest_target AI response.

    Returns the response dict if valid, or None if validation fails.
    """
    if not isinstance(response, dict):
        logger.warning("suggest_target response is not a dict")
        return None

    # Required string fields
    for key in ("name", "description", "client_goal"):
        if not isinstance(response.get(key), str) or not response[key].strip():
            logger.warning("suggest_target response missing or empty '%s'", key)
            return None

    # suggested_section — required non-empty string
    ss = response.get("suggested_section")
    if not isinstance(ss, str) or not ss.strip():
        response["suggested_section"] = _("General")
        logger.info("suggest_target response missing suggested_section, defaulted to 'General'")

    # Validate metrics array
    catalogue_ids = {m["metric_id"] for m in metric_catalogue} if metric_catalogue else set()
    if isinstance(response.get("metrics"), list):
        valid_metrics = []
        for m in response["metrics"]:
            if not isinstance(m, dict):
                continue
            mid = m.get("metric_id")
            if mid not in catalogue_ids:
                continue
            if not isinstance(m.get("name"), str):
                continue
            if not isinstance(m.get("reason"), str):
                m["reason"] = ""
            valid_metrics.append(m)
        response["metrics"] = valid_metrics
    else:
        response["metrics"] = []

    # Validate custom_metric if present
    cm = response.get("custom_metric")
    if isinstance(cm, dict):
        if not isinstance(cm.get("name"), str) or not cm["name"].strip():
            response["custom_metric"] = None
        elif not isinstance(cm.get("definition"), str) or not cm["definition"].strip():
            response["custom_metric"] = None
        else:
            if not isinstance(cm.get("min_value"), (int, float)):
                cm["min_value"] = 1
            if not isinstance(cm.get("max_value"), (int, float)):
                cm["max_value"] = 5
            if not isinstance(cm.get("unit"), str):
                cm["unit"] = "score"
    else:
        response["custom_metric"] = None

    return response


def generate_outcome_insights(
    program_name, date_range, structured_data, quotes,
    existing_theme_names=None,
):
    """Generate a report-ready narrative draft from qualitative outcome data.

    Args:
        program_name: str
        date_range: str — e.g. "2025-10-01 to 2026-01-31"
        structured_data: dict — output from get_structured_insights()
        quotes: list of dicts — PII-scrubbed quotes with text, target_name
        existing_theme_names: optional list of active theme name strings
            for the program. AI reuses these names when applicable.

    Returns:
        dict {summary, themes, cited_quotes, recommendations,
              suggestion_themes} or None on failure.
    """
    system = (
        "You write concise program report drafts for Canadian nonprofits. "
        "You will receive program outcome data including descriptor trends, "
        "engagement patterns, and participant quotes. Write a narrative summary "
        "that helps staff understand service patterns and outcomes.\n\n"
        "RULES — follow these exactly:\n"
        "- Use ONLY the numbers provided. Never calculate new statistics.\n"
        "- Report explicit counts: '3 of 20 participants mentioned...' not "
        "'participants frequently...'\n"
        "- Your narrative MUST be consistent with the descriptor trend data.\n"
        "- Quote participant words VERBATIM only. Never paraphrase.\n"
        "- If trends are flat or declining, report that honestly.\n"
        "- Rank themes by frequency. Only report the top 3.\n"
        "- If the most frequent theme appears in fewer than 3 quotes, "
        "say 'no dominant themes emerged.'\n"
        "- Use Canadian English spelling (colour, centre).\n"
        "- Some quotes may be in French. Analyse French quotes in French — "
        "do not translate them. When citing a French quote, keep it verbatim. "
        "If a theme is supported only by French quotes, note '(FR)' after "
        "the theme name.\n\n"
        "PARTICIPANT FEEDBACK — this is critical:\n"
        "Read the quotes carefully for actionable feedback. Categorise what "
        "participants are saying into these categories:\n"
        "- 'request': things participants are asking for or need\n"
        "- 'suggestion': ideas participants have for improving the program\n"
        "- 'concern': things participants are unhappy about or struggling with "
        "in the program/service itself (not personal life struggles). "
        "Never use the word 'complaint' — frame all critical feedback as "
        "concerns or unmet needs.\n"
        "- 'praise': things participants appreciate about the program\n"
        "Each finding must include a short description AND at least one "
        "verbatim supporting quote. Only include categories that have evidence "
        "in the quotes — do not invent feedback.\n"
        "Some quotes have source='suggestion' — these are direct responses to "
        "'If you could change one thing about this program, what would it be?' "
        "and may include a staff-assigned priority. Pay special attention to these.\n\n"
        "RECURRING PATTERNS — important:\n"
        "Pay special attention to feedback that individually appears minor but "
        "recurs across multiple participants. Surface these as findings with "
        "accurate counts. A low-priority item mentioned by 5+ participants is "
        "more actionable than a high-priority item mentioned once.\n\n"
        "FOCUS: Return at most 3 participant_feedback items in the main list, "
        "prioritised by: (1) any urgent/safety items, (2) highest-frequency "
        "recurring patterns, (3) highest staff-rated priority. Quality over "
        "quantity — 3 actionable findings are better than 10 vague ones.\n\n"
        "SUGGESTION THEMES — critical for program improvement:\n"
        "Group all suggestion-source quotes into named themes. A theme is a "
        "recurring topic across multiple participant suggestions (e.g. "
        "'Evening availability', 'Transportation barriers').\n"
        "RULES for themes:\n"
        "- You will receive a list of existing theme names. Reuse them EXACTLY "
        "when a suggestion fits an existing theme.\n"
        "- Only create a new theme when NO existing theme fits.\n"
        "- Only theme program-design suggestions (scheduling, activities, "
        "format, resources, staffing). Do NOT theme operational items "
        "(broken equipment, room temperature, parking, snacks). Categorise "
        "operational items as 'operational' so the system can skip them.\n"
        "- A theme needs at least 2 supporting quotes to be worth reporting.\n"
        "- Each theme needs: name (short label), description (1 sentence), "
        "category ('program_design' or 'operational'), keywords (3-5 words "
        "for future matching), and supporting_quotes (verbatim texts).\n\n"
        "Return a JSON object with these keys:\n"
        "- summary: 2-3 paragraphs of narrative text\n"
        "- themes: array of 3-5 theme strings with counts\n"
        "- cited_quotes: array of {text, context} — verbatim only\n"
        "- participant_feedback: array of objects (max 3), each with:\n"
        "    - category: one of 'request', 'suggestion', 'concern', 'praise'\n"
        "    - finding: 1 sentence describing the feedback\n"
        "    - count: how many participants expressed this\n"
        "    - supporting_quotes: array of {text} — verbatim only\n"
        "- suggestion_themes: array of objects, each with:\n"
        "    - name: short theme label (reuse existing names when possible)\n"
        "    - description: 1 sentence describing the theme\n"
        "    - category: 'program_design' or 'operational'\n"
        "    - keywords: array of 3-5 keywords for this theme\n"
        "    - supporting_quotes: array of verbatim quote texts\n"
        "- recommendations: 1 paragraph of staff observations based on the "
        "feedback above\n\n"
        "Return ONLY the JSON object, no other text."
    )

    theme_names = existing_theme_names or []

    # Language distribution for bilingual awareness
    lang_counts = {}
    for q in quotes:
        lang = q.get("lang", "en")
        lang_counts[lang] = lang_counts.get(lang, 0) + 1
    lang_line = ""
    if len(lang_counts) > 1:
        parts = [f"{count} {lang.upper()}" for lang, count in sorted(lang_counts.items())]
        lang_line = f"Language mix: {', '.join(parts)}\n"

    user_msg = (
        f"Program: {program_name}\n"
        f"Period: {date_range}\n"
        f"{lang_line}\n"
        f"Descriptor trends (percentages by month):\n"
        f"{json.dumps(structured_data.get('descriptor_trend', []), indent=2)}\n\n"
        f"Current descriptor distribution:\n"
        f"{json.dumps(structured_data.get('descriptor_distribution', {}), indent=2)}\n\n"
        f"Engagement distribution:\n"
        f"{json.dumps(structured_data.get('engagement_distribution', {}), indent=2)}\n\n"
        f"Total notes: {structured_data.get('note_count', 0)}\n"
        f"Total participants: {structured_data.get('participant_count', 0)}\n\n"
        f"Existing suggestion themes for this program "
        f"(reuse these names when applicable):\n"
        f"{json.dumps(theme_names, indent=2)}\n\n"
        f"Participant quotes (PII-scrubbed, verbatim):\n"
        f"{json.dumps(quotes, indent=2)}"
    )

    result = _call_participant_ai(system, user_msg, max_tokens=2048)
    if result is None:
        return None

    parsed = _parse_ai_json(result, "outcome insights")
    if parsed is None:
        return None

    # Validate response structure
    validated = validate_insights_response(parsed, quotes)
    if validated is None:
        return None
    return validated


def validate_insights_response(response, original_quotes):
    """Validate AI response: check structure, verify quotes are verbatim.

    Returns:
        The response dict if valid, or None if validation fails.
    """
    required_keys = {"summary", "themes", "cited_quotes", "recommendations"}
    if not isinstance(response, dict):
        logger.warning("Insights response is not a dict")
        return None

    missing = required_keys - set(response.keys())
    if missing:
        logger.warning("Insights response missing keys: %s", missing)
        return None

    if not isinstance(response["summary"], str) or len(response["summary"]) < 20:
        logger.warning("Insights summary is too short or not a string")
        return None

    # Verify cited quotes are verbatim substrings of provided quotes
    original_texts = {q["text"] for q in original_quotes}
    if isinstance(response.get("cited_quotes"), list):
        verified_quotes = []
        for cq in response["cited_quotes"]:
            if not isinstance(cq, dict) or "text" not in cq:
                continue
            # Find the matching source quote so we can restore the real note_id
            matching_orig = next(
                (q for q in original_quotes if cq["text"] in q["text"]), None
            )
            if matching_orig is not None:
                # Strip AI-provided note_id (AI fabricates IDs), restore from source
                cq.pop("note_id", None)
                if "note_id" in matching_orig:
                    cq["note_id"] = matching_orig["note_id"]
                verified_quotes.append(cq)
            else:
                logger.info("AI quote not verbatim, skipping")
        response["cited_quotes"] = verified_quotes

    # Shown as one paragraph, but some models return a list
    if isinstance(response["recommendations"], list):
        response["recommendations"] = " ".join(str(r) for r in response["recommendations"])

    # Ensure themes is a list
    if not isinstance(response.get("themes"), list):
        response["themes"] = []

    # Validate participant_feedback — optional key (older cached responses won't have it)
    valid_categories = {"request", "suggestion", "concern", "complaint", "praise"}
    if isinstance(response.get("participant_feedback"), list):
        verified_feedback = []
        for item in response["participant_feedback"]:
            if not isinstance(item, dict):
                continue
            if item.get("category") not in valid_categories:
                continue
            if not item.get("finding"):
                continue
            # Verify supporting quotes are verbatim
            if isinstance(item.get("supporting_quotes"), list):
                verified_sq = []
                for sq in item["supporting_quotes"]:
                    if not isinstance(sq, dict) or "text" not in sq:
                        continue
                    is_verbatim = any(sq["text"] in orig for orig in original_texts)
                    if is_verbatim:
                        # Strip note_id — AI fabricates IDs.
                        sq.pop("note_id", None)
                        verified_sq.append(sq)
                    else:
                        logger.info("Feedback quote not verbatim, skipping")
                item["supporting_quotes"] = verified_sq
            else:
                item["supporting_quotes"] = []
            # Only keep feedback items that still have at least one verified quote
            if item["supporting_quotes"]:
                verified_feedback.append(item)
        response["participant_feedback"] = verified_feedback
    else:
        response["participant_feedback"] = []

    # Validate suggestion_themes — optional (older cached responses won't have it)
    if isinstance(response.get("suggestion_themes"), list):
        verified_themes = []
        for st in response["suggestion_themes"]:
            if not isinstance(st, dict):
                continue
            if not st.get("name") or not isinstance(st["name"], str):
                continue
            if st.get("category") not in ("program_design", "operational"):
                st["category"] = "program_design"
            # Verify supporting quotes are verbatim
            if isinstance(st.get("supporting_quotes"), list):
                verified_sq = [
                    q for q in st["supporting_quotes"]
                    if isinstance(q, str)
                    and any(q in orig for orig in original_texts)
                ]
                st["supporting_quotes"] = verified_sq
            else:
                st["supporting_quotes"] = []
            if not isinstance(st.get("keywords"), list):
                st["keywords"] = []
            verified_themes.append(st)
        response["suggestion_themes"] = verified_themes
    else:
        response["suggestion_themes"] = []

    return response


def generate_focused_analysis(question, suggestions, program_name):
    """Run a focused theme analysis on suggestions for a manager's question.

    Args:
        question: str — the manager's question (max 500 chars)
        suggestions: list of dicts — PII-scrubbed suggestions with text, priority
        program_name: str

    Returns:
        dict {relevant_count, total_count, summary, sub_themes, suggestion}
        or None on failure.
    """
    system = (
        "You are an outcome-tracking assistant for a Canadian nonprofit. "
        "A program manager has a question about participant suggestions. "
        "You will receive the question and a list of PII-scrubbed participant "
        "suggestions. Analyse them and respond.\n\n"
        "RULES:\n"
        "- Search the suggestions for content relevant to the question\n"
        "- Group relevant suggestions into sub-themes if distinct patterns exist\n"
        "- Provide a synthesised summary — NEVER return verbatim quotes\n"
        "- Report how many suggestions are relevant out of total\n"
        "- If nothing relevant is found, say so clearly\n"
        "- Use Canadian English spelling (colour, centre)\n\n"
        "Return a JSON object:\n"
        "{\n"
        '  "relevant_count": <int>,\n'
        '  "total_count": <int>,\n'
        '  "summary": "<synthesised summary paragraph>",\n'
        '  "sub_themes": [\n'
        '    {"name": "<short label>", "description": "<1 sentence>", "count": <int>}\n'
        "  ],\n"
        '  "suggestion": "<optional: suggest a theme name if pattern is worth tracking>"\n'
        "}\n\n"
        "Return ONLY the JSON object, no other text."
    )

    suggestion_texts = []
    for s in suggestions:
        text = s.get("text", "")
        priority = s.get("priority", "")
        if priority:
            suggestion_texts.append(f"[{priority}] {text}")
        else:
            suggestion_texts.append(text)

    user_msg = (
        f"Program: {program_name}\n"
        f"Question: {question}\n\n"
        f"Participant suggestions ({len(suggestions)} total, PII-scrubbed):\n"
        + "\n".join(f"- {t}" for t in suggestion_texts)
    )

    result = _call_participant_ai(system, user_msg, max_tokens=1024)
    if result is None:
        return None

    parsed = _parse_ai_json(result, "focused analysis")
    if parsed is None:
        return None

    return _validate_focused_analysis(parsed, len(suggestions))


def _validate_focused_analysis(response, total_suggestions):
    """Validate the focused analysis AI response structure."""
    if not isinstance(response, dict):
        logger.warning("Focused analysis response is not a dict")
        return None

    if not isinstance(response.get("summary"), str) or not response["summary"].strip():
        logger.warning("Focused analysis response missing summary")
        return None

    # Ensure counts are reasonable
    response["total_count"] = total_suggestions
    rc = response.get("relevant_count", 0)
    if not isinstance(rc, int) or rc < 0:
        response["relevant_count"] = 0
    if response["relevant_count"] > total_suggestions:
        response["relevant_count"] = total_suggestions

    # Validate sub_themes
    if isinstance(response.get("sub_themes"), list):
        valid_themes = []
        for st in response["sub_themes"]:
            if isinstance(st, dict) and isinstance(st.get("name"), str):
                if not isinstance(st.get("description"), str):
                    st["description"] = ""
                if not isinstance(st.get("count"), int):
                    st["count"] = 0
                valid_themes.append(st)
        response["sub_themes"] = valid_themes
    else:
        response["sub_themes"] = []

    if not isinstance(response.get("suggestion"), str):
        response["suggestion"] = ""

    return response
