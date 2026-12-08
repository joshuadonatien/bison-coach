"""The two emails Bison Coach sends: the sign-up confirmation and the daily tip.

Each has a plain-text version and an HTML version. Anything that came from a user (their
name) is escaped before going into HTML so it can't inject links or markup.
Like the SMS template, the tip only uses the meal and workout the recommender picked.
"""
from html import escape

from .links import make_link
from .models import Message, Recommendation, Student

FOOTER = "Bison Coach is a Howard University student class project, not an official university service. Tips are general wellness suggestions, not medical advice."


def _html(paragraphs: list[str], button: tuple[str, str] | None, small_link: tuple[str, str]) -> str:
    """Tiny HTML email. `paragraphs` must already be escaped."""
    body = "".join(f"<p>{p}</p>" for p in paragraphs)
    if button:
        text, url = button
        body += (f'<p><a href="{escape(url)}" style="background:#e51937;color:#fff;padding:10px 18px;'
                 f'border-radius:6px;text-decoration:none;font-weight:bold">{escape(text)}</a></p>')
    label, url = small_link
    return (
        '<div style="font-family:Arial,sans-serif;max-width:520px;color:#1b2430">'
        '<h2 style="color:#003a63;margin-bottom:4px">Bison Coach</h2>'
        f'{body}<hr><p style="font-size:12px;color:#5a6573">{escape(FOOTER)} '
        f'<a href="{escape(url)}">{escape(label)}</a></p></div>'
    )


def confirmation_email(student: Student) -> Message:
    confirm = make_link("confirm", student.key)
    unsub = make_link("unsubscribe", student.key)
    text = (
        f"Hi {student.name}! Confirm you want 1 daily email from Bison Coach with a café meal "
        f"pick and a Burr Gym workout: {confirm}\n\n"
        f"Didn't sign up? Ignore this email and you won't hear from us.\n\n{FOOTER}"
    )
    html = _html(
        [f"Hi {escape(student.name)}!",
         "Confirm you want 1 daily email with a café meal pick and a Burr Gym workout."],
        ("Yes, send me tips", confirm),
        ("Didn't sign up? Ignore this email, or click here.", unsub),
    )
    return Message(to=student.email, subject="Confirm your Bison Coach emails", body=text, html=html)


def tip_email(student: Student, rec: Recommendation) -> Message:
    unsub = make_link("unsubscribe", student.key)
    text = (
        f"Hi {student.name}!\n\nCafé pick today: {rec.meal}\n"
        f"At Burr Gymnasium: {rec.workout} ({rec.workout_minutes} min)\n\n"
        f"Unsubscribe: {unsub}\n\n{FOOTER}"
    )
    html = _html(
        [f"Hi {escape(student.name)}!",
         f"<b>Café pick today:</b> {escape(rec.meal)}",
         f"<b>At Burr Gymnasium:</b> {escape(rec.workout)} ({rec.workout_minutes} min)"],
        None,
        ("Unsubscribe", unsub),
    )
    return Message(to=student.email, subject=f"Today: {rec.meal} + {rec.workout}", body=text, html=html)
