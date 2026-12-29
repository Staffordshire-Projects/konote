"""Who and what counts in reports, and how small groups are hidden."""
from datetime import date, datetime, time
from decimal import Decimal

from cryptography.fernet import Fernet
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

import konote.encryption as enc_module
from apps.auth_app.models import User
from apps.clients.models import ClientAccessBlock, ClientFile, ServiceEpisode
from apps.groups.models import Group, GroupMembership, GroupSession, GroupSessionAttendance
from apps.notes.models import MetricValue, ProgressNote, ProgressNoteTarget
from apps.plans.models import MetricDefinition, PlanSection, PlanTarget
from apps.programs.models import Program, UserProgramRole
from apps.reports.aggregation import metric_table
from apps.reports.build_report import collect, to_csv
from apps.reports.chart_utils import generate_metric_charts, is_chart_available
from apps.reports.export_engine import collect_report, report_csv_rows
from apps.reports.forms import MetricExportForm
from apps.reports.models import DemographicBreakdown, Partner, ReportMetric, ReportTemplate
from apps.reports.outcomes import outcome_rows, outcome_rows_by_group
from apps.reports.service import ServicePeriod
from apps.reports.suppression import (
    cells_to_hide, protect_counts, protect_share, suppress_small_cell,
)

START, END = date(2025, 4, 1), date(2026, 3, 31)


def at(day):
    return timezone.make_aware(datetime.combine(day, time(12)))


class HidingRulesTest(SimpleTestCase):
    def test_small_counts_and_zero(self):
        self.assertEqual([suppress_small_cell(n) for n in (0, 1, 4, 5)], [0, "< 5", "< 5", 5])
        self.assertEqual(suppress_small_cell(7, 10), "< 10")

    def test_nothing_hidden_when_every_group_is_large(self):
        counts = [("a", 15), ("b", 10), ("c", 0)]
        self.assertEqual(protect_counts(counts), counts)

    def test_first_group_is_hidden_like_any_other(self):
        self.assertEqual(protect_counts([("65+", 1), ("Adult", 9), ("Youth", 8)]),
                         [("65+", "< 5"), ("Adult", 9), ("Youth", "suppressed")])

    def test_second_group_is_never_labelled_as_small(self):
        shown = dict(protect_counts([("Woman", 12), ("Man", 30), ("Other", 1)]))
        self.assertEqual(shown, {"Woman": "suppressed", "Man": 30, "Other": "< 5"})

    def test_hidden_groups_together_are_never_small(self):
        """Two hidden groups of one and two would leave a remainder of three."""
        hidden = cells_to_hide([("a", 1, True), ("b", 2, True), ("c", 20, False), ("d", 30, False)])
        self.assertEqual(hidden, {"a", "b", "c"})

    def test_shares_give_only_a_limit_near_either_end(self):
        self.assertEqual(protect_share(1, 16), ("< 5", "< 32%"))
        self.assertEqual(protect_share(15, 16), ("> 11", "> 68%"))
        self.assertEqual(protect_share(8, 16), ("8", "50.0%"))
        self.assertEqual(protect_share(0, 16), ("0", "0.0%"))
        self.assertEqual(protect_share(0, 0), ("0", "—"))


