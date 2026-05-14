# tenants/admin.py
from django.contrib import admin
from django.contrib import messages
from django.utils import timezone
from django.utils.html import format_html
from django.urls import reverse

from .models import Company, Restaurant, Terminal


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active", "created_at")
    search_fields = ("name", "slug")
    list_filter = ("is_active",)
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Restaurant)
class RestaurantAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "slug", "is_active", "created_at")
    list_select_related = ("company",)
    search_fields = ("name", "slug", "company__name")
    list_filter = ("is_active", "company")
    prepopulated_fields = {"slug": ("name",)}
    autocomplete_fields = ("company",)


@admin.register(Terminal)
class TerminalAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "restaurant",
        "token_prefix",
        "status_badge",
        "last_seen_at",
    )
    list_select_related = ("restaurant__company",)
    search_fields = ("name", "restaurant__name", "token_prefix")
    list_filter = ("is_active", "is_locked", "restaurant")
    readonly_fields = (
        "token_hash",
        "token_prefix",
        "last_seen_at",
        "created_at",
        "locked_at",
    )
    actions = ["lock_terminals", "unlock_terminals", "open_issue_token_page"]
    autocomplete_fields = ("restaurant",)

    def status_badge(self, obj):
        """Coloured status label in the list view."""
        if obj.is_locked:
            return format_html(
                '<span style="color: #b91c1c; font-weight: 600;">🔒 LOCKED</span>'
            )
        if not obj.is_active:
            return format_html('<span style="color: #6b7280;">Inactive</span>')
        return format_html('<span style="color: #047857;">● Active</span>')
    status_badge.short_description = "Status"

    def lock_terminals(self, request, queryset):
        """Bulk-lock. The POS will self-wipe on next sync/boot."""
        n = queryset.update(
            is_locked=True,
            locked_at=timezone.now(),
            locked_reason="Locked from Django admin",
        )
        self.message_user(
            request,
            f"Locked {n} terminal(s). They will self-wipe on next sync or boot.",
            level=messages.WARNING,
        )
    lock_terminals.short_description = "🔒 Lock selected (full app shutdown)"

    def unlock_terminals(self, request, queryset):
        """Reverse a lock. Note: if the POS already self-wiped, unlocking
        doesn't restore lost data — the wipe is irreversible."""
        n = queryset.update(is_locked=False, locked_at=None, locked_reason="")
        self.message_user(
            request,
            f"Unlocked {n} terminal(s). Already-wiped data does not return.",
            level=messages.SUCCESS,
        )
    unlock_terminals.short_description = "🔓 Unlock selected"

    def open_issue_token_page(self, request, queryset):
        """Convenience: send admin to the friendlier issue-token page."""
        return self.message_user(
            request,
            format_html(
                'Use the dedicated page to issue tokens: '
                '<a href="{}">/staff/tokens/issue/</a>',
                reverse("tenants:issue_token"),
            ),
        )
    open_issue_token_page.short_description = "→ Open token issuance page"
