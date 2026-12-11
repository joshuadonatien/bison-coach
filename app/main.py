import time
from html import escape as html_escape
from urllib.parse import quote
from xml.sax.saxutils import escape

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from . import store
from .llm import write_message
from .emails import confirmation_email, tip_email
from .links import read_token
from .messaging import Sender, default_email_sender, default_sender
from .models import Message, Student
from .recommender import recommend
from .replies import CONFIRM_PROMPT, handle_reply
from .security import require_admin, verify_twilio
from .signup import (
    CONFIRM_COOLDOWN_SECONDS, STATIC, action_page, demo_limiter, form_page, is_demo_email,
    normalize_email, result_page, signup_limiter,
)

app = FastAPI(title="Bison Coach")
sender: Sender = default_sender()  # SMS
email_sender: Sender = default_email_sender()


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


def _deliver_email(student: Student, msg: Message) -> None:
    """Send an email, unless it's a demo address: then keep it for the Demo inbox page."""
    if is_demo_email(student.email):
        student.demo_inbox.append({"subject": msg.subject, "html": msg.html, "at": time.time()})
        student.demo_inbox = student.demo_inbox[-20:]  # keep the latest 20
        print(f"[DEMO EMAIL to {msg.to}] ({msg.subject})", flush=True)
    else:
        email_sender.send(msg)


def _maybe_send_confirmation(student: Student) -> None:
    """Send the "please confirm" message (email link or "reply YES" text), at most once
    per cooldown period per person."""
    if student.opted_in:
        return
    now = time.time()
    if student.confirm_sent_at and now - student.confirm_sent_at < CONFIRM_COOLDOWN_SECONDS:
        return
    if student.email:
        _deliver_email(student, confirmation_email(student))
    else:
        sender.send(Message(to=student.phone, body=CONFIRM_PROMPT))
    student.confirm_sent_at = now


def _register(student: Student, update_existing: bool) -> Student:
    """Create a profile (opted out until they confirm) and send the confirmation message.

    Consent can only come from the student's own inbox or phone, never from a form, so
    any opted_in value sent in is ignored.
    """
    existing = store.get(student.key)
    if existing and not update_existing:
        student = existing  # public form: never let a stranger change someone's profile
    elif existing:
        # Admin update of preferences: keep consent status and feedback history.
        student.opted_in, student.confirm_sent_at = existing.opted_in, existing.confirm_sent_at
        student.liked, student.skipped = existing.liked, existing.skipped
        student.last_meal, student.last_workout = existing.last_meal, existing.last_workout
    else:
        student.opted_in, student.confirm_sent_at = False, None
    _maybe_send_confirmation(student)
    store.save(student)
    return student


@app.post("/students", dependencies=[Depends(require_admin)])
def sign_up(student: Student) -> Student:
    """Admin/testing API. The public way in is the /signup form below."""
    return _register(student, update_existing=True)


# ---------- public sign-up page ----------

app.mount("/static", StaticFiles(directory=STATIC), name="static")

SIGNUP_DONE = (
    "Check your email: we sent a confirmation link from Bison Coach. Click it to start "
    "getting tips. If it's not there in a few minutes, check your spam or Promotions folder."
)


@app.get("/", response_class=HTMLResponse)
def signup_form() -> str:
    return form_page()


def _page(title: str, message: str, status: int = 200,
          link: tuple[str, str] | None = None) -> HTMLResponse:
    return HTMLResponse(result_page(title, message, link), status_code=status)


def _inbox_url(email: str) -> str:
    return "/demo/inbox?email=" + quote(email)


@app.post("/signup", response_class=HTMLResponse)
def signup_submit(
    request: Request,
    name: str = Form(""),
    email: str = Form(""),
    goal: str = Form("general"),
    level: str = Form("beginner"),
    minutes_available: str = Form("30"),
    vegetarian: str | None = Form(None),
    consent: str | None = Form(None),
    age_confirm: str | None = Form(None),
    website: str = Form(""),  # honeypot
) -> HTMLResponse:
    if website:
        # A bot filled the hidden field. Pretend it worked so it doesn't adapt; do nothing.
        return _page("Thanks!", SIGNUP_DONE)
    ip = request.client.host if request.client else "unknown"
    clean_email = normalize_email(email)
    limiter = demo_limiter if is_demo_email(clean_email) else signup_limiter
    if not limiter.allow(ip):
        return _page("Slow down", "Too many sign-ups from this network. Try again in an hour.", 429)
    if consent != "yes" or age_confirm != "yes":
        return _page("Almost there", "Please confirm you're 18+ and agree to receive emails.", 400)
    if not clean_email:
        return _page("Check your email", "Please enter a valid email address.", 400)
    clean_name = name.strip()[:40]
    if not clean_name:
        return _page("Almost there", "Please enter your first name.", 400)
    try:
        student = Student(
            email=clean_email, name=clean_name, goal=goal, level=level,
            minutes_available=int(minutes_available), vegetarian=vegetarian == "yes",
        )
    except (ValidationError, ValueError):
        return _page("Something's off", "Please use the options on the form.", 400)
    _register(student, update_existing=False)
    if is_demo_email(clean_email):
        return _page("Demo: check the demo inbox",
                     "This is a demo address, so the confirmation email went to the site's demo inbox.",
                     link=("Open demo inbox", _inbox_url(clean_email)))
    # Same message whether or not the address was already signed up, so the page can't be
    # used to find out who uses Bison Coach.
    return _page("Thanks!", SIGNUP_DONE)