@override_settings(FIELD_ENCRYPTION_KEY=Fernet.generate_key().decode())
class ReportFiguresTest(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.addCleanup(setattr, enc_module, "_fernet", None)
        self.program = Program.objects.create(name="Counselling")
        self.other = Program.objects.create(name="Housing")
        self.manager = User.objects.create_user(
            username="manager", password="x", display_name="Manager")
        UserProgramRole.objects.create(
            user=self.manager, program=self.program, role="program_manager")
        self.phq = MetricDefinition.objects.create(
            name="PHQ-9", category="mental_health", min_value=0, max_value=27,
            higher_is_better=False)
        self.job = MetricDefinition.objects.create(
            name="Job Placement", category="employment", metric_type="achievement",
            achievement_options=["Employed", "Looking"], achievement_success_values=["Employed"])
        self.count = 0

    # --- made-up data ---

    def person(self, start=date(2025, 5, 1), program=None, born="1990-01-01", **episode):
        self.count += 1
        client = ClientFile.objects.create(record_id=f"P-{self.count:03d}")
        client.birth_date = born
        client.save()
        self.enrol(client, start, program, **episode)
        return client

    def enrol(self, client, start, program=None, status="active", **fields):
        episode = ServiceEpisode.objects.create(
            client_file=client, program=program or self.program, status=status, **fields)
        ServiceEpisode.objects.filter(pk=episode.pk).update(
            enrolled_at=at(start), started_at=at(start))
        return episode

    def note(self, client, day=date(2025, 6, 1), program=None, scores=(), **fields):
        note = ProgressNote.objects.create(
            client_file=client, author=self.manager, backdate=at(day),
            author_program=program or self.program, **fields)
        for metric, value in scores:
            section = PlanSection.objects.create(
                client_file=client, name="Plan", program=note.author_program)
            goal = PlanTarget.objects.create(plan_section=section, client_file=client, name="Goal")
            entry = ProgressNoteTarget.objects.create(progress_note=note, plan_target=goal)
            MetricValue.objects.create(
                progress_note_target=entry, metric_def=metric, value=str(value))
        return note

    def session(self, clients, day=date(2025, 6, 2), absent=()):
        group, _ = Group.objects.get_or_create(name="Practice", program=self.program)
        session = GroupSession.objects.create(
            group=group, session_date=day, facilitator=self.manager)
        for client in [*clients, *absent]:
            member, _ = GroupMembership.objects.get_or_create(group=group, client_file=client)
            GroupSessionAttendance.objects.create(
                group_session=session, membership=member, present=client not in absent)

    def period(self, *programs):
        return ServicePeriod(programs or [self.program], START, END)

    # --- who counts ---

    def test_people_are_counted_once_however_many_notes(self):
        client = self.person()
        for day in (1, 8, 15):
            self.note(client, date(2025, 6, day))
        totals = self.period().totals()
        self.assertEqual((totals["served"], totals["contacts"]), (1, 3))

    def test_group_attendance_counts_as_service(self):
        came, stayed_home = self.person(), self.person()
        self.session([came], absent=[stayed_home])
        self.session([came], date(2025, 6, 9))
        totals = self.period().totals()
        self.assertEqual(totals["served"], 1)
        self.assertEqual((totals["sessions"], totals["attendances"]), (2, 2))
        self.assertEqual(totals["average_attendance"], 1.0)

    def test_people_who_finished_still_count(self):
        client = self.person(status="finished", ended_at=at(date(2025, 9, 1)))
        self.note(client)
        totals = self.period().totals()
        self.assertEqual((totals["served"], totals["new"]), (1, 1))

    def test_unanswered_calls_are_not_service(self):
        self.note(self.person(), outcome="no_answer")
        totals = self.period().totals()
        self.assertEqual(
            (totals["served"], totals["contacts"], totals["attempts"]), (0, 0, 1))

    def test_someone_who_comes_back_is_not_new(self):
        client = self.person(date(2023, 1, 1), status="finished", ended_at=at(date(2023, 6, 1)))
        self.enrol(client, date(2025, 5, 1))
        self.person()
        self.assertEqual(self.period().totals()["new"], 1)

    def test_a_program_is_not_credited_with_another_programs_notes(self):
        client = self.person()
        self.enrol(client, date(2025, 5, 1), self.other)
        self.note(client, program=self.other, scores=[(self.phq, 20)])
        self.assertEqual(self.period().totals()["served"], 0)
        self.assertEqual(self.period().answers(), {})
        both = self.period(self.program, self.other).totals()
        self.assertEqual((both["served"], both["contacts"]), (1, 1))

    def test_notes_without_a_program_count_only_when_there_is_no_doubt(self):
        alone, in_two = self.person(), self.person()
        self.enrol(in_two, date(2025, 5, 1), self.other)
        for client in (alone, in_two):
            note = self.note(client)
            ProgressNote.objects.filter(pk=note.pk).update(author_program=None)
        self.assertEqual(self.period().served_ids(), {alone.pk})

    def test_service_date_decides_not_the_day_it_was_typed(self):
        self.note(self.person(), date(2024, 12, 1))
        self.assertEqual(self.period().totals()["served"], 0)

    # --- results ---

    def scored_people(self, number, first, last, **person):
        people = [self.person(**person) for _ in range(number)]
        for client in people:
            # Typed out of order, to show that the service date decides.
            self.note(client, date(2025, 9, 1), scores=[(self.phq, last)])
            self.note(client, date(2025, 6, 1), scores=[(self.phq, first)])
        return people

    def test_a_fall_in_depression_scores_is_shown_as_a_fall(self):
        self.scored_people(6, 14, 7)
        [row] = outcome_rows(self.period().answers())
        self.assertEqual((row["first"], row["latest"], row["change"]), (14, 7, -7))
        self.assertTrue(row["lower_is_better"])
        self.assertNotIn("percent", row)

    def test_results_of_a_small_group_are_hidden_completely(self):
        self.scored_people(3, 14, 7)
        [row] = outcome_rows(self.period().answers())
        self.assertEqual(row["measured"], "< 5")
        for key in ("measured_twice", "first", "latest", "change"):
            self.assertEqual(row[key], "suppressed")

    def test_breakdown_hides_a_second_group(self):
        young = self.scored_people(1, 20, 19)
        middle = self.scored_people(6, 14, 7)
        older = self.scored_people(9, 12, 6)
        groups = {
            name: [p.pk for p in people]
            for name, people in (("young", young), ("middle", middle), ("older", older))
        }
        rows = {r["group"]: r for r in outcome_rows_by_group(self.period().answers(), groups)}
        self.assertEqual(rows["young"]["measured"], "< 5")
        self.assertEqual(rows["middle"]["measured"], "suppressed")
        self.assertEqual(rows["middle"]["latest"], "suppressed")
        self.assertEqual(rows["older"]["latest"], 6)

    def test_worded_results_use_the_latest_answer(self):
        for index in range(12):
            client = self.person()
            self.note(client, date(2025, 6, 1), scores=[(self.job, "Looking")])
            if index < 6:
                self.note(client, date(2025, 9, 1), scores=[(self.job, "Employed")])
        [row] = outcome_rows(self.period().answers())
        self.assertEqual((row["measured"], row["success"], row["percent"]), (12, "6", "50.0%"))

    # --- whole reports ---

    def template(self, *metrics):
        partner = Partner.objects.create(name="Funder")
        partner.programs.set([self.program, self.other])
        template = ReportTemplate.objects.create(partner=partner, name="Annual")
        for metric, kind, goal in metrics:
            ReportMetric.objects.create(
                report_template=template, metric_definition=metric,
                aggregation=kind, threshold_value=goal)
        return template

    def test_standard_report_counts_a_person_in_two_programs_once(self):
        for _ in range(6):
            client = self.person()
            self.enrol(client, date(2025, 5, 1), self.other)
            self.note(client)
            self.note(client, program=self.other)
        # Only one of the two programs holds groups.
        self.session([client])
        report, exact = collect_report(self.template(), START, END, "2025", self.manager)
        self.assertEqual([p["service"]["served"] for p in report["programs"]], [6, 6])
        self.assertEqual((report["totals"]["served"], exact), (6, 6))
        text = "\n".join(str(row) for row in report_csv_rows(report))
        self.assertIn("they do not show that the program caused it", text)

    def test_total_does_not_reveal_a_figure_hidden_for_one_program(self):
        for _ in range(9):
            self.note(self.person())
        self.note(self.person(program=self.other), program=self.other)
        report, _exact = collect_report(self.template(), START, END, "2025", self.manager)
        self.assertEqual(report["totals"]["served"], "suppressed")
        self.assertEqual(report["totals"]["contacts"], "suppressed")

    def test_confidential_program_is_never_broken_down(self):
        self.program.is_confidential = True
        self.program.save()
        self.scored_people(12, 14, 7)
        template = self.template((self.phq, "average", None))
        DemographicBreakdown.objects.create(
            report_template=template, label="Age", source_type="age",
            bins_json=[{"min": 0, "max": 99, "label": "All ages"}])
        report, _exact = collect_report(template, START, END, "2025", self.manager)
        part = next(p for p in report["programs"] if p["program_name"] == "Counselling")
        self.assertEqual(part["breakdowns"], [])
        self.assertTrue(part["breakdowns_withheld"])
        self.assertEqual(part["metric_table"]["groups"], ["Everyone"])

    def test_target_on_a_measure_where_lower_is_better(self):
        self.scored_people(6, 14, 7)
        self.scored_people(6, 14, 12)
        metric = (self.phq, "threshold_percentage", Decimal("9"))
        template = self.template(metric, (self.job, "percentage", None))
        table = metric_table(
            self.period(), template, list(template.report_metrics.all()))
        [row] = table["rows"]  # nobody has a job result, so it is left out
        self.assertEqual(row["label"], "PHQ-9 (%, 9 or lower)")
        self.assertEqual(row["cells"][0]["value"], "50.0%")

    def test_charts_leave_out_hidden_figures(self):
        if not is_chart_available():
            self.skipTest("matplotlib is not installed")
        shown = {"value": -7.3, "number": -7.3, "n": 9}
        hidden = {"value": "suppressed", "number": None, "n": "< 5"}
        table = {"groups": ["Everyone", "a", "b"], "rows": [
            {"label": "x", "percent": False, "cells": [shown, shown, hidden]},
            {"label": "y", "percent": False, "cells": [shown, hidden, hidden]},
        ]}
        self.assertEqual([c["label"] for c in generate_metric_charts(table)], ["x"])

    def build(self, user=None, totals_only=False, metrics=None, **extra):
        form = MetricExportForm({
            "program": self.program.pk, "period": "2025", "format": "csv",
            "metrics": [self.phq.pk] if metrics is None else metrics,
            "recipient": "Board", "recipient_reason": "Test", **extra,
        }, user=user or self.manager)
        self.assertTrue(form.is_valid(), form.errors)
        return collect(form, [self.program], user or self.manager, totals_only)

    def test_build_a_report_leaves_out_people_the_manager_is_blocked_from(self):
        people = self.scored_people(6, 14, 7)
        ClientAccessBlock.objects.create(
            client_file=people[0], user=self.manager, reason="Relative",
            created_by=self.manager)
        report = self.build()
        ids = {row["record_id"] for row in report["rows"]}
        self.assertEqual(ids, {p.record_id for p in people[1:]})
        self.assertIn(people[1].record_id, to_csv(report))

    def test_build_a_report_totals_only_has_no_rows(self):
        people = self.scored_people(6, 14, 7)
        text = to_csv(self.build(totals_only=True))
        self.assertNotIn(people[0].record_id, text)
        self.assertNotIn("Client Record ID", text)

    def test_attendance_only_program_can_build_a_report(self):
        people = [self.person(born="2012-01-01") for _ in range(6)]
        self.session(people)
        report = self.build(metrics=[], group_by="age_range")
        self.assertEqual(report["service"]["served"], 6)
        self.assertEqual(report["exact_people"], 6)
        [table] = report["people"]
        self.assertEqual([(r["label"], r["count"]) for r in table["rows"]], [("0-17", 6)])
        self.assertEqual((report["outcomes"], report["rows"]), ([], []))
