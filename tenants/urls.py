# tenants/urls.py
from django.urls import path
from . import admin_views, api_views

app_name = "tenants"

urlpatterns = [
    # Staff HTML pages — gated by @staff_member_required which redirects to
    # /admin/login/. Put under /staff/ instead of /admin/ to avoid collision
    # with Django admin's URL prefix (Django admin claims /admin/* and 404s
    # any sub-path it doesn't recognize).
    path("staff/tokens/issue/", admin_views.issue_token, name="issue_token"),
    path("staff/tokens/issued/", admin_views.issue_token_shown, name="issue_token_shown"),
    path("staff/terminals/", admin_views.terminals_list, name="terminals_list"),
    path("staff/terminals/<uuid:terminal_id>/lock/", admin_views.lock_terminal, name="lock_terminal"),
    path("staff/terminals/<uuid:terminal_id>/unlock/", admin_views.unlock_terminal, name="unlock_terminal"),

    # API for the POS desktop app — checked on every boot.
    path("api/terminal/status/", api_views.TerminalStatusView.as_view(), name="terminal_status"),
]