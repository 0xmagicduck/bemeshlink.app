"""The support team: five AI agents who answer the requests of support.py, and the mail, on their own (serve --support-team).

Code holds the route, the limits and the sending; each agent is one call to Claude with its own instructions. Everything they
do is a row in the support database (store.py), then a step the visitor sees on /support. ``cast.py`` has their
instructions, ``mind.py`` the budget and the calls, ``guard.py`` what may not leave, ``office.py`` the work, ``mail.py`` the mailbox,
``phone.py`` the telephone, ``google.py`` the publisher's notes, calendar and register in Google Workspace.
"""
from __future__ import annotations

import os
import re
import sys
from functools import cache
from pathlib import Path

from .. import assistant, support

AGENTS = {"lotte": "Lotte", "bram": "Bram", "ines": "Inès", "victor": "Victor", "nora": "Nora"}      # how each is written, by id
SPECIALISTS = ("bram", "ines", "victor")
PASSWORD_FILE = "/etc/brumesh/mail.key"
PHONE_FILE = "/etc/brumesh/phone.key"

# config.json, section "team"
DEFAULTS = {
    "enabled": True,
    "model": "opus-latest",        # as assistant.model
    "daily_usd": 5.0,              # hard limits, apart from Merle's
    "monthly_usd": 30.0,
    "case_usd": 1.0,               # for one pass of a request through the team
    "cases": 2,                    # requests handled at the same time
    "web": True,                   # Bram and Inès may ask the internet, through Anthropic, what no document answers
    "mail": {
        "address": "",             # of the mailbox that also receives requests; empty: the site only
        "imap": "imap.hostinger.com",
        "smtp": "smtp.hostinger.com",
        "folder": "Support",       # where its requests and their answers are filed
    },
    "phone": {
        "number": "",              # +32…, on which the team answers; empty: no telephone
        "model": "",               # as "model"; empty: the team's
        "max_minutes": 6,          # of a call
        "monthly_minutes": 200,    # of all calls
        "daily_calls": 8,          # of one caller; all those who hide their number are one
        "person": "",              # "12-21": the hours at which the owner's own telephone rings for who wants a person; empty: never
    },
    "google": {
        "enabled": False,          # the notes, the calendar and the register that deploy/google/setup.py made
        "hours": {},               # when the owner takes appointments: {"tue": "18:00-20:00"}; empty: never
        "minutes": 30,             # of an appointment
    },
}
NUMBER = re.compile(r"\+[1-9]\d{7,14}")
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def settings(cfg):
    given = cfg.get("team") or {}
    box = given.get("mail") or {}
    if not isinstance(box, dict):
        raise ValueError("team.mail must be an object")
    line = given.get("phone") or {}
    if not isinstance(line, dict):
        raise ValueError("team.phone must be an object")
    line = {name: value for name, value in line.items() if name != "telnyx_key"}       # before 2.104; refused, it would turn off the whole team
    suite = given.get("google") or {}
    if not isinstance(suite, dict):
        raise ValueError("team.google must be an object")
    conf = {**DEFAULTS, **given, "mail": {**DEFAULTS["mail"], **box}, "phone": {**DEFAULTS["phone"], **line}, "google": {**DEFAULTS["google"], **suite}}
    unknown = (set(conf) - set(DEFAULTS) | {f"mail.{name}" for name in set(box) - set(DEFAULTS["mail"])}
               | {f"phone.{name}" for name in set(line) - set(DEFAULTS["phone"])} | {f"google.{name}" for name in set(suite) - set(DEFAULTS["google"])})
    if unknown:
        raise ValueError(f"unknown team setting: {', '.join(sorted(unknown))}")
    for name in ("daily_usd", "monthly_usd", "case_usd", "cases"):
        if isinstance(conf[name], bool) or not isinstance(conf[name], int if name == "cases" else (int, float)) or not 0 < conf[name] < float("inf"):
            raise ValueError(f"team.{name} must be a positive number")
    if not isinstance(conf["web"], bool):
        raise ValueError("team.web must be true or false")
    if not all(isinstance(value, str) and (value or name == "address") for name, value in conf["mail"].items()):
        raise ValueError("team.mail: address, imap, smtp and folder must be text")
    if conf["mail"]["address"] and not ADDRESS.fullmatch(conf["mail"]["address"]):
        raise ValueError("team.mail.address must be a plain address, such as mail@example.org")
    line = conf["phone"]
    if not all(type(line[name]) is type(value) and (isinstance(value, str) or line[name] > 0) for name, value in DEFAULTS["phone"].items()) or line["max_minutes"] < 2:
        raise ValueError("team.phone: number, model and person must be text, the limits positive whole numbers, max_minutes 2 or more")
    if line["number"] and not NUMBER.fullmatch(line["number"]):
        raise ValueError("team.phone.number must be written as +3221234567")
    if line["person"] and not ((hours := re.fullmatch(r"(\d{1,2})-(\d{1,2})", line["person"])) and int(hours[1]) < int(hours[2]) <= 24):
        raise ValueError("team.phone.person must be two hours of one day, as 12-21")
    suite = conf["google"]
    if type(suite["enabled"]) is not bool or type(suite["minutes"]) is not int or not 10 <= suite["minutes"] <= 240 or not isinstance(suite["hours"], dict):
        raise ValueError("team.google: enabled must be true or false, minutes a whole number from 10 to 240, hours an object")
    from .google import ranges
    ranges(suite["hours"])
    return conf


def active(cfg):
    """Whether the team may work here: it needs the owner's room for what it leaves them, and Merle's key and tools. What the
    pages go by; ``serve`` also needs --support-team, which a rehearsal never gives."""
    try:
        return settings(cfg)["enabled"] is True and support.active(cfg) and assistant.active(cfg)
    except ValueError:      # the service refuses it too, and says why
        return False


def mail_password():
    """The mailbox's password, from the host and never from the configuration."""
    path = os.environ.get("MESHINSIGHT_MAIL_PASSWORD_FILE") or PASSWORD_FILE
    try:
        return Path(path).read_text(encoding="utf-8").strip() or None
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        _unreadable(path, type(exc).__name__)
        return None


@cache
def _unreadable(path, reason):
    """Said once per process: the owner did put a password there."""
    print(f"Support team: the password file {path} exists but cannot be read ({reason}), the mailbox stays off", file=sys.stderr, flush=True)


def phone_key():
    """What ElevenLabs shows when it calls our server, from the host; the two other secrets of the line derive from it (phone.derive)."""
    try:
        return Path(os.environ.get("MESHINSIGHT_PHONE_KEY_FILE") or PHONE_FILE).read_text(encoding="utf-8").strip() or None
    except (OSError, UnicodeDecodeError):       # cli.py says that the line stays closed
        return None


def mail_address(cfg):
    """The address the team answers, or None: not set, not valid, or without its password on this host."""
    try:
        address = settings(cfg)["mail"]["address"]
    except ValueError:
        return None
    return address if address and mail_password() else None


def workspace(cfg):
    """The section team.google where the pages have to speak of it, or None. As for the telephone, the configuration alone decides."""
    try:
        conf = settings(cfg)["google"]
    except ValueError:
        return None
    return conf if conf["enabled"] else None


def mail_off(conf):
    """Why the team has no mailbox, for /admin and so in French; None when the server alone knows (serve without --support-mail, a wrong folder)."""
    if not conf["mail"]["address"]:
        return "team.mail.address est vide dans config.json."
    return None if mail_password() else f"aucun mot de passe lisible dans {os.environ.get('MESHINSIGHT_MAIL_PASSWORD_FILE') or PASSWORD_FILE}."
