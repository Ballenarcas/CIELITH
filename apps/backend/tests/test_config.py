from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_database_url_built_from_parts() -> None:
    s = Settings(
        postgres_host="db",
        postgres_port=5432,
        postgres_db="cielith",
        postgres_user="cielith",
        postgres_password="p@ss",
        _env_file=None,
    )
    assert s.database_url.startswith("postgresql+psycopg://cielith:")
    assert "@db:5432/cielith" in s.database_url


def test_password_not_in_repr() -> None:
    s = Settings(postgres_password="topsecret", _env_file=None)
    assert "topsecret" not in repr(s)


def test_fx_settings_default_to_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    # conftest sets the three optional variables to "", as Compose does for unset ones.
    s = Settings(_env_file=None)
    assert (s.ai_usd_to_eur, s.ai_usd_to_eur_as_of, s.ai_fx_margin) == (None, None, None)
    assert s.ai_fx_max_age_days == 30


def test_fx_settings_parse_as_decimal_and_date(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_USD_TO_EUR", "0.92")
    monkeypatch.setenv("AI_USD_TO_EUR_AS_OF", "2026-11-01")
    monkeypatch.setenv("AI_FX_MARGIN", "0.05")
    monkeypatch.setenv("AI_FX_MAX_AGE_DAYS", "14")
    s = Settings(_env_file=None)
    assert s.ai_usd_to_eur == Decimal("0.92") and isinstance(s.ai_usd_to_eur, Decimal)
    assert s.ai_usd_to_eur_as_of == date(2026, 11, 1)
    assert s.ai_fx_margin == Decimal("0.05") and isinstance(s.ai_fx_margin, Decimal)
    assert s.ai_fx_max_age_days == 14


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("AI_USD_TO_EUR", "abc"),
        ("AI_USD_TO_EUR_AS_OF", "2026-13-01"),
        ("AI_FX_MARGIN", "five percent"),
        ("AI_FX_MAX_AGE_DAYS", "thirty"),
    ],
)
def test_malformed_fx_settings_fail(monkeypatch: pytest.MonkeyPatch, key: str, value: str) -> None:
    monkeypatch.setenv(key, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_explicit_zero_rate_is_kept_for_validation() -> None:
    # Only a blank string means unset: an invalid value is never silently dropped.
    assert Settings(ai_usd_to_eur=Decimal("0"), _env_file=None).ai_usd_to_eur == Decimal("0")


# --- Calendar link -----------------------------------------------


def test_calendar_settings_default_to_off() -> None:
    config = Settings(_env_file=None, calendar_ics_url="", calendar_ics_user_email="")
    assert config.calendar_ics_url == "" and config.calendar_ics_user_email == ""


@pytest.mark.parametrize("scheme", ["webcal", "webcals", "WEBCAL", "https"])
def test_calendar_link_becomes_https(scheme: str) -> None:
    config = Settings(
        _env_file=None,
        calendar_ics_url=f"  {scheme}://calendar.test/x.ics  ",
        calendar_ics_user_email=" me@example.com ",
    )
    assert config.calendar_ics_url == "https://calendar.test/x.ics"
    assert config.calendar_ics_user_email == "me@example.com"


def test_several_calendar_links_are_separated_by_spaces() -> None:
    config = Settings(
        _env_file=None,
        calendar_ics_url=" https://a.test/x.ics   webcal://b.test/y.ics?k=1,2 ",
        calendar_ics_user_email="me@example.com",
    )
    assert config.calendar_ics_url == "https://a.test/x.ics https://b.test/y.ics?k=1,2"


@pytest.mark.parametrize(
    "link",
    [
        "http://calendar.test/secret-token",
        "ftp://x/y",
        "calendar.test",
        "https://calendar.test/a http://calendar.test/secret-token",
    ],
)
def test_calendar_link_with_another_scheme_fails_without_echoing_it(link: str) -> None:
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, calendar_ics_url=link, calendar_ics_user_email="a@b.c")
    text = str(error.value)
    assert "CALENDAR_ICS_URL must be an https, webcal or webcals link." in text
    assert link not in text and "secret-token" not in text


def test_calendar_link_requires_an_email_and_never_shows_in_repr() -> None:
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, calendar_ics_url="https://calendar.test/secret-token")
    assert "CALENDAR_ICS_USER_EMAIL is required when CALENDAR_ICS_URL is set." in str(error.value)
    assert "secret-token" not in str(error.value)
    ok = Settings(
        _env_file=None,
        calendar_ics_url="https://calendar.test/secret-token",
        calendar_ics_user_email="a@b.c",
    )
    assert "secret-token" not in repr(ok)


# --- Mailbox -----------------------------------------------------

MAIL: dict[str, Any] = {
    "mail_imap_host": " imap.example.com ",
    "mail_username": "me@example.com",
    "mail_password": "mailbox-secret",
    "mail_user_email": "me@example.com",
}


def test_the_mailbox_is_off_by_default() -> None:
    assert not Settings(_env_file=None).mail_enabled
    ready = Settings(_env_file=None, **MAIL)
    assert ready.mail_enabled and ready.mail_imap_host == "imap.example.com"
    assert "mailbox-secret" not in repr(ready)


@pytest.mark.parametrize("missing", list(MAIL))
def test_a_mailbox_needs_all_its_settings(missing: str) -> None:
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, **(MAIL | {missing: ""}))
    assert "are required together" in str(error.value)
    assert "mailbox-secret" not in str(error.value)


def test_sending_needs_the_mailbox_and_its_address() -> None:
    ready = Settings(_env_file=None, mail_smtp_host=" smtp.example.com ", **MAIL)
    assert (ready.mail_smtp_host, ready.mail_smtp_port) == ("smtp.example.com", 465)
    for mailbox in ({}, MAIL | {"mail_username": "me"}):
        with pytest.raises(ValidationError, match="MAIL_SMTP_HOST needs"):
            Settings(_env_file=None, mail_smtp_host="smtp.example.com", **mailbox)


def test_the_role_of_the_database() -> None:
    # Compose passes an empty name while the application has no role of its own.
    assert Settings(postgres_user="", _env_file=None).postgres_user == "cielith"
    with pytest.raises(ValidationError, match="at least 16") as error:
        Settings(postgres_app_password="too-short", _env_file=None)
    assert "too-short" not in str(error.value)
