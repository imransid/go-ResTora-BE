# tenants/admin.py
from django.contrib import admin
from django.contrib import messages
from .models import Restaurant, Terminal


@admin.register(Restaurant)
class RestaurantAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active", "created_at")
    search_fields = ("name", "slug")
    list_filter = ("is_active",)
    prepopulated_fields = {"slug": ("name",)}  # auto-fills slug as you type the name


@admin.register(Terminal)
class TerminalAdmin(admin.ModelAdmin):
    list_display = ("name", "restaurant", "token_prefix", "is_active", "last_seen_at")
    search_fields = ("name", "restaurant__name", "token_prefix")
    list_filter = ("is_active", "restaurant")
    readonly_fields = ("token_hash", "token_prefix", "last_seen_at", "created_at")
    actions = ["issue_new_token"]

    def issue_new_token(self, request, queryset):
        """Bulk action: lets admin generate a token for selected terminals.
        Shows the plaintext token in a one-time flash message. After that,
        the plaintext is gone forever — the admin must save it somewhere."""
        if queryset.count() != 1:
            self.message_user(request, "Select exactly one terminal.", level=messages.ERROR)
            return
        terminal = queryset.first()
        # Re-issue: rotate to a new token. The old one stops working immediately.
        _, plaintext = Terminal.issue_token(terminal.restaurant, terminal.name)
        terminal.delete()  # delete the old row; new one was just created
        self.message_user(
            request,
            f"New token (copy now, won't be shown again): {plaintext}",
            level=messages.SUCCESS,
        )

    issue_new_token.short_description = "Rotate token for selected terminal"