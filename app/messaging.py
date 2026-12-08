"""Delivery layer.

- ConsoleSender prints messages (used whenever a real service isn't configured).
- TwilioSender sends real SMS.
- BrevoEmailSender sends real email through Brevo's HTTPS API. (Render's free tier blocks
  normal SMTP email ports, so we call an HTTPS API instead.)
"""
import os
from html import escape
from typing import Protocol

from .models import Message


class Sender(Protocol):
    def send(self, msg: Message) -> None: ...


class ConsoleSender:
    def __init__(self) -> None:
        self.sent: list[Message] = []

    def send(self, msg: Message) -> None:
        self.sent.append(msg)
        kind = "EMAIL" if msg.subject else "SMS"
        subject = f" ({msg.subject})" if msg.subject else ""
        # flush=True so the line shows up in Render's Logs right away.
        print(f"[{kind} to {msg.to}]{subject} {msg.body}", flush=True)


class TwilioSender:
    def __init__(self) -> None:
        from twilio.rest import Client  # optional dependency

        self.client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
        self.from_number = os.environ["TWILIO_FROM_NUMBER"]

    def send(self, msg: Message) -> None:
        self.client.messages.create(to=msg.to, from_=self.from_number, body=msg.body)


def default_sender() -> Sender:
    if all(os.getenv(k) for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER")):
        return TwilioSender()
    return ConsoleSender()


class BrevoEmailSender:
    URL = "https://api.brevo.com/v3/smtp/email"

    def __init__(self) -> None:
        self.api_key = os.environ["BREVO_API_KEY"]
        self.from_email = os.environ["EMAIL_FROM"]  # must be a sender verified in Brevo
        self.from_name = os.getenv("EMAIL_FROM_NAME", "Bison Coach")

    def send(self, msg: Message) -> None:
        import httpx

        resp = httpx.post(
            self.URL,
            headers={"api-key": self.api_key, "accept": "application/json"},
            json={
                "sender": {"email": self.from_email, "name": self.from_name},
                "to": [{"email": msg.to}],
                "subject": msg.subject or "Bison Coach",
                "textContent": msg.body,
                "htmlContent": msg.html or f"<p>{escape(msg.body)}</p>",
            },
            timeout=15,
        )
        if resp.status_code >= 400:
            # Show Brevo's explanation (e.g. "sender not verified") in the logs.
            raise RuntimeError(f"Brevo error {resp.status_code}: {resp.text[:300]}")


def default_email_sender() -> Sender:
    if os.getenv("BREVO_API_KEY") and os.getenv("EMAIL_FROM"):
        return BrevoEmailSender()
    return ConsoleSender()
