"""Adding many people to a group from a pasted list."""
from datetime import date

from cryptography.fernet import Fernet
from django.test import SimpleTestCase, TestCase, override_settings

import konote.encryption as enc_module
from apps.auth_app.constants import ROLE_EXECUTIVE, ROLE_RECEPTIONIST, ROLE_STAFF
from apps.auth_app.models import User
from apps.clients.models import ClientAccessBlock, ClientFile, ClientProgramEnrolment
from apps.groups.models import Group, GroupMembership
from apps.groups.name_list import parse_names
from apps.programs.models import Program, UserProgramRole


class ParseNamesTest(SimpleTestCase):
    def _names(self, text, **kw):
        return [(r.first_name, r.last_name) for r in parse_names(text, **kw)]

    def test_spreadsheet_columns_plain_names_and_commas(self):
        text = "Maya\tChen\nOmar El Amrani\nLéa, Roy\n\n  Sam   Okafor  \n"
        self.assertEqual(self._names(text), [
            ("Maya", "Chen"), ("Omar El", "Amrani"), ("Léa", "Roy"), ("Sam", "Okafor")])

    def test_last_name_first(self):
        self.assertEqual(
            self._names("Chen, Maya\nRoy Léa", last_name_first=True),
            [("Maya", "Chen"), ("Léa", "Roy")])

    def test_header_row_is_skipped(self):
        self.assertEqual(self._names("First name\tLast name\nMaya\tChen"), [("Maya", "Chen")])
        self.assertEqual(self._names("Prénom;Nom\nMaya;Chen"), [("Maya", "Chen")])

    def test_birth_dates(self):
        rows = parse_names("Maya\tChen\t2014-03-27\nSam\tRoy\t03/04/2014\nLea\tKim\t2999-01-01")
        self.assertEqual(rows[0].birth_date, date(2014, 3, 27))
        self.assertIn("2014-03-27", rows[1].problem)
        self.assertIn("future", rows[2].problem)

    def test_one_name_is_not_enough(self):
        rows = parse_names("Cher\nMaya\tMarie\tChen")
        self.assertTrue(all(r.problem for r in rows))
        self.assertEqual([r.number for r in rows], [1, 2])


@override_settings(FIELD_ENCRYPTION_KEY=Fernet.generate_key().decode())
class PasteNamesTest(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.addCleanup(setattr, enc_module, "_fernet", None)
        self.program = Program.objects.create(name="House league", service_model="group")
        self.coach = self._user("coach", ROLE_STAFF)
        self.group = Group.objects.create(name="Hawks", group_type="group", program=self.program)
        self.url = f"/groups/{self.group.pk}/member/paste/"
        self.client.force_login(self.coach)

    def _user(self, name, role, program=None):
        user = User.objects.create_user(username=name, password="x")
        UserProgramRole.objects.create(user=user, program=program or self.program, role=role)
        return user

    def _person(self, first, last, program=None):
        person = ClientFile(status="active")
        person.first_name, person.last_name = first, last
        person.save()
        ClientProgramEnrolment.objects.create(
            client_file=person, program=program or self.program, status="active")
        return person

    def _post(self, names, confirm=True, **extra):
        data = {"names": names, "order": "first", **extra}
        if confirm:
            data["confirm"] = "1"
        return self.client.post(self.url, data)

    def test_checking_adds_nothing(self):
        resp = self._post("Maya Chen\nSam Roy", confirm=False)
        self.assertContains(resp, "Add 2 people")
        self.assertFalse(ClientFile.objects.exists())

    def test_confirming_creates_files_enrolments_and_members(self):
        self.assertRedirects(self._post("Maya\tChen\t2014-03-27\nSam\tRoy"), f"/groups/{self.group.pk}/")
        self.assertEqual(GroupMembership.objects.filter(group=self.group, status="active").count(), 2)
        self.assertEqual(ClientProgramEnrolment.objects.filter(program=self.program).count(), 2)
        maya = [c for c in ClientFile.objects.all() if c.first_name == "Maya"][0]
        self.assertEqual(str(maya.birth_date), "2014-03-27")
        self.assertContains(self.client.get(f"/groups/{self.group.pk}/session/"), "Maya")

    def test_people_on_file_are_reused_and_pasting_twice_changes_nothing(self):
        maya = self._person("Maya", "Chen")
        self._post("maya chen\nSam Roy")
        self._post("Maya Chen\nSam Roy\nSam Roy")
        self.assertEqual(ClientFile.objects.count(), 2)
        self.assertEqual(GroupMembership.objects.filter(group=self.group).count(), 2)
        self.assertTrue(GroupMembership.objects.filter(client_file=maya).exists())

    def test_someone_who_left_can_come_back(self):
        maya = self._person("Maya", "Chen")
        GroupMembership.objects.create(group=self.group, client_file=maya, status="inactive")
        self._post("Maya Chen")
        self.assertTrue(GroupMembership.objects.filter(client_file=maya, status="active").exists())

    def test_one_wrong_line_stops_everything(self):
        resp = self._post("Maya Chen\nCher")
        self.assertContains(resp, "1 line needs a correction")
        self.assertFalse(ClientFile.objects.exists())

    def test_two_people_with_the_same_name(self):
        self._person("Maya", "Chen")
        self._person("Maya", "Chen")
        self.assertContains(self._post("Maya Chen"), "More than one person")

    def test_says_nothing_about_people_the_coach_cannot_see(self):
        other = Program.objects.create(name="Other")
        hidden = self._person("Maya", "Chen", program=other)
        blocked = self._person("Sam", "Roy")
        ClientAccessBlock.objects.create(
            user=self.coach, client_file=blocked, reason="x", created_by=self.coach)
        resp = self._post("Maya Chen\nSam Roy", confirm=False)
        self.assertNotContains(resp, "Already on file")
        self._post("Maya Chen\nSam Roy")
        self.assertFalse(GroupMembership.objects.filter(client_file__in=[hidden, blocked]).exists())

    def test_a_confidential_file_is_not_opened_to_the_group(self):
        secret = Program.objects.create(name="Secret", is_confidential=True)
        UserProgramRole.objects.create(user=self.coach, program=secret, role=ROLE_STAFF)
        person = self._person("Maya", "Chen", program=secret)
        self._post("Maya Chen")
        self.assertFalse(ClientProgramEnrolment.objects.filter(
            client_file=person, program=self.program).exists())

    def test_too_many_lines(self):
        self.assertContains(
            self._post("\n".join(f"A{i} B" for i in range(201))), "Add up to 200 people")

    def test_who_may_use_it(self):
        outsider_program = Program.objects.create(name="Elsewhere")
        for user in (
            self._user("desk", ROLE_RECEPTIONIST),
            self._user("boss", ROLE_EXECUTIVE),
            self._user("outsider", ROLE_STAFF, outsider_program),
        ):
            self.client.force_login(user)
            self.assertIn(self._post("Maya Chen").status_code, (302, 403), user.username)
            self.assertFalse(ClientFile.objects.exists(), user.username)
