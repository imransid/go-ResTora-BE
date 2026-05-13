
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from tenants.models import Terminal


class TerminalTokenAuthentication(BaseAuthentication):
    """DRF authentication class for POS terminals.

    Reads `Authorization: Bearer <token>` from the request header,
    looks up the Terminal whose token_hash matches, and attaches it
    to the request as `request.user` (a slight abuse — Terminal isn't
    a Django User — but DRF expects `user` to be set).

    The view can read the authenticated terminal as `request.user`.
    `request.auth` is set to the plaintext token (rarely needed).
    """

    keyword = "Bearer"

    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        if not header.startswith(self.keyword + " "):
            return None  # not our auth method — let other auth classes try

        token = header[len(self.keyword) + 1:].strip()
        if not token:
            raise AuthenticationFailed("Empty bearer token")

        terminal = Terminal.find_by_token(token)
        if terminal is None:
            raise AuthenticationFailed("Invalid or inactive terminal token")

        return (terminal, token)

    def authenticate_header(self, request):
        # Tells DRF what to send in the WWW-Authenticate header on 401.
        return self.keyword