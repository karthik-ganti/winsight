"""Check Google ID tokens for "Sign in with Google" (the Android app).

The app asks Google for an ID token: a short-lived JWT, signed by Google, that names the
Google account (`sub`, a stable id, and its email) and the app it was issued to (`aud`,
our OAuth "Web client" id). The app sends it to POST /api/auth/google. Before trusting
it, the server checks:

- the RS256 signature against Google's published keys (fetched over HTTPS and cached),
- `aud` is one of this server's client ids (a token issued to another app is refused),
- `iss` is Google, and the token has not expired,
- Google has verified the email address.

Only the client ids are configuration (WINSIGHT_GOOGLE_CLIENT_IDS); they are not secrets.
"""
import jwt

GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")


class GoogleTokenError(ValueError):
    """The token cannot be trusted (the message is safe to show to the user)."""


class GoogleVerifier:
    """verify(id_token) -> claims, or raises GoogleTokenError.

    `signing_key` is for tests: a function token -> public key, used instead of Google's keys.
    """

    def __init__(self, client_ids, signing_key=None):
        self.client_ids = [c for c in client_ids if c]
        self._signing_key = signing_key or self._google_key
        self._jwks = None

    @property
    def enabled(self) -> bool:
        return bool(self.client_ids)

    def _google_key(self, token: str):
        if self._jwks is None:  # created on first use: no network call at server start
            self._jwks = jwt.PyJWKClient(GOOGLE_CERTS_URL, cache_jwk_set=True, lifespan=3600, timeout=10)
        return self._jwks.get_signing_key_from_jwt(token).key

    def verify(self, token: str) -> dict:
        if not self.enabled:
            raise GoogleTokenError("Google sign-in is not set up on this server")
        try:
            key = self._signing_key(token)
            claims = jwt.decode(token, key, algorithms=["RS256"], audience=self.client_ids, leeway=30,
                                options={"require": ["exp", "iat", "iss", "aud", "sub"]})
        except jwt.ExpiredSignatureError:
            raise GoogleTokenError("The Google sign-in has expired. Try again.") from None
        except (jwt.PyJWTError, OSError, ValueError, TypeError):
            raise GoogleTokenError("The Google sign-in could not be verified") from None
        if claims.get("iss") not in GOOGLE_ISSUERS:
            raise GoogleTokenError("The Google sign-in could not be verified")
        email = str(claims.get("email") or "").strip().lower()
        if "@" not in email or claims.get("email_verified") not in (True, "true"):
            raise GoogleTokenError("Google has not verified this account's email address")
        return {**claims, "sub": str(claims["sub"]), "email": email}
