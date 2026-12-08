"""Tests for the email channel: signed links, confirm/unsubscribe, and tip emails."""
import pytest
from fastapi.testclient import TestClient

from app import main, store
from app.emails import tip_email
from app.links import make_link, make_token, read_token
from app.messaging import ConsoleSender
from app.models import Recommendation, Student

EMAIL = "ada@example.com"
ADMIN = {"X-Admin-Key": "test-admin-key"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "email.db"))
    fake = ConsoleSender()
    monkeypatch.setattr(main, "email_sender", fake)
    c = TestClient(main.app)
    c.fake = fake
    return c


def signup(client, email=EMAIL):
    return client.post("/signup", data={"name": "Ada", "email": email, "consent": "yes", "age_confirm": "yes"})


# ---- signed tokens ----

def test_token_roundtrip():
    assert read_token("confirm", make_token("confirm", EMAIL)) == EMAIL


def test_forged_or_swapped_tokens_rejected():
    good = make_token("confirm", EMAIL)
    assert read_token("unsubscribe", good) is None  # can't reuse confirm as unsubscribe
    who, _ = good.split(".")
    assert read_token("confirm", who + "." + "0" * 32) is None  # made-up signature
    assert read_token("confirm", "garbage") is None
    other = make_token("confirm", "eve@example.com").split(".")[0]
    assert read_token("confirm", other + "." + good.split(".")[1]) is None  # swapped email


def test_tokens_need_the_secret(monkeypatch):
    monkeypatch.delenv("LINK_SECRET")
    with pytest.raises(RuntimeError):
        make_token("confirm", EMAIL)


def test_links_use_public_url(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bison-coach.onrender.com/")
    assert make_link("confirm", EMAIL).startswith("https://bison-coach.onrender.com/email/confirm?t=")


# ---- full flow ----

def test_confirm_flow_then_daily_tip(client):
    signup(client)
    assert client.post("/send-daily", headers=ADMIN).json()["sent"] == 0  # not confirmed yet
    t = make_token("confirm", EMAIL)
    assert client.post("/email/confirm", data={"t": t}).status_code == 200
    assert store.get(EMAIL).opted_in is True
    assert client.post("/send-daily", headers=ADMIN).json() == {"sent": 1, "failed": 0}
    tip = client.fake.sent[-1]
    assert tip.to == EMAIL and tip.subject and "/email/unsubscribe?t=" in tip.body


def test_opening_link_alone_changes_nothing(client):
    """Email scanners 'open' links; only the button (POST) may confirm."""
    signup(client)
    r = client.get("/email/confirm", params={"t": make_token("confirm", EMAIL)})
    assert r.status_code == 200 and "<form" in r.text
    assert store.get(EMAIL).opted_in is False


def test_unsubscribe_stops_tips(client):
    signup(client)
    client.post("/email/confirm", data={"t": make_token("confirm", EMAIL)})
    client.post("/email/unsubscribe", data={"t": make_token("unsubscribe", EMAIL)})
    assert store.get(EMAIL).opted_in is False
    assert client.post("/send-daily", headers=ADMIN).json()["sent"] == 0


def test_bad_link_shows_error(client):
    assert client.get("/email/confirm", params={"t": "nope"}).status_code == 400
    assert client.post("/email/confirm", data={"t": "nope"}).status_code == 400
    assert client.get("/email/delete-everything", params={"t": "x"}).status_code == 400


def test_valid_token_for_unknown_person(client):
    r = client.post("/email/confirm", data={"t": make_token("confirm", "ghost@example.com")})
    assert r.status_code == 400


def test_tip_email_escapes_name_in_html():
    s = Student(email=EMAIL, name="<b>Ada</b>")
    msg = tip_email(s, Recommendation(meal="Salmon bowl", workout="Run", workout_minutes=20))
    assert "<b>Ada</b>" not in msg.html and "&lt;b&gt;Ada" in msg.html
    assert "Salmon bowl" in msg.body and "not medical advice" in msg.body


def test_student_needs_email_or_phone():
    with pytest.raises(ValueError):
        Student(name="Nobody")


def test_brevo_failure_is_counted_not_fatal(client, monkeypatch):
    for e in (EMAIL, "bo@example.com"):
        store.save(Student(email=e, opted_in=True))

    def flaky(msg):
        if msg.to == EMAIL:
            raise RuntimeError("Brevo error 400: sender not verified")
    monkeypatch.setattr(client.fake, "send", flaky)
    assert client.post("/send-daily", headers=ADMIN).json() == {"sent": 1, "failed": 1}


def test_brevo_request_shape(monkeypatch):
    """Check what we'd send to Brevo, without touching the network."""
    import httpx

    from app.messaging import BrevoEmailSender
    from app.models import Message

    monkeypatch.setenv("BREVO_API_KEY", "fake-key")
    monkeypatch.setenv("EMAIL_FROM", "coach@example.com")
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((url, headers, json))
        return httpx.Response(201, json={"messageId": "x"})
    monkeypatch.setattr(httpx, "post", fake_post)
    BrevoEmailSender().send(Message(to=EMAIL, subject="Hi", body="text", html="<p>text</p>"))
    url, headers, body = calls[0]
    assert url == "https://api.brevo.com/v3/smtp/email" and headers["api-key"] == "fake-key"
    assert body["to"] == [{"email": EMAIL}] and body["sender"]["email"] == "coach@example.com"

    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(400, text="sender not verified"))
    with pytest.raises(RuntimeError, match="sender not verified"):
        BrevoEmailSender().send(Message(to=EMAIL, subject="Hi", body="text"))
