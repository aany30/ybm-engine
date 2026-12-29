"""Reads a business settings file and stops early, in plain words, if something is wrong."""

from datetime import time
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
BUSINESS_DIR = Path(__file__).resolve().parent.parent / "businesses"


class ConfigError(Exception):
    """The settings file is missing or has a mistake."""


class _Strict(BaseModel):
    # Unknown fields are refused, so a spelling mistake is not silently ignored.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)


class Faq(_Strict):
    id: str
    question: str
    answer: str


class Question(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")  # small letters, e.g. team_size
    ask: str


class FitRules(_Strict):
    good_fit: list[str] = Field(min_length=1)
    not_fit: list[str] = Field(min_length=1)


class HandoffRule(_Strict):
    id: str
    when: str


def read_hours(text: str) -> tuple[time, time]:
    try:
        opens, closes = (time.fromisoformat(part.strip()) for part in text.split("-"))
    except ValueError:
        raise ValueError(f'"{text}" should look like "11:00-13:00"') from None
    if opens >= closes:
        raise ValueError(f'"{text}" ends before it starts')
    return opens, closes


class Booking(_Strict):
    """When the human can take calls."""

    timezone: str
    minutes: int = Field(ge=5, le=240)              # how long a call is
    gap_minutes: int = Field(default=10, ge=0)      # free time between two calls
    notice_hours: int = Field(default=3, ge=0)      # never offer a call sooner than this
    days_ahead: int = Field(default=14, ge=1, le=60)
    # Email reminders, in hours before the call. An empty list means no reminders.
    reminder_hours: list[Annotated[int, Field(ge=1, le=168)]] = [24, 1]
    hours: dict[str, list[str]] = Field(min_length=1)

    @field_validator("timezone")
    @classmethod
    def timezone_must_exist(cls, name: str) -> str:
        try:
            ZoneInfo(name)
        except (KeyError, ValueError, OSError):
            raise ValueError(f'"{name}" is not a time zone. Example: Asia/Kolkata') from None
        return name

    @field_validator("hours")
    @classmethod
    def hours_must_be_readable(cls, hours: dict[str, list[str]]) -> dict[str, list[str]]:
        for day, ranges in hours.items():
            if day not in DAYS:
                raise ValueError(f'"{day}" is not a day. Use {", ".join(DAYS)}')
            for text in ranges:
                read_hours(text)
        return hours

    def hours_on(self, day: str) -> list[tuple[time, time]]:
        return sorted(read_hours(text) for text in self.hours.get(day, []))


class Business(_Strict):
    id: str
    name: str
    about: str
    tone: str
    human_name: str
    # Shown on Instagram at the start of a chat, so people know they are not writing to a person.
    ai_notice: str = "You are chatting with our AI assistant."
    faqs: list[Faq] = Field(min_length=1)
    questions: list[Question] = Field(min_length=1)
    fit_rules: FitRules
    handoff_when: list[HandoffRule] = Field(min_length=1)
    booking: Booking

    @model_validator(mode="after")
    def ids_must_be_unique(self):
        for name in ("faqs", "questions", "handoff_when"):
            ids = [item.id for item in getattr(self, name)]
            repeated = sorted({i for i in ids if ids.count(i) > 1})
            if repeated:
                raise ValueError(f"{name}: the id {', '.join(repeated)} is used more than once")
        return self


def load_business(name_or_path: str) -> Business:
    path = Path(name_or_path)
    if path.suffix not in (".yaml", ".yml"):
        path = BUSINESS_DIR / f"{name_or_path}.yaml"
    if not path.is_file():
        available = ", ".join(sorted(p.stem for p in BUSINESS_DIR.glob("*.yaml")))
        raise ConfigError(f"No settings file called {path.name}. Available: {available}")
    try:
        return Business.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as e:
        raise ConfigError(f"{path.name} is not valid YAML: {e}") from e
    except ValidationError as e:
        problems = "\n".join(
            f"  - {'.'.join(map(str, err['loc'])) or 'file'}: {err['msg']}" for err in e.errors()
        )
        raise ConfigError(f"{path.name} has mistakes:\n{problems}") from e