def _send_tip(student: Student) -> Message:
    """Pick a meal + workout, word it, send it, and remember what we sent."""
    rec = recommend(student)
    if student.email:
        msg = tip_email(student, rec)
        _deliver_email(student, msg)
    else:
        msg = Message(to=student.phone, body=write_message(student, rec))
        sender.send(msg)
    student.last_meal, student.last_workout = rec.meal, rec.workout
    store.save(student)
    return msg


@app.post("/send/{key}", dependencies=[Depends(require_admin)])
def send_now(key: str) -> Message:
    """Send one tip now. `key` is the student's email (or phone for SMS students)."""
    student = store.get(key)
    if not student:
        raise HTTPException(404, "Unknown student")
    if not student.opted_in:
        raise HTTPException(409, "Student has not opted in")
    return _send_tip(student)


@app.post("/send-daily", dependencies=[Depends(require_admin)])
def send_daily() -> dict:
    """Call this from a scheduler once a day. One failed text doesn't stop the rest."""
    sent, failed = 0, 0
    for student in store.all_opted_in():
        try:
            _send_tip(student)
            sent += 1
        except Exception as exc:  # e.g. Twilio or Brevo rejects one address
            print(f"[send-daily] failed for {student.key}: {exc}", flush=True)
            failed += 1
    return {"sent": sent, "failed": failed}


# ---------- email confirm / unsubscribe links ----------
# GET only shows a page with a button; the change happens on POST. Email security
# scanners open links automatically, and they must not confirm or unsubscribe anyone.

LINK_PAGES = {
    "confirm": ("Confirm Bison Coach", "Get 1 email a day with a café meal and a Burr Gym workout?",
                "Yes, send me tips"),
    "unsubscribe": ("Unsubscribe", "Stop all Bison Coach emails?", "Unsubscribe"),
}


@app.get("/email/{action}", response_class=HTMLResponse)
def email_link(action: str, t: str = "") -> HTMLResponse:
    if action not in LINK_PAGES or not read_token(action, t):
        return _page("Link not valid", "This link is broken or expired. Try signing up again.", 400)
    title, message, button = LINK_PAGES[action]
    return HTMLResponse(action_page(title, message, f"/email/{action}", t, button))


@app.post("/email/{action}", response_class=HTMLResponse)
def email_link_submit(action: str, t: str = Form("")) -> HTMLResponse:
    key = read_token(action, t) if action in LINK_PAGES else None
    student = store.get(key) if key else None
    if not student:
        return _page("Link not valid", "This link is broken or expired. Try signing up again.", 400)
    student.opted_in = action == "confirm"
    store.save(student)
    if is_demo_email(student.email):
        title = "You're in!" if student.opted_in else "Unsubscribed"
        return _page(title, "Demo account updated.", link=("Back to demo inbox", _inbox_url(student.email)))
    if student.opted_in:
        return _page("You're in!", "Your first Bison Coach tip comes with the next daily email.")
    return _page("Unsubscribed", "You won't get any more Bison Coach emails. You can sign up again any time.")


# ---------- demo inbox (only for @demo.example.com addresses) ----------

def _demo_student(email: str) -> Student | None:
    email = normalize_email(email) or ""
    return store.get(email) if is_demo_email(email) else None


@app.get("/demo/inbox", response_class=HTMLResponse)
def demo_inbox(email: str = "") -> HTMLResponse:
    student = _demo_student(email)
    if not student:
        return _page("Demo inbox", "Start a demo from the sign-up page: press \"Try the demo\", "
                     "then Sign up. Your demo inbox opens after that.", link=("Go to sign-up", "/"))
    mails = "".join(
        # These emails were built by our own templates (user input already escaped there).
        f'<div class="mail"><h3>{html_escape(m["subject"] or "")}</h3>{m["html"] or ""}</div>'
        for m in reversed(student.demo_inbox)
    ) or "<p>No emails yet.</p>"
    if student.opted_in:
        action = (f'<form method="post" action="/demo/send-tip"><input type="hidden" name="email" '
                  f'value="{html_escape(student.email)}"><button type="submit">Send today\'s tip</button></form>')
    else:
        action = '<p class="demo-note">Open the confirmation email below and press its button first.</p>'
    page = (STATIC / "inbox.html").read_text()
    page = page.replace("{{email}}", html_escape(student.email)).replace("{{action}}", action)
    return HTMLResponse(page.replace("{{mails}}", mails))


@app.post("/demo/send-tip")
def demo_send_tip(email: str = Form("")) -> Response:
    """Demo-only stand-in for the admin daily send: just this one demo account."""
    student = _demo_student(email)
    if not student or not student.opted_in:
        return _page("Demo inbox", "That demo account isn't confirmed yet.", 400, ("Go to sign-up", "/"))
    _send_tip(student)
    return RedirectResponse(_inbox_url(student.email), status_code=303)


def _twiml(reply: str) -> Response:
    """Twilio expects XML ("TwiML") back; <Message> is the text it replies with."""
    xml = f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escape(reply)}</Message></Response>'
    return Response(content=xml, media_type="application/xml")


@app.post("/inbound", dependencies=[Depends(verify_twilio)])
def inbound(From: str = Form(...), Body: str = Form("")) -> Response:
    """Webhook for incoming texts. Twilio posts form fields named From and Body."""
    student = store.get(From)
    if not student:
        return _twiml("Hi! This number isn't signed up for Bison Coach yet.")
    student, reply = handle_reply(student, Body)
    store.save(student)
    return _twiml(reply)
