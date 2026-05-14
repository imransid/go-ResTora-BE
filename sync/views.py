# sync/views.py
"""The /api/sync/batch endpoint.

Design:
- Each item gets its own transaction so a single bad row doesn't roll back
  the whole batch.
- Upsert by (terminal, entity_id). Retries are safe.
- Validation failures go in `rejected`. Server errors do too — never crash
  the whole batch over one bad row.
- The terminal's `last_seen_at` is updated as a side effect — cheap, useful
  for ops dashboards ("which terminals are offline?").
"""
import logging

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers as drf_serializers
from rest_framework import status as http_status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

# drf-spectacular adds OpenAPI annotations to your views. The schema generator
# reads these decorators to produce accurate Swagger UI docs.
from drf_spectacular.utils import (
    extend_schema,
    inline_serializer,
    OpenApiExample,
    OpenApiResponse,
)

from accounts.authentication import TerminalTokenAuthentication

from .models import Order, OrderItem, OrderPayment, SyncLog
from .serializers import OrderPayloadSerializer, SyncBatchSerializer

logger = logging.getLogger(__name__)


class SyncBatchView(APIView):
    authentication_classes = [TerminalTokenAuthentication]
    # IsAuthenticated rejects requests where request.user is AnonymousUser —
    # i.e. when no valid bearer token was provided. Without this permission,
    # DRF runs the view even on unauthenticated requests and request.user is
    # AnonymousUser, which then crashes the Terminal foreign-key lookup.
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=SyncBatchSerializer,
        tags=["sync"],
        summary="Push a batch of POS mutations",
        description=(
            "Receives a batch of mutations from a single POS terminal — "
            "typically orders that were created locally and now need to be "
            "synced to the server.\n\n"
            "**Idempotency.** Each item is upserted by (terminal, entity_id), "
            "so retrying after a network drop is safe — no duplicate orders.\n\n"
            "**Partial failure.** A bad item is rejected individually. The "
            "rest of the batch still succeeds. The POS uses `syncedIds` and "
            "`rejected` to decide what to retry vs. give up on."
        ),
        responses={
            200: OpenApiResponse(
                response=inline_serializer(
                    name="SyncBatchResponse",
                    fields={
                        "syncedIds": drf_serializers.ListField(
                            child=drf_serializers.IntegerField(),
                            help_text="Outbox IDs the server accepted.",
                        ),
                        "rejected": drf_serializers.ListField(
                            child=inline_serializer(
                                name="SyncRejection",
                                fields={
                                    "id": drf_serializers.IntegerField(),
                                    "reason": drf_serializers.CharField(),
                                },
                            ),
                            help_text=(
                                "Outbox IDs the server refused, with a reason. "
                                "The POS should NOT retry these — bad data, "
                                "not a transient failure."
                            ),
                        ),
                    },
                ),
                description="Batch processed. Some items may be rejected; see body.",
            ),
            400: OpenApiResponse(description="Malformed batch envelope"),
            401: OpenApiResponse(description="Missing or invalid bearer token"),
            413: OpenApiResponse(description="Batch too large (>500 items)"),
        },
        examples=[
            OpenApiExample(
                "Single order with two items",
                value={
                    "items": [
                        {
                            "id": 42,
                            "entity": "order",
                            "entity_id": "ord_lqz9j1_a3f",
                            "operation": "create",
                            "payload": {
                                "id": "ord_lqz9j1_a3f",
                                "status": "PAID",
                                "currency": "BDT",
                                "orderType": "DINE_IN",
                                "tableNumber": "5",
                                "subtotal": "350.00",
                                "totalAmount": "352.00",
                                "appServiceCharge": "2",
                                "appServiceChargeLabel": "Service Charge",
                                "paidAmount": "352.00",
                                "dueAmount": "0",
                                "items": [
                                    {
                                        "foodId": "f1",
                                        "foodName": "Demo Burger",
                                        "unitPrice": "150",
                                        "quantity": 1,
                                        "lineTotal": "150",
                                    },
                                    {
                                        "foodId": "f2",
                                        "foodName": "Mojito",
                                        "unitPrice": "100",
                                        "quantity": 2,
                                        "lineTotal": "200",
                                    },
                                ],
                                "payments": [
                                    {
                                        "method": "Cash",
                                        "amount": "352.00",
                                        "at": "2026-05-12T10:30:00Z",
                                    },
                                ],
                                "createdAt": "2026-05-12T10:25:00Z",
                                "updatedAt": "2026-05-12T10:30:00Z",
                            },
                            "created_at": "2026-05-12T10:30:00Z",
                        },
                    ],
                },
                request_only=True,
            ),
            OpenApiExample(
                "All succeeded",
                value={"syncedIds": [42, 43, 44], "rejected": []},
                response_only=True,
                status_codes=["200"],
            ),
            OpenApiExample(
                "Partial failure",
                value={
                    "syncedIds": [42, 44],
                    "rejected": [
                        {"id": 43, "reason": "invalid payload: items field is required."},
                    ],
                },
                response_only=True,
                status_codes=["200"],
            ),
        ],
    )
    def post(self, request):
        batch = SyncBatchSerializer(data=request.data)
        if not batch.is_valid():
            return Response(
                {"detail": "invalid batch", "errors": batch.errors},
                status=http_status.HTTP_400_BAD_REQUEST,
            )

        terminal = request.user  # set by TerminalTokenAuthentication

        # Lock check. If the admin has locked this terminal, refuse the
        # batch with a 403 carrying `locked: true` in the body. The POS
        # treats that exact response as the kill signal: write a lock
        # file, wipe local SQLite, relaunch into the LOCKED screen.
        # Note: find_by_token already filters out is_locked=True at the
        # auth layer, so a locked terminal usually 401s before reaching
        # here. This is a belt-and-suspenders check for the narrow window
        # where the lock flag flips between auth and view-body execution.
        if terminal.is_locked:
            return Response(
                {
                    "locked": True,
                    "reason": terminal.locked_reason or "Locked by admin",
                    "lockedAt": terminal.locked_at.isoformat() if terminal.locked_at else "",
                },
                status=http_status.HTTP_403_FORBIDDEN,
            )

        items = batch.validated_data["items"]

        synced_ids = []
        rejected = []

        for item in items:
            outbox_id = item["id"]
            try:
                with transaction.atomic():
                    self._apply_item(terminal, item)
                synced_ids.append(outbox_id)
            except _ItemRejected as exc:
                rejected.append({"id": outbox_id, "reason": str(exc)})
            except Exception:
                # Unexpected error — log full stack, surface a generic reason
                # to the client so the POS retries with backoff.
                logger.exception("sync apply failed for outbox_id=%s", outbox_id)
                rejected.append({"id": outbox_id, "reason": "internal error"})

        # Side effect: bump last_seen_at so ops dashboards can tell which
        # terminals are alive. update() is one UPDATE statement, no extra TX.
        terminal.__class__.objects.filter(pk=terminal.pk).update(
            last_seen_at=timezone.now()
        )

        return Response({
            "syncedIds": synced_ids,
            "rejected": rejected,
        })

    def _apply_item(self, terminal, item):
        """Apply one batch item. Raises _ItemRejected for validation problems."""
        entity = item["entity"]
        if entity != "order":
            raise _ItemRejected(f"unknown entity: {entity}")

        payload_ser = OrderPayloadSerializer(data=item["payload"])
        if not payload_ser.is_valid():
            raise _ItemRejected(f"invalid payload: {payload_ser.errors}")
        data = payload_ser.validated_data

        order, was_created = Order.objects.update_or_create(
            terminal=terminal,
            entity_id=item["entity_id"],
            defaults={
                "status": data["status"],
                "currency": data["currency"],
                "order_type": data.get("orderType", "DINE_IN"),
                "table_number": data.get("tableNumber") or None,
                "subtotal": data["subtotal"],
                "discount": data.get("discount", 0),
                "charge": data.get("charge", 0),
                "tax": data.get("tax", 0),
                "tip": data.get("tip", 0),
                "app_service_charge": data.get("appServiceCharge", 0),
                "app_service_charge_label": data.get(
                    "appServiceChargeLabel", "Service charge"
                ),
                "total_amount": data["totalAmount"],
                "paid_amount": data.get("paidAmount", 0),
                "due_amount": data.get("dueAmount", 0),
                "notes": data.get("notes") or None,
                "raw_payload": item["payload"],
                "pos_created_at": data["createdAt"],
                "pos_updated_at": data["updatedAt"],
            },
        )

        order.items.all().delete()
        for it in data["items"]:
            OrderItem.objects.create(
                order=order,
                food_id=it["foodId"],
                food_name=it["foodName"],
                unit_price=it["unitPrice"],
                quantity=it["quantity"],
                line_total=it["lineTotal"],
                notes=it.get("notes") or None,
                modifiers=it.get("modifiers", []),
            )

        order.payments.all().delete()
        for p in data.get("payments", []):
            OrderPayment.objects.create(
                order=order,
                method=p["method"],
                amount=p["amount"],
                reference=p.get("reference") or None,
                at=p["at"],
            )

        SyncLog.objects.create(
            terminal=terminal,
            outbox_id=item["id"],
            entity=entity,
            entity_id=item["entity_id"],
            operation=item["operation"],
        )


class _ItemRejected(Exception):
    """Raised inside _apply_item when an item should be rejected (vs. when a
    real server error has occurred). Lets us distinguish 'bad data, tell the
    POS to give up retrying' from 'server problem, tell the POS to retry later'.
    """
    pass