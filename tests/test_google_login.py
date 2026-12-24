"""Sign in with Google: the server checks Google's ID token itself, connects an existing
account only after its password is given once, and creates accounts only where the server
accepts new ones."""
import base64
import json
import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import Settings
from server.google_auth import GOOGLE_CERTS_URL, GoogleVerifier

CLIENT = "web-client.apps.googleusercontent.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def google_token(sub="g-123", email="karthik@example.com", key=KEY, **claims):
    now = int(time.time())
    body = {"iss": "https://accounts.google.com", "aud": CLIENT, "azp": "android-client", "sub": sub,
            "email": email, "email_verified": True, "name": "Karthik", "iat": now, "exp": now + 3600,
            **claims}
    return jwt.encode(body, key, algorithm="RS256", headers={"kid": "test"})


def make_client(tmp_path, open_registration=True):
    settings = Settings(data_dir=tmp_path)
    settings.open_registration = open_registration
    app = create_app(settings)
    app.state.google_verifier = GoogleVerifier([CLIENT], signing_key=lambda token: KEY.public_key())
    return TestClient(app)


def register(client, email="karthik@example.com", pw="correct-horse"):
    r = client.post("/api/auth/register", json={"email": email, "password": pw, "name": "K"})
    assert r.status_code == 201, r.text


def google(client, token, **extra):
    return client.post("/api/auth/google", json={"id_token": token, **extra})


def me(client, r):
    return client.get("/api/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).json()


def test_existing_account_is_connected_only_with_its_password(tmp_path):
    client = make_client(tmp_path, open_registration=False)
    register(client)
    r = google(client, google_token())
    assert r.status_code == 409 and r.json()["detail"]["code"] == "password_required"
    assert r.json()["detail"]["email"] == "karthik@example.com"
    assert google(client, google_token(), password="wrong-pass").status_code == 401
    r = google(client, google_token(), password="correct-horse", remember=True)
    assert r.status_code == 200, r.text
    first = me(client, r)
    assert first["google"] == "karthik@example.com" and first["has_password"]
    # From now on Google alone is enough, and the password keeps working too
    again = google(client, google_token())
    assert again.status_code == 200 and me(client, again)["id"] == first["id"]
    assert client.post("/api/auth/login", json={"email": "karthik@example.com",
                                                "password": "correct-horse"}).status_code == 200


def test_password_guessing_through_google_is_throttled(tmp_path):
    client = make_client(tmp_path)
    register(client)
    for _ in range(8):
        assert google(client, google_token(), password="wrong-pass").status_code == 401
    assert google(client, google_token(), password="correct-horse").status_code == 429


def test_new_google_accounts_follow_the_registration_rule(tmp_path):
    closed = make_client(tmp_path / "closed", open_registration=False)
    register(closed)
    r = google(closed, google_token(sub="g-999", email="stranger@example.com"))
    assert r.status_code == 403 and "does not accept new accounts" in r.json()["detail"]

    opened = make_client(tmp_path / "open")
    r = google(opened, google_token(sub="g-1", email="New@Example.com"))
    assert r.status_code == 201, r.text
    info = me(opened, r)
    assert info["email"] == "new@example.com" and info["google"] == "new@example.com"
    assert info["name"] == "Karthik" and not info["has_password"]
    # It has no password, so a password login cannot get in
    assert opened.post("/api/auth/login", json={"email": "new@example.com", "password": ""}).status_code == 401
    again = google(opened, google_token(sub="g-1", email="new@example.com"))
    assert again.status_code == 200 and me(opened, again)["id"] == info["id"]


def test_an_account_takes_one_google_account(tmp_path):
    client = make_client(tmp_path)
    register(client)
    assert google(client, google_token(sub="g-A"), password="correct-horse").status_code == 200
    r = google(client, google_token(sub="g-B"), password="correct-horse")
    assert r.status_code == 409 and "different Google account" in r.json()["detail"]


def test_untrustworthy_google_tokens_are_refused(tmp_path):
    client = make_client(tmp_path)
    now = int(time.time())
    unsigned = ".".join(base64.urlsafe_b64encode(json.dumps(part).encode()).rstrip(b"=").decode() for part in (
        {"alg": "none", "typ": "JWT"},
        {"iss": "https://accounts.google.com", "aud": CLIENT, "sub": "g-123", "email": "karthik@example.com",
         "email_verified": True, "iat": now, "exp": now + 3600})) + "."
    bad = {
        "issued to another app": google_token(aud="someone-else.apps.googleusercontent.com"),
        "not issued by Google": google_token(iss="https://accounts.example.com"),
        "expired": google_token(iat=now - 7200, exp=now - 3600),
        "email not verified": google_token(email_verified=False),
        "no email": google_token(email=""),
        "signed with another key": google_token(key=OTHER_KEY),
        "not signed": unsigned,
        "not a token": "x" * 40,
    }
    for why, token in bad.items():
        r = google(client, token)
        assert r.status_code == 401, why
        assert "access_token" not in r.json(), why


def test_server_without_google_setup_says_so(tmp_path):
    settings = Settings(data_dir=tmp_path)
    settings.google_client_ids = []
    client = TestClient(create_app(settings))
    r = google(client, google_token())
    assert r.status_code == 401 and "not set up" in r.json()["detail"]


def test_website_gets_the_web_client_id_from_the_server(tmp_path):
    """The website's Google button needs the Web client id. It comes from the server's settings,
    not from the public source code; with no id set up the website shows no Google button."""
    on = Settings(data_dir=tmp_path / "on")
    on.google_client_ids = [CLIENT, "android-only.apps.googleusercontent.com"]
    assert TestClient(create_app(on)).get("/api/config").json()["google_client_id"] == CLIENT
    off = Settings(data_dir=tmp_path / "off")
    off.google_client_ids = []
    assert TestClient(create_app(off)).get("/api/config").json()["google_client_id"] is None


def test_client_ids_come_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("WINSIGHT_GOOGLE_CLIENT_IDS", " a.apps.googleusercontent.com , b.apps.googleusercontent.com,")
    assert Settings(data_dir=tmp_path).google_client_ids == ["a.apps.googleusercontent.com",
                                                             "b.apps.googleusercontent.com"]


def test_google_keys_are_fetched_and_matched_by_key_id(monkeypatch):
    """The real key path: Google's key set, picked by the token's key id."""
    from jwt.algorithms import RSAAlgorithm
    jwk = {**json.loads(RSAAlgorithm.to_jwk(KEY.public_key())), "kid": "test", "use": "sig", "alg": "RS256"}
    fetched = []
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: fetched.append(self.uri) or {"keys": [jwk]})
    verifier = GoogleVerifier([CLIENT])
    assert verifier.verify(google_token())["sub"] == "g-123"
    assert fetched and fetched[0] == GOOGLE_CERTS_URL
    other_kid = jwt.encode({"sub": "x"}, KEY, algorithm="RS256", headers={"kid": "unknown"})
    try:
        verifier.verify(other_kid)
        raise AssertionError("a token with an unknown key id was accepted")
    except ValueError:
        pass
