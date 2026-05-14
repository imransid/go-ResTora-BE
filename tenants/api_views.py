# tenants/api_views.py
"""DRF API for the POS to check its lock status.

The POS hits GET /api/terminal/status/ on every app boot with its bearer
token. The response says whether the terminal has been locked remotely.
If locked, the POS wipes its local DB and shows the LOCKED screen forever.

This is the SECOND line of defense for the kill-switch flow:
  1. Boot ping (this endpoint) — catches locks that happened while offline
  2. Batch response 403 — catches locks that happen during active use

Both eventually route to the same self-wipe in the Electron main process.
"""
from drf_spectacular.utils import (
    extend_schema,
    inline_serializer,
    OpenApiResponse,
)
from rest_framework import serializers as drf_serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import TerminalTokenAuthentication


class TerminalStatusView(APIView):
    """Check whether this terminal is locked.

    Authenticated by bearer token (TerminalTokenAuthentication). Returns the
    current lock state. A 401 is ALSO a kill signal — the token has been
    invalidated, treat it as locked.
    """
    authentication_classes = [TerminalTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["sync"],
        summary="Check terminal lock status (boot ping)",
        description=(
            "The POS calls this on every app boot. If `locked: true` comes "
            "back, the POS wipes its local database and shows the LOCKED "
            "screen — no login, no POS access until an admin unlocks it.\n\n"
            "**A 401 response is also a lock signal** — it means the token "
            "has been revoked or the terminal deleted. The POS should "
            "treat it the same way: wipe and lock."
        ),
        responses={
            200: OpenApiResponse(
                response=inline_serializer(
                    name="TerminalStatusResponse",
                    fields={
                        "locked": drf_serializers.BooleanField(
                            help_text="True = self-wipe immediately."
                        ),
                        "reason": drf_serializers.CharField(
                            allow_blank=True,
                            help_text="Shown to the user on the LOCKED screen.",
                        ),
                        "lockedAt": drf_serializers.CharField(
                            allow_blank=True,
                            help_text="ISO timestamp the lock was applied.",
                        ),
                        "company": drf_serializers.CharField(),
                        "restaurant": drf_serializers.CharField(),
                        "terminal": drf_serializers.CharField(),
                    },
                ),
                description="OK. Read `locked` to decide whether to wipe.",
            ),
            401: OpenApiResponse(description="Token revoked — POS should self-wipe."),
        },
    )
    def get(self, request):
        t = request.user  # Terminal instance, set by TerminalTokenAuthentication
        return Response({
            "locked": bool(t.is_locked),
            "reason": t.locked_reason or "",
            "lockedAt": t.locked_at.isoformat() if t.locked_at else "",
            "company": t.restaurant.company.name,
            "restaurant": t.restaurant.name,
            "terminal": t.name,
        })
