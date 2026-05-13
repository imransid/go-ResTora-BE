import uuid
from django.db import models
from tenants.models import Terminal


class Order(models.Model):
    """An order received from a POS terminal.

    The (terminal, entity_id) pair is unique — that's our idempotency key.
    When a POS terminal retries the same order (e.g. after a network drop),
    update_or_create on this pair makes the retry safe.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    terminal = models.ForeignKey(
        Terminal, on_delete=models.PROTECT, related_name="orders",
    )
    # The POS-side local ID. Together with `terminal` this is the unique key.
    entity_id = models.CharField(max_length=64)

    status = models.CharField(max_length=20)
    currency = models.CharField(max_length=8)
    order_type = models.CharField(max_length=20, default="DINE_IN")
    table_number = models.CharField(max_length=40, blank=True, null=True)

    subtotal = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    charge = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tip = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    app_service_charge = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    app_service_charge_label = models.CharField(max_length=80, default="Service charge")
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    due_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    notes = models.TextField(blank=True, null=True)

    # The raw POS payload. JSONB column on Postgres — queryable, indexable.
    # Keeps the original even when our model evolves. Worth its weight.
    raw_payload = models.JSONField()

    # POS-side timestamps, NOT server-side — preserves the actual time the
    # cashier rang it up, even if it synced hours later from offline mode.
    pos_created_at = models.DateTimeField()
    pos_updated_at = models.DateTimeField()

    # When this row arrived on the server.
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["terminal", "entity_id"], name="unique_terminal_entity",
            ),
        ]
        indexes = [
            models.Index(fields=["terminal", "-pos_created_at"]),
            models.Index(fields=["status"]),
            models.Index(fields=["-synced_at"]),
        ]

    def __str__(self):
        return f"Order {self.entity_id} ({self.terminal.restaurant.name})"


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    food_id = models.CharField(max_length=64)
    food_name = models.CharField(max_length=200)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    quantity = models.PositiveIntegerField()
    line_total = models.DecimalField(max_digits=12, decimal_places=2)
    notes = models.TextField(blank=True, null=True)
    modifiers = models.JSONField(default=list)


class OrderPayment(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="payments")
    method = models.CharField(max_length=20)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reference = models.CharField(max_length=100, blank=True, null=True)
    at = models.DateTimeField()


class SyncLog(models.Model):
    """Append-only log of every sync attempt. Lets you answer 'did this
    order ever arrive?' in admin without spelunking through code."""
    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE)
    outbox_id = models.IntegerField()  # the POS-side outbox row id
    entity = models.CharField(max_length=30)
    entity_id = models.CharField(max_length=64)
    operation = models.CharField(max_length=20)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["terminal", "-received_at"]),
            models.Index(fields=["entity", "entity_id"]),
        ]