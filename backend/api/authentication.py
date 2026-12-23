from rest_framework.authentication import SessionAuthentication


class SessionAuthenticationWithChallenge(SessionAuthentication):
    """Session auth that answers unauthenticated requests with 401 instead of 403.

    SessionAuthentication still enforces CSRF on unsafe methods for signed-in users.
    """

    def authenticate_header(self, request):
        return "Session"
