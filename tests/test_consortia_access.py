"""Access rules for the consortium dashboard, data API and CSV export.

- Agencies with no active membership in a consortium get 404.
- Regular members see only their own agency's published data.
- Consortium leads see the network-wide rollup.
"""
import json
from datetime import date

from cryptography.fernet import Fernet
from django.test import Client, TestCase, override_settings

import konote.encryption as enc_module
from apps.auth_app.models import User
from apps.consortia.models import ConsortiumMembership, PublishedReport
from apps.tenants.models import Consortium, ConsortiumRollup

TEST_KEY = Fernet.generate_key().decode()

NETWORK_DATA = {
    "service_stats": {"total_sessions": 999},
    "demographics": {"age": [{"label": "NETWORK-ONLY", "count": 50}]},
}
OWN_DATA = {
    "service_stats": {"total_sessions": 12},
    "demographics": {"age": [{"label": "OWN-AGENCY", "count": 7}]},
}


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class ConsortiumAccessTest(TestCase):
    def setUp(self):
        enc_module._fernet = None
        self.client = Client()
        self.user = User.objects.create_user(username="staff", password="testpass123")
        self.client.login(username="staff", password="testpass123")
        self.consortium = Consortium.objects.create(name="Test Network")
        ConsortiumRollup.objects.create(
            consortium=self.consortium,
            period_start=date(2026, 1, 1),
            period_end=date(2026, 3, 31),
            agency_count=4,
            participant_count=321,
            data_json=NETWORK_DATA,
        )

    def tearDown(self):
        enc_module._fernet = None

    def _urls(self):
        pk = self.consortium.pk
        return [
            f"/consortia/{pk}/dashboard/",
            f"/consortia/{pk}/dashboard/data/",
            f"/consortia/{pk}/dashboard/export/csv/",
        ]

    def _member(self, lead=False):
        membership = ConsortiumMembership.objects.create(
            consortium_id=self.consortium.pk, is_active=True, is_consortium_lead=lead,
        )
        PublishedReport.objects.create(
            membership=membership,
            title="Q1",
            period_start=date(2026, 1, 1),
            period_end=date(2026, 3, 31),
            data_json=OWN_DATA,
        )
        return membership

    def test_non_member_gets_404_everywhere(self):
        for url in self._urls():
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_inactive_member_gets_404(self):
        ConsortiumMembership.objects.create(consortium_id=self.consortium.pk, is_active=False)
        for url in self._urls():
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_regular_member_sees_only_own_data(self):
        self._member(lead=False)
        page, data, csv_resp = (self.client.get(u) for u in self._urls())
        for resp in (page, data, csv_resp):
            self.assertEqual(resp.status_code, 200)
            body = resp.content.decode()
            self.assertIn("OWN-AGENCY", body)
            self.assertNotIn("NETWORK-ONLY", body)
        self.assertNotContains(page, "321")

    def test_regular_member_without_report_sees_no_network_data(self):
        ConsortiumMembership.objects.create(consortium_id=self.consortium.pk, is_active=True)
        resp = self.client.get(self._urls()[1])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(json.loads(resp.content), {})

    def test_lead_sees_network_data(self):
        self._member(lead=True)
        page, data, csv_resp = (self.client.get(u) for u in self._urls())
        for resp in (page, data, csv_resp):
            self.assertEqual(resp.status_code, 200)
            self.assertIn("NETWORK-ONLY", resp.content.decode())
        self.assertContains(page, "321")

    def test_chart_data_is_escaped_in_page(self):
        self._member(lead=True)
        ConsortiumRollup.objects.filter(consortium=self.consortium).update(
            data_json={"demographics": {"age": [{"label": "</script><b>x", "count": 1}]}},
        )
        page = self.client.get(self._urls()[0])
        self.assertNotContains(page, "</script><b>x")
