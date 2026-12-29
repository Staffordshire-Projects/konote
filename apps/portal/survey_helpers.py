"""Helpers for portal survey rendering: page grouping and sections to show."""


def group_sections_into_pages(sections):
    """Group a list of SurveySection objects into pages.

    Sections are grouped sequentially. A section with page_break=True
    starts a new page. Returns a list of lists.
    """
    if not sections:
        return []
    pages = [[]]
    for section in sections:
        if section.page_break and pages[-1]:
            pages.append([])
        pages[-1].append(section)
    return pages


def sections_to_show(sections, is_identified=False):
    """Return the sections to ask about.

    When we know who the participant is, sections marked
    skip_for_identified are left out: their answers are already on file.
    """
    return [s for s in sections if not (is_identified and s.skip_for_identified)]


def get_partial_answers_dict(assignment):
    """Load all PartialAnswer values for an assignment as {question_pk: value}."""
    from apps.surveys.models import PartialAnswer
    partials = PartialAnswer.objects.filter(assignment=assignment)
    return {pa.question_id: pa.value for pa in partials}
