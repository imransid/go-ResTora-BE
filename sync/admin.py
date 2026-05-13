# sync/admin.py
from django.contrib import admin
from .models import Order, OrderItem, OrderPayment, SyncLog


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ("food_id", "food_name", "unit_price", "quantity", "line_total")


class OrderPaymentInline(admin.TabularInline):
    model = OrderPayment
    extra = 0
    readonly_fields = ("method", "amount", "reference", "at")


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        "entity_id", "terminal", "status", "total_amount",
        "pos_created_at", "synced_at",
    )
    list_filter = ("status", "terminal__restaurant", "order_type")
    search_fields = ("entity_id", "terminal__name", "terminal__restaurant__name")
    readonly_fields = (
        "id", "terminal", "entity_id", "raw_payload",
        "pos_created_at", "pos_updated_at", "synced_at",
    )
    inlines = [OrderItemInline, OrderPaymentInline]
    date_hierarchy = "pos_created_at"  # gives you that nice date drill-down


@admin.register(SyncLog)
class SyncLogAdmin(admin.ModelAdmin):
    list_display = ("received_at", "terminal", "operation", "entity", "entity_id", "outbox_id")
    list_filter = ("operation", "entity", "terminal__restaurant")
    search_fields = ("entity_id", "terminal__name")
    date_hierarchy = "received_at"