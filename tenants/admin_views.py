# tenants/admin_views.py
"""Admin-only HTML views for token management.

These live OUTSIDE the DRF API because they're for humans browsing in a
browser, not for the POS. They're protected by Django admin login (staff
required). Drop them on routes under /api/tokens/* and link from the
admin index for discoverability.
"""
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib import messages
from django.db import transaction
from django.shortcuts import render, redirect
from django.utils import timezone
from django.utils.text import slugify

from .models import Company, Restaurant, Terminal

from drf_spectacular.utils import extend_schema, OpenApiResponse, inline_serializer
from rest_framework import serializers as drf_serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import TerminalTokenAuthentication


class TerminalStatusView(APIView):
    """The POS hits this on every app boot. If `locked: true` comes back,
    the POS self-wipes its local SQLite and shows the LOCKED login screen.

    Also doubles as a token-validity check — a 401 here means the token
    is no longer valid (revoked, terminal deleted), and the POS should
    treat that the same as locked.
    """
    authentication_classes = [TerminalTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["sync"],
        summary="Check terminal lock status",
        description=(
            "Called by the POS on every app boot. The response tells the "
            "POS whether it's been locked remotely. If locked, the POS "
            "wipes its local database and refuses to operate.\n\n"
            "A 401 response is also a lock signal — the token is no "
            "longer valid (revoked, terminal deleted, company disabled)."
        ),
        responses={
            200: OpenApiResponse(
                response=inline_serializer(
                    name="TerminalStatusResponse",
                    fields={
                        "locked": drf_serializers.BooleanField(),
                        "reason": drf_serializers.CharField(allow_blank=True),
                        "company": drf_serializers.CharField(),
                        "restaurant": drf_serializers.CharField(),
                        "terminal": drf_serializers.CharField(),
                    },
                ),
            ),
            401: OpenApiResponse(description="Token revoked or invalid — POS should self-wipe"),
        },
    )
    def get(self, request):
        t = request.user  # Terminal instance (set by TerminalTokenAuthentication)
        return Response({
            "locked": bool(t.is_locked),
            "reason": t.locked_reason or "",
            "company": t.restaurant.company.name,
            "restaurant": t.restaurant.name,
            "terminal": t.name,
        })

@staff_member_required
def issue_token(request):
    """Render a form (GET) or issue a new token (POST).

    On POST success we redirect to a one-time display page so the token
    isn't sitting in the form's resubmission cache. The token plaintext
    is stashed in session for exactly one render, then dropped.
    """
    if request.method == "POST":
        company_id = (request.POST.get("company_id") or "").strip()
        new_company_name = (request.POST.get("new_company_name") or "").strip()
        restaurant_id = (request.POST.get("restaurant_id") or "").strip()
        new_restaurant_name = (request.POST.get("new_restaurant_name") or "").strip()
        terminal_name = (request.POST.get("terminal_name") or "").strip()

        if not terminal_name:
            messages.error(request, "Terminal name is required.")
            return redirect("tenants:issue_token")

        try:
            with transaction.atomic():
                # Resolve company: either existing or fresh
                if company_id:
                    company = Company.objects.get(pk=company_id)
                elif new_company_name:
                    company = Company.objects.create(
                        name=new_company_name,
                        slug=_unique_slug(Company, new_company_name),
                    )
                else:
                    messages.error(request, "Pick or create a company.")
                    return redirect("tenants:issue_token")

                # Resolve restaurant: either existing or fresh under company
                if restaurant_id:
                    restaurant = Restaurant.objects.get(pk=restaurant_id, company=company)
                elif new_restaurant_name:
                    restaurant = Restaurant.objects.create(
                        company=company,
                        name=new_restaurant_name,
                        slug=_unique_slug(Restaurant, new_restaurant_name),
                    )
                else:
                    messages.error(request, "Pick or create a restaurant.")
                    return redirect("tenants:issue_token")

                terminal, plaintext = Terminal.issue_token(restaurant, terminal_name)

        except Exception as exc:
            messages.error(request, f"Couldn't issue token: {exc}")
            return redirect("tenants:issue_token")

        # Stash the plaintext for ONE render on the success page. After that
        # we delete it from the session so it can't be recovered from a
        # back-button click or a forensic dump of session storage.
        request.session["_one_time_token"] = {
            "plaintext": plaintext,
            "terminal_id": str(terminal.id),
            "company": company.name,
            "restaurant": restaurant.name,
            "terminal_name": terminal.name,
        }
        return redirect("tenants:issue_token_shown")

    # GET: render the form
    companies = Company.objects.filter(is_active=True).order_by("name")
    restaurants = Restaurant.objects.filter(is_active=True).select_related("company").order_by("name")
    return render(request, "tenants/issue_token.html", {
        "companies": companies,
        "restaurants": restaurants,
    })


@staff_member_required
def issue_token_shown(request):
    """Show the freshly-issued token ONCE. Pulled from session and dropped."""
    data = request.session.pop("_one_time_token", None)
    if not data:
        messages.error(request, "No token to show — issue one first.")
        return redirect("tenants:issue_token")
    return render(request, "tenants/issue_token_shown.html", {"d": data})


@staff_member_required
def lock_terminal(request, terminal_id):
    """KILL SWITCH — lock a terminal. The POS will self-wipe on next sync or boot."""
    try:
        t = Terminal.objects.select_related("restaurant__company").get(pk=terminal_id)
    except Terminal.DoesNotExist:
        messages.error(request, "Terminal not found.")
        return redirect("tenants:terminals_list")

    if request.method == "POST":
        reason = (request.POST.get("reason") or "Locked by admin").strip()[:200]
        t.is_locked = True
        t.locked_at = timezone.now()
        t.locked_reason = reason
        t.save(update_fields=["is_locked", "locked_at", "locked_reason"])
        messages.success(request, f"Terminal '{t.name}' locked. It will self-wipe on next sync.")
        return redirect("tenants:terminals_list")

    return render(request, "tenants/lock_terminal_confirm.html", {"t": t})


@staff_member_required
def unlock_terminal(request, terminal_id):
    """Reverse of lock_terminal. Useful for testing or if you locked one by mistake."""
    try:
        t = Terminal.objects.get(pk=terminal_id)
    except Terminal.DoesNotExist:
        messages.error(request, "Terminal not found.")
        return redirect("tenants:terminals_list")
    t.is_locked = False
    t.locked_at = None
    t.locked_reason = ""
    t.save(update_fields=["is_locked", "locked_at", "locked_reason"])
    messages.success(request, f"Terminal '{t.name}' unlocked.")
    return redirect("tenants:terminals_list")


@staff_member_required
def terminals_list(request):
    """Index of all terminals across all companies. Each row has lock/unlock buttons."""
    terminals = (
        Terminal.objects
        .select_related("restaurant__company")
        .order_by("restaurant__company__name", "restaurant__name", "name")
    )
    return render(request, "tenants/terminals_list.html", {"terminals": terminals})


def _unique_slug(model, name):
    """Generate a slug guaranteed not to collide. Appends -2, -3, etc."""
    base = slugify(name)[:40] or "item"
    candidate = base
    i = 2
    while model.objects.filter(slug=candidate).exists():
        candidate = f"{base}-{i}"
        i += 1
    return candidate