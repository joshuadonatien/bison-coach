"""Tests for demo mode: pretend @demo.example.com students whose emails show on the
site's Demo inbox page instead of being sent."""
import re

import pytest
from fastapi.testclient import TestClient

from app import main, store
from app.messaging import ConsoleSender
from app.models import Student
from app.signup import is_demo_email

DEMO = "demo-abc123@demo.example.com"
FORM = {"name": "Demo Student", "email": DEMO, "goal": "muscle", "level": "beginner",
        "minutes_available": "30", "consent": "yes", "age_confirm": "yes"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "demo.db"))
    fake = ConsoleSender()
    monkeypatch.setattr(main, "email_sender", fake)
    c = TestClient(main.app)
    c.fake = fake
    return c


def confirm_token_from_inbox(html: str) -> str:
    return re.search(r"/email/confirm\?t=([\w.\-]+)", html).group(1)


def test_demo_address_detection():
    assert is_demo_email(DEMO)
    assert not is_demo_email("ada@example.com")
    assert not is_demo_email("x@demo.example.com.evil.com")
    assert not is_demo_email(None)


def test_full_demo_flow_without_admin_key(client):
    r = client.post("/signup", data=FORM)
    assert "Open demo inbox" in r.text
    inbox = client.get("/demo/inbox", params={"email": DEMO}).text
    assert "Confirm your Bison Coach emails" in inbox and "press its button first" in inbox

    t = confirm_token_from_inbox(inbox)
    assert "You're in" in client.post("/email/confirm", data={"t": t}).text.replace("&#x27;", "'")

    r = client.post("/demo/send-tip", data={"email": DEMO}, follow_redirects=True)
    assert "Burr Gymnasium" in r.text and "Unsubscribe" in r.text
    assert client.fake.sent == []  # nothing went to the real email sender


def test_send_tip_refused_before_confirm(client):
    client.post("/signup", data=FORM)
    assert client.post("/demo/send-tip", data={"email": DEMO}).status_code == 400


def test_demo_routes_ignore_real_addresses(client):
    store.save(Student(email="ada@example.com", opted_in=True))
    assert client.post("/demo/send-tip", data={"email": "ada@example.com"}).status_code == 400
    assert "Start a demo" in client.get("/demo/inbox", params={"email": "ada@example.com"}).text
    assert client.fake.sent == []


def test_real_signup_still_uses_real_sender(client):
    client.post("/signup", data={**FORM, "email": "ada@example.com"})
    assert [m.to for m in client.fake.sent] == ["ada@example.com"]


def test_demo_has_looser_rate_limit(client):
    for i in range(10):  # more than the 5/hour real limit
        r = client.post("/signup", data={**FORM, "email": f"demo-{i}@demo.example.com"})
        assert r.status_code == 200


def test_sign_up_page_has_demo_button_and_tab(client):
    page = client.get("/").text
    assert 'id="demo-fill"' in page and "Demo inbox" in page


def test_links_fall_back_to_render_url(monkeypatch):
    from app.links import make_link
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://bison-coach.onrender.com")
    assert make_link("confirm", DEMO).startswith("https://bison-coach.onrender.com/email/confirm")
