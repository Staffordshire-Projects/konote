"""Who and what counts in a report: one set of rules for every report.

- A program is credited with its own work only: the notes it wrote and the
  group sessions it held. An older note that names no program counts when the
  person has only ever been in the programs being reported on.
- A person counts as served when the program wrote a note about a contact with
  them, or marked them present at a group session, during the period. People
  who have since finished still count. An unanswered call or a message left
  does not make someone "served".
- A person is new when their first ever start in the program falls in the
  period. Someone who left and came back is not new.
- Dates are dates of service, not the day the note was typed.
"""
from collections import defaultdict
from datetime import datetime, time

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.clients.models import ServiceEpisode
from apps.groups.models import GroupSession, GroupSessionAttendance
from apps.notes.models import MetricValue, ProgressNote

UNANSWERED = ("no_answer", "left_message")
NOT_STARTED = ("planned", "waitlist", "cancelled")


def own_notes(programs):
    """Return this program's (or these programs') notes, of any date."""
    ids = [program.pk for program in programs]
    enrolments = ServiceEpisode.objects.filter(client_file=OuterRef("client_file"))
    return ProgressNote.objects.filter(status="default").filter(
        Q(author_program_id__in=ids)
        | Q(
            Exists(enrolments.filter(program_id__in=ids)),
            ~Exists(enrolments.exclude(program_id__in=ids)),
            author_program__isnull=True,
        )
    )


class ServicePeriod:
    """The work of one or more programs between two dates, inclusive.

    ``user`` keeps practice records and real records apart. Without a user,
    both are included. Either date may be left out.
    """

    def __init__(self, programs, date_from=None, date_to=None, user=None):
        self.programs = list(programs)
        self.program_ids = [program.pk for program in self.programs]
        self.date_from = date_from
        self.date_to = date_to
        self.is_demo = None if user is None else bool(user.is_demo)
        self._served = None

    @property
    def confidential(self):
        return any(program.is_confidential for program in self.programs)

    def _within(self, field):
        zone = timezone.get_current_timezone()
        query = Q()
        if self.date_from:
            query &= Q(**{f"{field}__gte": datetime.combine(self.date_from, time.min, zone)})
        if self.date_to:
            query &= Q(**{f"{field}__lte": datetime.combine(self.date_to, time.max, zone)})
        return query

    def _same_kind(self, field):
        return Q() if self.is_demo is None else Q(**{f"{field}__is_demo": self.is_demo})

    def notes(self):
        return own_notes(self.programs).filter(
            (Q(backdate__isnull=False) & self._within("backdate"))
            | (Q(backdate__isnull=True) & self._within("created_at")),
            self._same_kind("client_file"),
        )

    def sessions(self):
        sessions = GroupSession.objects.filter(group__program_id__in=self.program_ids)
        if self.date_from:
            sessions = sessions.filter(session_date__gte=self.date_from)
        if self.date_to:
            sessions = sessions.filter(session_date__lte=self.date_to)
        return sessions

    def attendance(self):
        """People marked present, including names listed without a file."""
        present = GroupSessionAttendance.objects.filter(
            present=True, group_session__in=self.sessions(),
        )
        if self.is_demo is None:
            return present
        return present.filter(
            Q(membership__client_file__is_demo=self.is_demo)
            | Q(membership__client_file__isnull=True)
        )

    def served_ids(self):
        if self._served is None:
            noted = self.notes().exclude(outcome__in=UNANSWERED)
            self._served = set(
                noted.order_by().values_list("client_file_id", flat=True).distinct()
            ) | set(
                self.attendance().filter(membership__client_file__isnull=False)
                .order_by().values_list("membership__client_file_id", flat=True).distinct()
            )
        return self._served

    def new_ids(self):
        """People whose first ever start in these programs is in the period."""
        episodes = ServiceEpisode.objects.filter(
            self._same_kind("client_file"), program_id__in=self.program_ids,
        ).exclude(status__in=NOT_STARTED).prefetch_related("status_changes")
        first = {}
        for episode in episodes:
            start = _start_of(episode)
            if episode.client_file_id not in first or start < first[episode.client_file_id]:
                first[episode.client_file_id] = start
        return {
            client_id for client_id, start in first.items()
            if (not self.date_from or start >= self.date_from)
            and (not self.date_to or start <= self.date_to)
        }

    def enrolled_ids(self):
        """People enrolled at any time in the period."""
        found = set()
        episodes = ServiceEpisode.objects.filter(
            self._same_kind("client_file"), program_id__in=self.program_ids,
        ).exclude(status__in=NOT_STARTED).prefetch_related("status_changes")
        for episode in episodes:
            if self.date_to and _start_of(episode) > self.date_to:
                continue
            if episode.status == "finished" and self.date_from:
                end = episode.ended_at or episode.unenrolled_at
                if end is None or timezone.localdate(end) < self.date_from:
                    continue
            found.add(episode.client_file_id)
        return found

    def totals(self):
        """Exact service figures. Hide small ones before showing them."""
        notes = self.notes()
        attempts = notes.filter(outcome__in=UNANSWERED).count()
        present = self.attendance()
        attendances = present.count()
        sessions = present.order_by().values("group_session_id").distinct().count()
        return {
            "served": len(self.served_ids()),
            "new": len(self.new_ids()),
            "contacts": notes.count() - attempts,
            "attempts": attempts,
            "sessions": sessions,
            "attendances": attendances,
            "average_attendance": round(attendances / sessions, 1) if sessions else None,
        }

    def answers(self, metric_defs=None):
        """Return {metric: {client_id: [answers of one note, …]}}, oldest first.

        Each person's list holds one item per note: the list of answers given
        in that note, because two goals can use the same measure.
        """
        values = MetricValue.objects.filter(
            progress_note_target__progress_note__in=self.notes(),
        ).exclude(value="").select_related(
            "metric_def", "progress_note_target__progress_note",
        )
        if metric_defs is not None:
            values = values.filter(metric_def__in=metric_defs)
        metrics = {}
        found = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        for value in values:
            note = value.progress_note_target.progress_note
            metrics[value.metric_def_id] = value.metric_def
            when = (note.backdate or note.created_at, note.created_at, note.pk)
            found[value.metric_def_id][note.client_file_id][when].append(value.value)
        return {
            metrics[metric_id]: {
                client_id: [by_note[when] for when in sorted(by_note)]
                for client_id, by_note in people.items()
            }
            for metric_id, people in found.items()
        }


def _start_of(episode):
    """The date service first began in this enrolment.

    Coming back overwrites ``started_at``, so the earlier of the two dates is
    used, except for people who first waited or were planned: they start when
    they first become active.
    """
    changes = list(episode.status_changes.all())
    if any(change.status in NOT_STARTED for change in changes):
        active = [change.changed_at for change in changes if change.status == "active"]
        if active:
            return timezone.localdate(min(active))
    dates = [when for when in (episode.enrolled_at, episode.started_at) if when]
    return timezone.localdate(min(dates))
