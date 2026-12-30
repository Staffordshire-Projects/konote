"""Everything held about one person, for "Export All Data".

``collect`` builds one list of sections. The PDF, the spreadsheet and the
data file all print that list, so they cannot differ. To add something to
the export, add a section here.
"""
import csv
import io
import json
from dataclasses import dataclass, field

from django.db.models import Prefetch
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import get_language, gettext as _

from apps.circles.helpers import get_visible_circles
from apps.clients.models import CustomFieldDefinition
from apps.communications.models import StaffMessage
from apps.notes.models import MetricValue, ProgressNoteTarget
from apps.programs.access import get_visible_program_ids, in_programs
from apps.programs.models import Program

from .csv_utils import sanitise_csv_row

FORMAT_VERSION = "2.0"


@dataclass
class Section:
    """One kind of record. ``columns`` holds (key, label) pairs."""

    key: str
    title: str
    columns: list
    rows: list = field(default_factory=list)
    as_table: bool = False  # In the PDF: a table, for short values only

    @property
    def records(self):
        """Each row as (label, value) pairs, without the empty ones."""
        return [
            [(label, value) for (_key, label), value in zip(self.columns, row) if value != ""]
            for row in self.rows
        ]


def _text(value):
    """Return the value as it is printed: dates in ISO form, yes or no, or text."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return _("Yes") if value else _("No")
    if hasattr(value, "hour"):
        value = timezone.localtime(value) if timezone.is_aware(value) else value
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value)


def _section(key, title, columns, rows, as_table=False):
    return Section(
        key, title, columns, [[_text(value) for value in row] for row in rows], as_table)


def _name(user):
    return user.display_name if user else ""


def _choice(record, name):
    """Return the label of a choice, or nothing when none was made."""
    return getattr(record, f"get_{name}_display")() if getattr(record, name) else ""


def _program(program):
    return program.translated_name if program else ""


def _day(moment):
    return timezone.localdate(moment) if moment else ""


def collect(client, user, include, active_program_ids=None):
    """Return the sections of the file, empty ones included.

    ``include`` holds the groups chosen on the form: plans, notes, metrics,
    events, contacts and custom_fields. Contact details, consent and
    enrolments are always there. ``active_program_ids`` is the program the
    reader has chosen to work in, so a file never mixes in a program they
    are not looking at.
    """
    builders = [(None, _always)] + [
        (group, builder) for group, _label, builder in GROUPS if group in include]
    programs = get_visible_program_ids(user, client, active_program_ids)
    return [
        section
        for _group, builder in builders
        for section in builder(client, user, programs)
    ]


def _always(client, user, programs):
    details = [
        ("first_name", _("First Name"), client.first_name),
        ("last_name", _("Last Name"), client.last_name),
        ("middle_name", _("Middle Name"), client.middle_name),
        ("preferred_name", _("Preferred Name"), client.preferred_name),
        ("record_id", _("Record ID"), client.record_id),
        ("date_of_birth", _("Date of Birth"), client.birth_date),
        ("phone", _("Phone"), client.phone),
        ("phone_last_confirmed", _("Phone last confirmed"), client.phone_last_confirmed),
        ("email", _("Email"), client.email),
        ("preferred_language", _("Preferred language"), client.get_preferred_language_display()),
        ("preferred_contact_method", _("Preferred contact method"),
         _choice(client, "preferred_contact_method")),
        ("status", _("Status"), client.get_status_display()),
        ("status_reason", _("Reason for status"), client.status_reason),
        ("created", _("Created"), _day(client.created_at)),
        ("last_updated", _("Last Updated"), _day(client.updated_at)),
        ("consent_given", _("Consent Given"), _day(client.consent_given_at)),
        ("consent_type", _("Consent Type"), client.consent_type),
        ("keep_until", _("Retention Expires"), client.retention_expires),
        ("text_messages_allowed", _("Agreed to text messages"), client.sms_consent),
        ("text_messages_allowed_on", _("Agreed to text messages on"), client.sms_consent_date),
        ("text_messages_withdrawn_on", _("Withdrew from text messages on"),
         client.sms_consent_withdrawn_date),
        ("email_allowed", _("Agreed to email"), client.email_consent),
        ("email_allowed_on", _("Agreed to email on"), client.email_consent_date),
        ("email_withdrawn_on", _("Withdrew from email on"), client.email_consent_withdrawn_date),
        ("messaging_consent_notes", _("Notes on messaging consent"), client.consent_notes),
    ]
    yield _section(
        "details", _("Participant Information"),
        [(key, label) for key, label, _value in details],
        [[value for _key, _label, value in details]],
    )
    yield _section(
        "consent_history", _("Consent history"),
        [("date", _("Date")), ("event", _("Event")), ("type", _("Type")),
         ("reason", _("Reason")), ("received", _("How it was received")),
         ("notes", _("Notes")), ("recorded_by", _("Recorded by"))],
        [(event.event_date, event.get_event_type_display(), event.consent_type,
          _choice(event, "withdrawal_reason"),
          event.request_received_via, event.notes, event.recorded_by_display)
         for event in client.consent_events.order_by("event_date", "pk")],
    )
    enrolments = client.enrolments.filter(program_id__in=programs).select_related("program", "primary_worker").order_by("enrolled_at")
    yield _section(
        "programs", _("Program Enrolments"),
        [("name", _("Program")), ("status", _("Status")), ("enrolled", _("Enrolled")),
         ("unenrolled", _("Unenrolled")), ("worker", _("Assigned worker")),
         ("referral_source", _("Referral source")), ("end_reason", _("End reason")),
         ("status_reason", _("Reason for status"))],
        [(_program(e.program), e.get_status_display(), _day(e.enrolled_at), _day(e.unenrolled_at),
          _name(e.primary_worker), _choice(e, "referral_source"), _choice(e, "end_reason"),
          e.status_reason)
         for e in enrolments],
    )


def _plans(client, user, programs):
    sections = client.plan_sections.filter(in_programs(programs, "program")).select_related("program")
    yield _section(
        "plan_goals", _("Plan Sections and Targets"),
        [("program", _("Program")), ("section", _("Section")), ("goal", _("Target")),
         ("in_their_words", _("In the participant's words")), ("description", _("Description")),
         ("action_steps", _("Action steps")), ("status", _("Status")),
         ("status_reason", _("Reason for status")), ("achievement", _("Achievement")),
         ("target_date", _("Target date")), ("created", _("Created")),
         ("standard_codes", _("Standard codes"))],
        [(_program(section.program), section.name, goal.name, goal.client_goal, goal.description,
          goal.action_steps, goal.get_status_display(), goal.status_reason,
          _choice(goal, "achievement_status"), goal.target_date, _day(goal.created_at),
          "; ".join(f"{m.taxonomy_label} ({m.taxonomy_code})" for m in goal.taxonomy_mappings.all()
                    if m.mapping_status == "approved"))
         for section in sections.prefetch_related("targets__taxonomy_mappings") for goal in section.targets.all()],
    )


def _own_notes(client, programs):
    return client.progress_notes.filter(in_programs(programs)).select_related(
        "author", "author_program")


def _notes(client, user, programs):
    notes = _own_notes(client, programs).prefetch_related(Prefetch(
        "target_entries", ProgressNoteTarget.objects.select_related("plan_target").order_by("pk")))
    notes = sorted(notes, key=lambda note: note.effective_date)
    yield _section(
        "notes", _("Progress Notes"),
        [("number", _("Note number")), ("date", _("Date")), ("type", _("Type")),
         ("interaction", _("Interaction type")), ("outcome", _("Outcome")),
         ("program", _("Program")), ("author", _("Author")), ("content", _("Content")),
         ("summary", _("Summary")), ("participant_words", _("Participant's words")),
         ("participant_suggestion", _("Participant's suggestion")),
         ("engagement", _("Engagement")), ("working_relationship", _("Working relationship (1 to 5)")),
         ("minutes", _("Duration (minutes)")), ("modality", _("Session modality")),
         ("follow_up", _("Follow up by")), ("status", _("Status")),
         ("status_reason", _("Reason for status")), ("written", _("Written"))],
        [(note.pk, _day(note.effective_date), note.get_note_type_display(),
          note.get_interaction_type_display(), _choice(note, "outcome"),
          _program(note.author_program), _name(note.author), note.notes_text, note.summary,
          note.participant_reflection, note.participant_suggestion,
          _choice(note, "engagement_observation"),
          note.alliance_rating, note.duration_minutes,
          _choice(note, "modality"), note.follow_up_date,
          note.get_status_display(), note.status_reason, note.created_at)
         for note in notes],
    )
    yield _section(
        "notes_on_goals", _("Notes on each goal"),
        [("note_number", _("Note number")), ("date", _("Date")), ("goal", _("Target")),
         ("progress", _("How are things going?")), ("participant_words", _("Participant's words")),
         ("notes", _("Notes"))],
        [(note.pk, _day(note.effective_date), entry.plan_target.name,
          _choice(entry, "progress_descriptor"),
          entry.client_words, entry.notes)
         for note in notes for entry in note.target_entries.all()],
    )


def _metrics(client, user, programs):
    values = MetricValue.objects.filter(
        progress_note_target__progress_note__in=_own_notes(client, programs),
    ).select_related(
        "metric_def", "progress_note_target__plan_target",
        "progress_note_target__progress_note__author",
    )
    rows = []
    for value in values:
        note = value.progress_note_target.progress_note
        rows.append((
            _day(note.effective_date), value.progress_note_target.plan_target.name,
            value.metric_def.translated_name, value.value, value.metric_def.translated_unit,
            _name(note.author), note.get_status_display(), note.pk))
    yield _section(
        "measures", _("Measures"),
        [("date", _("Date")), ("goal", _("Target")), ("measure", _("Metric")),
         ("value", _("Value")), ("unit", _("Unit")), ("author", _("Author")),
         ("note_status", _("Status")), ("note_number", _("Note number"))],
        sorted(rows, key=lambda row: (row[0], row[-1])), as_table=True,
    )


def _events(client, user, programs):
    events = client.events.filter(in_programs(programs)).select_related(
        "event_type", "author_program", "meeting").order_by("start_timestamp")
    rows = []
    for event in events:
        meeting = getattr(event, "meeting", None)
        rows.append((
            _day(event.start_timestamp) if event.all_day else event.start_timestamp,
            event.end_timestamp, event.event_type.name if event.event_type else "",
            event.title, event.description, _program(event.author_program),
            meeting.location if meeting else "",
            _(meeting.get_status_display()) if meeting else "",
            _("Cancelled") if event.status == "cancelled" else ""))
    yield _section(
        "events", _("Events and meetings"),
        [("date", _("Date")), ("end", _("End")), ("type", _("Type")), ("title", _("Title")),
         ("description", _("Description")), ("program", _("Program")),
         ("location", _("Location")), ("meeting", _("Meeting")), ("status", _("Status"))],
        rows,
    )
    memberships = client.group_memberships.filter(
        in_programs(programs, "group__program")).select_related("group__program")
    yield _section(
        "groups", _("Groups"),
        [("group", _("Group")), ("program", _("Program")), ("role", _("Role")),
         ("status", _("Status")), ("joined", _("Joined"))],
        [(m.group.name, _program(m.group.program), m.get_role_display(), m.get_status_display(),
          _day(m.created_at)) for m in memberships], as_table=True,
    )
    attendance = []
    for membership in memberships.prefetch_related(
            "attendance_records__group_session", "highlights"):
        said = {h.group_session_id: h.notes for h in membership.highlights.all()}
        attendance += [
            (record.group_session.session_date, membership.group.name, record.present,
             said.get(record.group_session_id, ""))
            for record in membership.attendance_records.all()]
    yield _section(
        "group_attendance", _("Group attendance"),
        [("date", _("Date")), ("group", _("Group")), ("present", _("Present")),
         ("observation", _("Observation"))],
        sorted(attendance, key=lambda row: row[0]), as_table=True,
    )
    circles = client.circle_memberships.filter(
        circle__in=get_visible_circles(user)).select_related("circle")
    yield _section(
        "circles", _("Circles"),
        [("circle", _("Circle")), ("relationship", _("Relationship")),
         ("primary_contact", _("Primary contact")), ("status", _("Status"))],
        [(m.circle.name, m.relationship_label, m.is_primary_contact, m.get_status_display())
         for m in circles], as_table=True,
    )


def _contacts(client, user, programs):
    alerts = client.alerts.filter(in_programs(programs)).select_related("author", "author_program")
    yield _section(
        "alerts", _("Alerts"),
        [("date", _("Date")), ("alert", _("Alert")), ("status", _("Status")),
         ("status_reason", _("Reason for status")), ("author", _("Author")),
         ("program", _("Program"))],
        [(_day(a.created_at), a.content, a.get_status_display(), a.status_reason,
          _name(a.author), _program(a.author_program)) for a in alerts.order_by("created_at")],
    )
    log = client.communications.filter(in_programs(programs)).select_related(
        "logged_by", "author_program")
    yield _section(
        "contact_log", _("Contact log"),
        [("date", _("Date")), ("direction", _("Direction")), ("channel", _("Channel")),
         ("outcome", _("Outcome")), ("subject", _("Subject")), ("content", _("Content")),
         ("logged_by", _("Recorded by")), ("program", _("Program"))],
        [(c.created_at, c.get_direction_display(), c.get_channel_display(),
          _choice(c, "outcome"), c.subject, c.content,
          _name(c.logged_by), _program(c.author_program)) for c in log.order_by("created_at")],
    )
    messages = StaffMessage.objects.visible_to(user).filter(
        in_programs(programs), client_file=client).select_related(
        "left_by", "for_user")
    yield _section(
        "staff_messages", _("Messages between staff"),
        [("date", _("Date")), ("from", _("From")), ("to", _("To")), ("message", _("Message"))],
        [(m.created_at, _name(m.left_by), _name(m.for_user), m.content)
         for m in messages.order_by("created_at")],
    )
    portal = [
        (m.created_at, _("Participant"), m.content) for m in client.portal_messages.all()
    ] + [
        (n.created_at, _name(n.from_user), n.content) for n in client.staff_portal_notes.all()
    ]
    yield _section(
        "portal_messages", _("Participant portal messages"),
        [("date", _("Date")), ("from", _("From")), ("message", _("Message"))],
        sorted(portal, key=lambda row: row[0]),
    )
    yield _section(
        "correction_requests", _("Correction requests"),
        [("date", _("Date")), ("about", _("About")), ("request", _("Request")),
         ("status", _("Status")), ("response", _("Response"))],
        [(_day(r.created_at), r.get_data_type_display(), r.description, r.get_status_display(),
          r.staff_response) for r in client.portal_correction_requests.order_by("created_at")],
    )


def _forms(client, user, programs):
    answers = client.detail_values.select_related("field_def").order_by(
        "field_def__group__sort_order", "field_def__sort_order")
    yield _section(
        "custom_fields", _("Custom Fields"),
        [("name", _("Field")), ("value", _("Value"))],
        [(a.field_def.translated_name if hasattr(a.field_def, "translated_name")
          else a.field_def.name, a.get_value()) for a in answers if a.get_value()],
        as_table=True,
    )
    submissions = client.registration_submissions.filter(
        registration_link__program_id__in=programs).select_related("registration_link__program")
    names = dict(CustomFieldDefinition.objects.values_list("pk", "name"))
    rows = []
    for submission in submissions.order_by("submitted_at"):
        answers = [
            (_("First Name"), submission.first_name), (_("Last Name"), submission.last_name),
            (_("Email"), submission.email), (_("Phone"), submission.phone),
            *((names.get(int(pk), pk), value) for pk, value in submission.field_values.items()),
            (_("Status"), submission.get_status_display()),
            (_("Review notes"), submission.review_notes),
        ]
        rows += [
            (_day(submission.submitted_at), submission.registration_link.title, question,
             ", ".join(map(str, value)) if isinstance(value, list) else value)
            for question, value in answers if value]
    yield _section(
        "registration_forms", _("Registration forms"),
        [("date", _("Date")), ("form", _("Form")), ("question", _("Question")),
         ("answer", _("Answer"))],
        rows, as_table=True,
    )
    french = (get_language() or "en").startswith("fr")
    rows = [
        (_day(response.submitted_at), response.survey.name,
         french and answer.question.question_text_fr or answer.question.question_text,
         answer.display_value)
        for response in client.survey_responses.select_related("survey").order_by("submitted_at")
        for answer in response.answers.select_related("question").order_by(
            "question__section__sort_order", "question__sort_order")]
    yield _section(
        "surveys", _("Survey answers"),
        [("date", _("Date")), ("survey", _("Survey")), ("question", _("Question")),
         ("answer", _("Answer"))],
        rows, as_table=True,
    )


# The choices on the form: (key, label, builder)
GROUPS = [
    ("plans", lambda: _("Plan sections and targets"), _plans),
    ("notes", lambda: _("Progress notes"), _notes),
    ("metrics", lambda: _("Metric values"), _metrics),
    ("events", lambda: _("Events, meetings, groups, attendance and circles"), _events),
    ("contacts", lambda: _("Alerts, contact log and messages"), _contacts),
    ("custom_fields", lambda: _("Custom fields, registration forms and surveys"), _forms),
]


def programs_covered(client, user, active_program_ids=None):
    """Return the names of the programs whose records the file holds."""
    programs = Program.objects.filter(
        pk__in=get_visible_program_ids(user, client, active_program_ids),
        client_enrolments__client_file=client,
    ).distinct().order_by("name")
    return ", ".join(p.translated_name for p in programs) or _("none")


def coverage(client, user, include, sections, active_program_ids=None):
    """Say in plain words what the file covers and what it leaves out."""
    lines = [
        _("This file covers these programs: %(programs)s.") % {
            "programs": programs_covered(client, user, active_program_ids)},
        _("Records of any other program are not here. Each program exports its own part."),
    ]
    empty = [section.title for section in sections if not section.rows]
    if empty:
        lines.append(_("Nothing is recorded under: %(items)s.") % {"items": "; ".join(empty)})
    left_out = [label() for group, label, _builder in GROUPS if group not in include]
    if left_out:
        lines.append(_("Left out by the person who made this file: %(items)s.") % {
            "items": "; ".join(left_out)})
    lines.append(_(
        "Also not here: entries in the participant's private portal journal, which staff cannot "
        "read; unfinished drafts; messages addressed to another worker; the log of who opened the file; and access, safety and "
        "deletion settings."))
    lines.append(_("Paper files and anything kept outside KoNote are not here."))
    return lines


def to_csv(sections, lines):
    """Return the spreadsheet: one block for each section."""
    output = io.StringIO()
    writer = csv.writer(output)

    def write(row):
        writer.writerow(sanitise_csv_row(row))

    write(["=== %s ===" % _("About this file").upper()])
    for line in lines:
        write([line])
    for section in filter(lambda section: section.rows, sections):
        writer.writerow([])
        write(["=== %s ===" % section.title.upper()])
        if len(section.rows) == 1 and section.key == "details":
            for label, value in section.records[0]:
                write([label, value])
            continue
        write([label for _key, label in section.columns])
        for row in section.rows:
            write(row)
    return output.getvalue()


def to_json(sections, lines, exported_by):
    """Return the data file: one list of records for each section."""
    client = {}
    for section in sections:
        keys = [key for key, _label in section.columns]
        records = [dict(zip(keys, row)) for row in section.rows]
        if section.key == "details":
            client = {**records[0], **client}
        else:
            client[section.key] = records
    return json.dumps({
        "export_metadata": {
            "exported_at": timezone.now().isoformat(),
            "exported_by": exported_by,
            "format_version": FORMAT_VERSION,
            "about": lines,
        },
        "client": client,
    }, ensure_ascii=False, indent=2)


def to_html(client, sections, lines, exported_by):
    """Return the page that becomes the PDF."""
    return render_to_string("reports/pdf_client_data_export.html", {
        "client": client,
        "sections": [section for section in sections if section.rows],
        "coverage": lines,
        "generated_at": timezone.now(),
        "generated_by": exported_by,
    })
