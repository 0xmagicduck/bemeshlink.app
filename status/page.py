"""The page, drawn here in three languages from a snapshot of the store. It reads whole without JavaScript, which only adds
the time travel in the strips and the refresh (static/page.js)."""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

from .probes import AGES, DEGRADED, DOWN, OK, SERVICES, SLOW
from .store import MISSED, PERIOD, STEP, STEPS, ZONE

HERE = Path(__file__).parent
WORDS = json.loads((HERE / "words.json").read_text(encoding="utf-8"))
ORIGIN = "https://status.bemeshlink.app"
STATES = ("ok", "degraded", "down", "unknown")
UNKNOWN = 3
FONTS = HERE.parent / "meshinsight/web/vendor"
ASSETS = {name: (path.read_bytes(), kind) for name, path, kind in (
    ("page.css", HERE / "static/page.css", "text/css; charset=utf-8"),
    ("page.js", HERE / "static/page.js", "text/javascript; charset=utf-8"),
    ("archivo-text.woff2", FONTS / "archivo-text.woff2", "font/woff2"),
    ("archivo-titles.woff2", FONTS / "archivo-titles.woff2", "font/woff2"),
    ("favicon.svg", HERE.parent / "meshinsight/web/favicon.svg", "image/svg+xml"))}
VERSION = hashlib.sha256(b"".join(body for body, _ in ASSETS.values())).hexdigest()[:12]     # in every address: they are cached for a year


def number(words, value, digits=0):
    return f"{value:.{digits}f}".replace(".", words["decimal"])


def percent(words, value):
    """Rounded down: a day with a failure never reads 100 %."""
    return ("100" if value >= 100 else number(words, math.floor(value * 100) / 100, 2)) + words["percent"]


def duration(words, seconds):
    if seconds < 60:
        return f"{int(seconds)} s"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min"
    if minutes < 2880:
        return f"{minutes // 60} {words['hours']} {minutes % 60:02d}"
    return f"{number(words, minutes / 1440, 1)} {words['days']}"


def reading(words, service, value):
    """A service's figure in its own unit."""
    if value is None:
        return ""
    if service in AGES:
        return duration(words, value)
    return f"{round(value)} ms" if value < 1000 else f"{number(words, value / 1000, 1)} s"


def day_name(words, day, year=False):
    return f"{words['first_day'] if day.day == 1 else day.day} {words['months'][day.month - 1]}" + (f" {day.year}" if year else "")


def moment(words, ts, now):
    at, today = datetime.fromtimestamp(ts, ZONE), datetime.fromtimestamp(now, ZONE).date()
    clock = f"{at:%H:%M}"
    if at.date() == today:
        return clock
    return f"{words['yesterday'] if at.date() == today - timedelta(days=1) else day_name(words, at.date())} {clock}"


def height(service, value):
    """Of a step that went well, on 24: the square root of a duration, which spreads the usual ones, or an age against its limit."""
    if value is None:
        return 2
    part = value / AGES[service] if service in AGES else math.sqrt(value / SLOW)
    return round(2 + 15 * min(part, 1), 1)


def bars(cells, count):
    """The marks of one strip: ``cells`` are (state, height). One path per state."""
    paths = [""] * 4
    for n, (state, tall) in enumerate(cells):
        paths[state] += f"M{n + .16:.2f} 24v-{tall}h.68v{tall}z"
    drawn = "".join(f'<path class="is-{STATES[state]}" d="{d}"/>' for state, d in enumerate(paths) if d)
    return f'<svg class="strip" viewBox="0 0 {count} 24" preserveAspectRatio="none" aria-hidden="true">{drawn}</svg>'


def mark(state):
    return f'<i class="mark is-{STATES[state]}" aria-hidden="true"></i>'


def worst(counts):
    return max(state for state in range(3) if counts[state])


def strips(words, name, rows, labels, ticks, now, back, pick, legend, abouts=False):
    """Every service over the same span: ``rows`` are (service, state, figure, strip cells, text of each cell)."""
    count = len(labels)
    axis = "".join(f'<text x="{100 * at / count:.2f}%" y="12"{" class=is-late" if at > .55 * count else ""}>{escape(text)}</text>' for at, text in ticks)
    items = "".join(
        f'<li><span class="name">{mark(state)}<span class="hide">{words["states"][state]}</span><b>{words["names"][service]}</b>'
        f'{"<small>" + words["abouts"][service] + "</small>" if abouts else ""}</span>{bars(cells, count)}<span class="figure">{escape(figure)}</span></li>'
        for service, state, figure, cells, _ in rows)
    data = {"labels": labels, "cells": [[[cell[0], text] for cell, text in zip(cells, texts)] for _, _, _, cells, texts in rows],
            "names": [words["names"][row[0]] for row in rows], "states": words["states"]}
    key = "".join(f'<li><svg viewBox="0 0 3 24" preserveAspectRatio="none" aria-hidden="true"><path class="is-{STATES[state]}" d="'
                  + "".join(f"M{n + .16:.2f} 24v-{tall}h.68v{tall}z" for n, tall in enumerate(talls)) + f'"/></svg>{escape(text)}</li>'
                  for state, (text, talls) in enumerate(zip(legend, ((6, 9, 5), (20,) * 3, (24,) * 3, (1.5,) * 3))))
    return f"""<div class="strips" id="{name}">
<div class="scale"><svg class="axis" aria-hidden="true">{axis}<text x="100%" y="12" text-anchor="end">{escape(labels[-1])}</text></svg>
<span class="when" data-now="{escape(now)}">{escape(now)}</span></div>
<div class="plot"><ul>{items}</ul><i class="cursor" hidden></i>
<input type="range" min="0" max="{count - 1}" value="{count - 1}" aria-label="{escape(pick)}" hidden></div>
<div class="under"><ul class="key">{key}</ul><button type="button" class="back" hidden>{escape(back)}</button></div>
<script type="application/json">{json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", chr(92) + "u003c")}</script>
</div>"""


