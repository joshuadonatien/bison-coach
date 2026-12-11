from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

Goal = Literal["general", "muscle", "fat-loss", "endurance"]
Level = Literal["beginner", "intermediate"]


class Student(BaseModel):
    # A student is reached by email OR text. Email-only for now while Twilio is pending.
    phone: Optional[str] = Field(default=None, description="E.164 phone, e.g. +12025550123")
    email: Optional[str] = None
    name: str = "Bison"
    goal: Goal = "general"
    level: Level = "beginner"
    vegetarian: bool = False
    # False until the student confirms (replies YES by text, or clicks the email link). We never send tips without that consent.
    opted_in: bool = False
    minutes_available: int = 30
    liked: list[str] = []
    skipped: list[str] = []
    # What we sent last, so a later LIKE/SWAP reply knows what it refers to.
    # Saved in the database so it survives a server restart.
    last_meal: Optional[str] = None
    last_workout: Optional[str] = None
    # When we last texted the "reply YES" prompt (Unix time), so the public sign-up form
    # can't be used to text the same number over and over.
    confirm_sent_at: Optional[float] = None
    # Demo accounts only (@demo.example.com): emails are kept here and shown on the
    # site's Demo inbox page instead of being sent anywhere.
    demo_inbox: list[dict] = []

    @model_validator(mode="after")
    def _needs_a_contact(self) -> "Student":
        if not (self.email or self.phone):
            raise ValueError("A student needs an email or a phone number")
        return self

    @property
    def key(self) -> str:
        """The ID we store them under: their email if they have one, else their phone."""
        return self.email or self.phone


class Recommendation(BaseModel):
    meal: str
    workout: str
    workout_minutes: int


class Message(BaseModel):
    to: str
    body: str  # plain text (SMS text, or the text version of an email)
    subject: Optional[str] = None  # emails only
    html: Optional[str] = None  # emails only
    meta: Optional[dict] = None
