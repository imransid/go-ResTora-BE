# sync/tests.py
"""End-to-end tests for the sync API + lock contract.

Three layers we care about:
  1. Auth — TerminalTokenAuthentication maps bearer token → Terminal
  2. Permission — IsAuthenticated blocks anonymous
  3. View body — handles lock check, payload validation, idempotency

A locked terminal is blocked at BOTH the auth layer (find_by_token filters
is_locked=False) AND the view body (belt and suspenders).
"""
import json
from django.test import TestCase, Client
from django.utils import timezone

from tenants.models import Company, Restaurant, Terminal


class SyncBatchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name="Test Co", slug="test-co")
        cls.restaurant = Restaurant.objects.create(
            company=cls.company, name="Main", slug="main"
        )
        cls.terminal, cls.token = Terminal.issue_token(cls.restaurant, "Front")

    def setUp(self):
        self.client = Client()

    def _payload(self, entity_id="ord_test_1"):
        return {
            "items": [
                {
                    "id": 1,
                    "entity": "order",
                    "entity_id": entity_id,
                    "operation": "create",
                    "payload": {
                        "id": entity_id,
                        "status": "PAID",
                        "currency": "BDT",
                        "orderType": "DINE_IN",
                        "subtotal": "350.00",
                        "totalAmount": "352.00",
                        "appServiceCharge": "2",
                        "appServiceChargeLabel": "Service Charge",
                        "paidAmount": "352.00",
                        "dueAmount": "0",
                        "items": [{
                            "foodId": "f1", "foodName": "Burger",
                            "unitPrice": "150", "quantity": 1, "lineTotal": "150",
                        }],
                        "payments": [{
                            "method": "Cash", "amount": "352.00",
                            "at": "2026-05-12T10:30:00Z",
                        }],
                        "createdAt": "2026-05-12T10:25:00Z",
                        "updatedAt": "2026-05-12T10:30:00Z",
                    },
                    "created_at": "2026-05-12T10:30:00Z",
                },
            ],
        }

    def test_rejects_anonymous(self):
        """No bearer token → 401, not a 500 from the view crashing on AnonymousUser."""
        r = self.client.post(
            "/api/sync/batch", data=json.dumps(self._payload()),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 401)

    def test_rejects_bad_token(self):
        r = self.client.post(
            "/api/sync/batch", data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer gor_garbage",
        )
        self.assertEqual(r.status_code, 401)

    def test_accepts_valid_token(self):
        r = self.client.post(
            "/api/sync/batch", data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {self.token}",
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["syncedIds"], [1])
        self.assertEqual(body["rejected"], [])

    def test_idempotent(self):
        """Replaying same item is safe — upsert by entity_id."""
        for _ in range(3):
            self.client.post(
                "/api/sync/batch", data=json.dumps(self._payload()),
                content_type="application/json",
                HTTP_AUTHORIZATION=f"Bearer {self.token}",
            )
        from sync.models import Order
        self.assertEqual(
            Order.objects.filter(terminal=self.terminal, entity_id="ord_test_1").count(),
            1,
        )

    # ─── Lock paths ─────────────────────────────────────────────────

    def test_locked_terminal_blocked_at_auth(self):
        """A locked terminal can't even authenticate — find_by_token excludes it
        from results, so request.user becomes AnonymousUser and IsAuthenticated 401s."""
        self.terminal.is_locked = True
        self.terminal.locked_at = timezone.now()
        self.terminal.locked_reason = "Test lock"
        self.terminal.save()
        r = self.client.post(
            "/api/sync/batch", data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {self.token}",
        )
        self.assertEqual(r.status_code, 401)

    def test_status_endpoint_when_not_locked(self):
        r = self.client.get(
            "/api/terminal/status/",
            HTTP_AUTHORIZATION=f"Bearer {self.token}",
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["locked"], False)
        self.assertEqual(body["company"], "Test Co")
        self.assertEqual(body["restaurant"], "Main")
        self.assertEqual(body["terminal"], "Front")

    def test_status_endpoint_blocks_locked(self):
        """When locked, /api/terminal/status/ 401s via the auth filter —
        which the POS treats as a kill signal exactly the same as locked:true."""
        self.terminal.is_locked = True
        self.terminal.locked_at = timezone.now()
        self.terminal.locked_reason = "Subscription expired"
        self.terminal.save()
        r = self.client.get(
            "/api/terminal/status/",
            HTTP_AUTHORIZATION=f"Bearer {self.token}",
        )
        self.assertEqual(r.status_code, 401)

    def test_unlock_restores_access(self):
        """Locking, then unlocking, restores normal sync."""
        self.terminal.is_locked = True
        self.terminal.save()
        # Locked → 401
        r1 = self.client.post(
            "/api/sync/batch", data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {self.token}",
        )
        self.assertEqual(r1.status_code, 401)
        # Unlock
        self.terminal.is_locked = False
        self.terminal.locked_at = None
        self.terminal.locked_reason = ""
        self.terminal.save()
        # Should work again
        r2 = self.client.post(
            "/api/sync/batch", data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {self.token}",
        )
        self.assertEqual(r2.status_code, 200)
