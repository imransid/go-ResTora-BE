# sync/serializers.py
"""DRF serializers — validate the incoming sync batch shape.

A serializer in DRF is roughly: a schema + validator + transformer. Given
some incoming JSON, it tells you whether the data is valid and gives you
back a cleaned Python dict to act on.
"""
from rest_framework import serializers


class OrderItemPayloadSerializer(serializers.Serializer):
    foodId = serializers.CharField(max_length=64)
    foodName = serializers.CharField(max_length=200)
    unitPrice = serializers.DecimalField(max_digits=10, decimal_places=2)
    quantity = serializers.IntegerField(min_value=1)
    lineTotal = serializers.DecimalField(max_digits=12, decimal_places=2)
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    modifiers = serializers.ListField(child=serializers.DictField(), default=list)


class OrderPaymentPayloadSerializer(serializers.Serializer):
    method = serializers.CharField(max_length=20)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    reference = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    at = serializers.DateTimeField()


class OrderPayloadSerializer(serializers.Serializer):
    """The shape the POS sends in `item.payload` for an order."""
    id = serializers.CharField(max_length=64)  # POS local ID
    status = serializers.CharField(max_length=20)
    currency = serializers.CharField(max_length=8)
    orderType = serializers.CharField(max_length=20, default="DINE_IN")
    tableNumber = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    subtotal = serializers.DecimalField(max_digits=12, decimal_places=2)
    discount = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)
    charge = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)
    tip = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)
    appServiceCharge = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)
    appServiceChargeLabel = serializers.CharField(max_length=80, default="Service charge")
    totalAmount = serializers.DecimalField(max_digits=12, decimal_places=2)
    paidAmount = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)
    dueAmount = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)

    notes = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    items = OrderItemPayloadSerializer(many=True)
    payments = OrderPaymentPayloadSerializer(many=True, default=list)
    createdAt = serializers.DateTimeField()
    updatedAt = serializers.DateTimeField()


class SyncBatchItemSerializer(serializers.Serializer):
    """One item in the `items` array of the batch."""
    id = serializers.IntegerField()  # POS outbox row id
    entity = serializers.ChoiceField(choices=["order"])  # extend later
    entity_id = serializers.CharField(max_length=64)
    operation = serializers.ChoiceField(choices=["create", "update", "delete"])
    payload = serializers.JSONField()
    created_at = serializers.DateTimeField()


class SyncBatchSerializer(serializers.Serializer):
    items = serializers.ListField(
        child=SyncBatchItemSerializer(),
        max_length=500,           # protect the server from oversized batches
        allow_empty=False,
    )