def last_day(words, shot):
    first, services = shot["first"], shot["services"]
    labels = [moment(words, first + n * STEP, shot["now"]) for n in range(STEPS - 1)] + [words["now"]]
    ticks = [(n, f"{at:%H:%M}") for n in range(STEPS - 20)
             if (at := datetime.fromtimestamp(first + n * STEP, ZONE)).hour % 6 == 0 and at.minute == 0]
    rows = []
    for service in SERVICES:
        found, cells, texts = services[service], [], []
        for cell in found["strip"]:
            state = UNKNOWN if cell is None else worst(cell)
            cells.append((state, (height(service, cell[3]) if state == OK else 20 if state == DEGRADED else 24) if cell else 1.5))
            texts.append(words["states"][UNKNOWN] if cell is None else reading(words, service, cell[3]) or words["states"][OK] if state == OK
                         else words["bad_minutes"][state].format(n=cell[state] * PERIOD // 60))
        state = UNKNOWN if found["state"] is None else found["state"]
        figure = reading(words, service, found["value"]) if state in (OK, DEGRADED) else ""
        rows.append((service, state, figure or words["states"][state], cells, texts))
    return strips(words, "last-day", rows, labels, ticks, words["reading"], words["back"], words["pick_hour"], words["legend"], abouts=True)


def last_days(words, shot):
    dates = [date.fromisoformat(d) for d in shot["dates"]]
    labels = [day_name(words, d) for d in dates[:-1]] + [words["today"]]
    ticks = [(n, words["months"][d.month - 1]) for n, d in enumerate(dates[:-14]) if d.day == 1]
    rows = []
    for service in SERVICES:
        found, cells, texts = shot["services"][service], [], []
        for counts in found["days"]:
            state = UNKNOWN if counts is None else worst(counts)
            cells.append((state, (7, 16, 24, 1.5)[state]))
            texts.append(words["states"][UNKNOWN] if counts is None else percent(words, 100 * (1 - counts[DOWN] / sum(counts))))
        state = UNKNOWN if found["state"] is None else found["state"]
        rows.append((service, state, "–" if found["uptime"] is None else percent(words, found["uptime"]), cells, texts))
    return strips(words, "last-days", rows, labels, ticks, words["overall"], words["back_days"], words["pick_day"], words["legend_days"])


def reason(words, incident):
    word, _, code = (incident["reason"] or "content").partition(":")
    return words["reasons"][f"late:{incident['service']}" if word == "late" else word].format(code=code)


def verdict(words, shot, stopped):
    """(state, headline, details as HTML)."""
    if shot["last"] is None:
        return UNKNOWN, words["first"], f"<p>{words['first_detail']}</p>"
    if stopped:
        return UNKNOWN, words["stopped"], f"<p>{words['stopped_detail'].format(time=moment(words, shot['last'], shot['now']))}</p>"
    services = shot["services"]
    troubles = {state: [s for s in SERVICES if services[s]["state"] == state] for state in (DOWN, DEGRADED)}
    unknown = [words["names"][s] for s in SERVICES if services[s]["state"] is None]
    state = DOWN if troubles[DOWN] else DEGRADED if troubles[DEGRADED] else OK
    missing = f"<p>{words['unmeasured'].format(names=', '.join(unknown))}</p>" if unknown else ""
    if state == OK:
        return OK, words["most"] if unknown else words["all"], missing or f"<p>{words['calm'].format(n=len(SERVICES))}</p>"
    named = troubles[state]
    title = (words["site_down"] if "site" in troubles[DOWN] else
             words["one"][state].format(name=words["names"][named[0]]) if len(named) == 1 else words["many"][state].format(n=len(named)))
    lines = "".join(
        f"<li>{mark(level)}<span class='hide'>{words['states'][level]}</span><b>{words['names'][s]}</b> <span>{reason(words, i)}, {words['since'].format(time=moment(words, i['start'], shot['now']))}</span></li>"
        for level in (DOWN, DEGRADED) for s in troubles[level] if (i := services[s]["incident"]))
    return state, title, f'<ul class="troubles">{lines}</ul>{missing}'


def together(found):
    """Services that failed and came back at the same time, for the same reason, are one incident to a reader."""
    groups = []
    for incident in found:
        for group in groups:
            first = group[0]
            if ((incident["state"], incident["reason"]) == (first["state"], first["reason"]) and incident["reason"] != "late"
                    and abs(incident["start"] - first["start"]) <= 2 * PERIOD
                    and (incident["end"] is None) == (first["end"] is None) and abs((incident["end"] or 0) - (first["end"] or 0)) <= 2 * PERIOD):
                group.append(incident)
                break
        else:
            groups.append([incident])
    return groups


def incidents(words, shot):
    if not shot["incidents"]:
        return '<p class="none">' + (words["none"].format(date=day_name(words, date.fromisoformat(max(shot["since"], shot["dates"][0])), True))
                                     if shot["since"] else words["no_history"]) + "</p>"
    items = ""
    for group in together(shot["incidents"]):
        first = {**group[0], "start": min(i["start"] for i in group), "end": max(i["end"] or 0 for i in group) or None}
        names = ", ".join(words["names"][s] for s in SERVICES if s in {i["service"] for i in group})
        until = words["ongoing"] if first["end"] is None else moment(words, first["end"], shot["now"])
        if first["end"] and datetime.fromtimestamp(first["start"], ZONE).date() == datetime.fromtimestamp(first["end"], ZONE).date():
            until = f"{datetime.fromtimestamp(first['end'], ZONE):%H:%M}"
        items += (f'<li>{mark(first["state"])}<span class="hide">{words["states"][first["state"]]}</span><b>{names}</b><span class="what">{reason(words, first)}</span>'
                  f'<span class="span">{moment(words, first["start"], shot["now"])} – {until}</span>'
                  f'<span class="figure">{duration(words, (first["end"] or shot["now"]) - first["start"])}</span></li>')
    return f'<ol class="incidents">{items}</ol>'


def render(shot, lang):
    words = WORDS[lang]
    stopped = shot["last"] is not None and shot["now"] - shot["last"] > MISSED
    state, title, details = verdict(words, shot, stopped)
    languages = "".join(f'<a href="{w["path"]}" lang="{code}" hreflang="{code}"{" aria-current=page" if code == lang else ""}>{code.upper()}</a>'
                        for code, w in WORDS.items())
    alternates = "".join(f'<link rel="alternate" hreflang="{code}" href="{ORIGIN}{w["path"]}">' for code, w in WORDS.items())
    age = "" if shot["last"] is None else (
        f'<p class="fresh" data-age="{shot["now"] - shot["last"]}" data-measured="{escape(words["measured"])}" data-stale="{escape(words["stale"])}" '
        f'data-limit="{MISSED}">{words["stale" if stopped else "measured"].format(age=duration(words, shot["now"] - shot["last"]))}</p>')
    since = words["from"].format(date=day_name(words, date.fromisoformat(shot["since"]), True)) if shot["since"] else ""
    asset = f"/static/{VERSION}/"
    return f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#000000">
<title>{escape(title)} | BeMeshLink {words["page"]}</title>
<meta name="description" content="{escape(words["description"])}">
<meta property="og:title" content="{escape(title)}"><meta property="og:site_name" content="BeMeshLink"><meta property="og:description" content="{escape(words["description"])}">
<link rel="canonical" href="{ORIGIN}{words["path"]}">{alternates}
<link rel="icon" href="{asset}favicon.svg">
<link rel="preload" href="{asset}archivo-titles.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{asset}page.css">
<script src="{asset}page.js" defer></script>
</head>
<body>
<a class="skip" href="#content">{words["skip"]}</a>
<header><a class="brand" href="{words["site"]}"><img src="{asset}favicon.svg" width="32" height="32" alt="">BeMeshLink</a><span class="here">{words["page"]}</span>
<nav aria-label="{words["language"]}">{languages}</nav></header>
<main id="content" tabindex="-1">
<section class="slab" data-measure="{shot["last"] or 0}">
<div class="verdict is-{STATES[state]}">{mark(state)}<h1>{escape(title)}</h1><div class="details">{details}</div></div>
<div class="heading"><h2>{words["last_day"]}</h2>{age}</div>
{last_day(words, shot)}
</section>
<section><div class="heading"><h2>{words["last_days"]}</h2><p>{since}</p></div>
{last_days(words, shot)}</section>
<section><h2>{words["incidents"]}</h2>{incidents(words, shot)}</section>
<section class="method"><h2>{words["method"]}</h2><div>{"".join(f"<p>{rule}</p>" for rule in words["rules"])}</div></section>
</main>
<p class="hide" role="status"></p>
<footer><span>{words["elsewhere"]}</span><a href="{words["network"]}">{words["to_network"]}</a><a href="{words["support"]}">{words["to_support"]}</a></footer>
</body>
</html>
"""
