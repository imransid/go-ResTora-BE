# accounts/schema.py
"""drf-spectacular extension for TerminalTokenAuthentication.

Without this, drf-spectacular doesn't know how to describe our custom auth
in the OpenAPI schema — the "Authorize" button in Swagger UI either won't
appear or won't send the right header. This class tells it:

  - The security scheme is HTTP Bearer (RFC 6750-style)
  - Tokens look like "gor_<base64>"
  - Send via the Authorization header

`OpenApiAuthenticationExtension` is the published extension point — we just
fill in the metadata, drf-spectacular wires it into the schema.
"""
from drf_spectacular.extensions import OpenApiAuthenticationExtension


class TerminalTokenScheme(OpenApiAuthenticationExtension):
    target_class = "accounts.authentication.TerminalTokenAuthentication"
    name = "TerminalToken"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "Opaque token (e.g. gor_xZ8a…)",
            "description": (
                "Per-terminal API token. Issue one via the management "
                "command: `python manage.py issue_terminal --restaurant "
                "<slug> --name 'Front Counter'`. Send as "
                "`Authorization: Bearer <token>` on every request."
            ),
        }