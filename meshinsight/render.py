"""Render the dashboard: one HTML file carrying the report, and beside it in vendor/ the scripts it loads."""
from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import shutil
import time
from os import environ
from urllib.parse import quote, urlsplit
from datetime import datetime, timezone
from pathlib import Path

from .api import INCIDENTS_FEED, MCP_PATH, PREFIX, openapi
from .assistant import NAME as MERLE, active as assistant_active
from .belgium import DOMAIN, PORTAL, REGIONS
from .config import DEFAULT_CONFIG, data_credits, enabled_sources, local_broker, source_label
from .summary import declared, important_out, silent_from, verdict

WEB = Path(__file__).with_name("web")
DEFAULT_LEGAL = DEFAULT_CONFIG["legal"]   # the owner placeholders of the privacy page, listed once
# What the dashboard loads on demand, served beside index.html (cli.py copies them) and kept for good by browsers and
# the edge (mesh.caddy: @vendor): a file that changes takes the next number.
# MapLibre's CSP build runs its worker from a file, as the production policy allows no blob: worker.
MAP_ASSETS = {"maplibre": "vendor/maplibre-gl-5.24.2-csp.js", "worker": "vendor/maplibre-gl-5.24.2-csp-worker.js",
              "pmtiles": "vendor/pmtiles-4.5.0.js", "ground": "vendor/belgium-ground-1.bin", "repeater": "vendor/repeater-1.bin",
              "scenery": "vendor/scenery-1.bin", "festive": "vendor/festive-1.bin", "movers": "vendor/movers-1.bin", "landmarks": "vendor/landmarks-1.bin",
              "film": "vendor/message-journey-1.mp4", "filmTall": "vendor/message-journey-tall-1.mp4",
              "filmPoster": "vendor/message-journey-1.webp", "filmTallPoster": "vendor/message-journey-tall-1.webp"}
# The office of the support page (render_support), published beside the same way. A file that is missing is left out: the
# page then stays a still picture and its text.
OFFICE = {name: f"vendor/{file}" for name, file in json.loads((WEB / "office.json").read_text(encoding="utf-8")).items()
          if (WEB / "vendor" / file).is_file()}
OFFICE_SCRIPT = WEB / "app" / "office.js"    # built from frontend/src/pages/office
PHONE = sorted(f"vendor/{file.name}" for file in (WEB / "vendor").glob("phone-*.mp3"))      # what the gate of the telephone plays (team/phone.py)


def theme_css(font: bool = True) -> str:
    """Shared tokens and base rules, with the Archivo face (SIL OFL, web/vendor) embedded so
    every page stays a single file. The dashboard sets its own faces (fonts_css) and leaves it out."""
    css = (WEB / "theme.css").read_text(encoding="utf-8")
    if not font:
        return re.sub(r"@font-face \{[^}]*\}\s*", "", css, count=1)
    return css.replace("__ARCHIVO__", base64.b64encode((WEB / "vendor" / "archivo.woff2").read_bytes()).decode("ascii"))


# The dashboard's faces (SIL OFL, subset to Latin, web/vendor): Archivo, variable in weight and width,
# sets everything; B612 Mono only sets public keys and code.
FONTS = (("Chirp", "archivo.woff2", "100 900;font-stretch:62% 125%"), ("Chirp Key", "b612-mono.woff2", "400"))


def fonts_css() -> str:
    return "".join(
        f'@font-face{{font-family:"{family}";src:url(data:font/woff2;base64,'
        f'{base64.b64encode((WEB / "vendor" / name).read_bytes()).decode("ascii")}) format("woff2");'
        f"font-weight:{weight};font-style:normal;font-display:swap}}" for family, name, weight in FONTS)


# A page opened from a chat, often on a phone, carries 33 KB of letters in place of 90: Latin-1, the titles in one weight and
# width, the text in one width. Made from archivo.woff2 with fontTools: varLib.instancer wght=750 wdth=125 for the titles,
# wght=400:750 wdth=100 for the text, then pyftsubset (kern, and tnum for the text). They are inline, so ready at once:
# "block" spares the flash of another face.
TITLE_FACE, TEXT_FACE = (
    f'@font-face{{font-family:"{family}";font-weight:{weight};font-display:block;src:url(data:font/woff2;base64,'
    + base64.b64encode((WEB / "vendor" / name).read_bytes()).decode("ascii") + ') format("woff2")}'
    for family, weight, name in (("Chirp Titles", "650 900", "archivo-titles.woff2"), ("Chirp", "400 750", "archivo-text.woff2")))
SMALL_FACES = TITLE_FACE + TEXT_FACE + ':root{--titles:"Chirp Titles"}'


def _figure(value, lang, digits=0):
    """A figure as the dashboard's Intl formatter writes it (fr-BE groups with U+202F, nl-BE with a dot)."""
    if value is None:
        return "—"
    text = f"{value:,.{digits}f}"
    group = {"fr": "\u202f", "nl": "."}.get(lang)
    return text.replace(",", "\0").replace(".", ",").replace("\0", group) if group else text


def _percent(value, lang):
    if value is None:
        return "—"
    whole = int(value * 100 + 0.5)
    return f"{whole}\u00a0%" if lang == "fr" else f"{whole}%"   # Intl fr-BE: no-break space


HOME_LEVELS = {"ok": "The network is working well", "partly": "The network is working, except in places", "warn": "The network is working, with some problems", "bad": "The network is badly disrupted"}
HOME_OUTAGES = 4


def followed_out(report):
    """The followed repeaters whose outage is declared, the latest to go silent first: the open ones of
    /statut (pages.py), as frontend/src/lib/relays.ts (outOf) counts them."""
    now = report["meta"]["generated"]
    return sorted((n for n in report.get("nodes") or [] if n.get("region") and n.get("status") != "retired"
                   and n.get("measurable") is not False and declared(n)), key=lambda n: (-silent_from(n, now), n["pk"]))


def by_importance(nodes):
    """The outages the home lists: those that matter most (frontend/src/lib/relays.ts: byImportance)."""
    return sorted(nodes, key=lambda n: (-(n.get("importance") or 0), n["pk"]))


def _home_sentence(report, tr, lang):
    """What the light rests on, sentence by sentence, with the words of frontend/src/lib/outages.ts."""
    s, out, worst = report.get("summary") or {}, followed_out(report), len(important_out(report))
    if not s:
        return ""
    probable = sum(n["status"] != "down" for n in out)
    fill = lambda text, *values: tr(text).format(*values)
    up, total = (s.get("repeaters_followed_up", s.get("repeaters_up")), s.get("repeaters_followed", s.get("repeaters_in_service")))
    lead = "" if not worst else tr("One important repeater is down.") if worst == 1 else fill("{0} important repeaters are down.", worst)
    parts = [fill("{0} of {1} followed repeaters are up.", _figure(up, lang), _figure(total, lang)),
             tr("None is down.") if not out else tr("One is down.") if len(out) == 1
             else fill("{0} are down, one of them likely.", len(out)) if probable == 1
             else fill("{0} are down, {1} of them likely.", len(out), probable) if probable else fill("{0} are down.", len(out))]
    doubt = (total or 0) - (up or 0) - len(out)          # neither up nor out: the three add up to the total
    if doubt > 0:
        parts.append(tr("One is uncertain.") if doubt == 1 else fill("{0} are uncertain.", doubt))
    if "traffic_low" in s.get("reasons", ()):
        parts.append(fill("Relayed traffic is at {0} of its usual level.", _percent(s["flow_ratio"], lang)))
    if "low_score" in s.get("reasons", ()):
        parts.append(tr("The health score is unusually low."))
    rest = " ".join(parts)
    return f'<b>{lead}</b> <span class="max-lg:hidden">{rest}</span>' if lead else rest     # a phone reads the first one


def _home_first_paint(report, messages, lang):
    """The verdict, its reasons, the latest outages and the figures of the home view, written into the page so
    they paint before the report (several MB) has arrived and been parsed; the React home
    (frontend/src/views/home) then draws them with the same words and figures."""
    tr = lambda text: html.escape(messages.get(text, text), quote=False)
    s = report.get("summary") or {}
    level = verdict(report)
    level = level if level in HOME_LEVELS else "warn"
    people = s.get("coverage_people")
    findings = "".join(f"<li>{html.escape(n.get('name') or n['pk'][:8])}</li>" for n in by_importance(followed_out(report))[:HOME_OUTAGES]) if s else ""
    return {
        "__HOME_LEVEL__": level,
        "__HOME_STATE__": tr(HOME_LEVELS[level]) if s else "",
        "__HOME_SENTENCE__": _home_sentence(report, tr, lang),
        "__HOME_UP__": _figure(s.get("repeaters_followed_up", s.get("repeaters_up")), lang),
        "__HOME_IN_SERVICE__": _figure(s.get("repeaters_followed", s.get("repeaters_in_service")), lang),
        "__HOME_COVERAGE__": _percent(people if people is not None else s.get("coverage_share"), lang),
        "__HOME_TRAFFIC__": _percent(s.get("flow_ratio"), lang),
        "__HOME_FINDINGS__": findings,
    }


def icon_uri() -> str:
    return "data:image/svg+xml," + quote((WEB / "favicon.svg").read_text(encoding="utf-8").strip())


def _script_json(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).replace(
        "<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _localize_template(template, messages):
    def translated(match):
        value = match["text"]
        key = html.unescape(value.strip())
        if key not in messages:
            return match.group()
        start, end = match.span("text")
        offset = match.start()
        left = value[:len(value) - len(value.lstrip())]
        right = value[len(value.rstrip()):]
        return match.group()[:start - offset] + left + html.escape(messages[key]) + right + match.group()[end - offset:]

    def markup(part):
        return re.sub(r'(>)(?P<text>[^<>]+)(<)', translated, re.sub(
            r'\b(?:alt|aria-label|title|placeholder|content|data-copied|data-failed)="(?P<text>[^"]+)"', translated, part))

    # only the markup: a script (the dashboard's whole bundle) carries its own translations
    parts = re.split(r"(<script\b[^>]*>.*?</script>)", template, flags=re.S)
    return "".join(part if i % 2 else markup(part) for i, part in enumerate(parts))


# Dashboard languages: label in the language itself, page and PWA manifest. French is the default page.
LANGUAGES = {"fr": ("Français", "index.html", "manifest.webmanifest"),
             "nl": ("Nederlands", "index.nl.html", "manifest.nl.webmanifest"),
             "en": ("English", "index.en.html", "manifest.en.webmanifest")}

HOMES = {"fr": "/", "nl": "/nl", "en": "/en"}      # the same pages at the addresses the national site serves


def _languages(lang, national):
    """The dashboard in the other languages, for the header and the menu."""
    return [{"code": code, "href": HOMES[code] if national else page, "label": name} for code, (name, page, _) in LANGUAGES.items() if code != lang]


# Report fields the dashboard (frontend/src) never reads; report.json keeps them for the API, MCP and downloads.
UNREAD = {"nodes": ("days7", "adverts_seen", "own_tx_24h", "sig_bad", "known7_h", "location_estimate"),
          "edges": ("prediction_source", "last_h")}
SHOWN = 200  # rows the validation view lists per table: the lists are already sorted and it shows their head
# section: (lists capped to SHOWN, keys dropped)
SECTION_TRIM = {"delivery": (("links", "emitters"), ("paths",)), "airtime_accounting": (("repeaters",), ()),
                "link_margins": (("links",), ()), "evidence_layers": ((), ("declared",))}


def dashboard_view(report: dict) -> dict:
    """The report as the dashboard reads it, embedded in index*.html and published packed (pack) as dashboard.v2.json,
    plain as dashboard.json for pages opened before 2.72: the whole report.json (8 MB) is too heavy for a phone in
    the field. Idempotent; leaves the report as is."""
    view = dict(report)
    for key, unread in UNREAD.items():
        if isinstance(rows := report.get(key), list):
            view[key] = [{k: v for k, v in row.items() if k not in unread} for row in rows]
    for key, (capped, dropped) in SECTION_TRIM.items():
        if isinstance(section := report.get(key), dict):
            view[key] = {k: v[:SHOWN] if k in capped and isinstance(v, list) else v
                         for k, v in section.items() if k not in dropped}
    return view


KEY = re.compile(r"[0-9a-f]{64}")
# What the page's first screens read (the home, the map, a repeater's sheet): embedded before the app, which starts
# as soon as it has it. Every other section follows the app and joins REPORT once parsed (frontend/src/lib/page.ts).
FIRST_SECTIONS = ("meta", "summary", "nodes", "edges", "observers", "areas", "traffic", "resilience", "evidence_layers",
                  "coverage")
LATE_KEYS = {"coverage": ("main", "learned")}   # parts of a first section that can wait
# Heavy grids in files of their own, fetched when something draws or computes with them (page.ts: usePart).
PARTS = {"grid": {"coverage": ("grid",)},
         "reach": {"coverage": ("clutter", "field"), "planner": ("terrain", "coverage")}}


def pack(view: dict) -> dict:
    """The same document without its repetitions, for the page and dashboard.v2.json: {"~": keys, "view": …}.
    A public key met more than once becomes "~<index in keys>", a list of objects becomes {"~": names, "c": columns}
    ("~" where a row lacks the field), and a real string starting with "~" gets a second one. Lossless:
    frontend/src/lib/logic/pack.js undoes it."""
    seen: dict[str, int] = {}

    def count(x):
        if isinstance(x, str):
            if KEY.fullmatch(x):
                seen[x] = seen.get(x, 0) + 1
        elif isinstance(x, dict):
            for k, v in x.items():
                count(k)
                count(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                count(v)

    count(view)
    keys = [k for k, n in seen.items() if n > 1]
    index = {k: f"~{i}" for i, k in enumerate(keys)}

    def text(s):
        return index.get(s) or ("~" + s if isinstance(s, str) and s.startswith("~") else s)

    def encode(x):
        if isinstance(x, str):
            return text(x)
        if isinstance(x, dict):
            return {text(k): encode(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            if len(x) > 3 and all(isinstance(row, dict) and row and all(isinstance(k, str) for k in row)
                                       for row in x):
                names = list(dict.fromkeys(k for row in x for k in row))
                return {"~": [text(k) for k in names], "c": [[encode(row[k]) if k in row else "~" for row in x] for k in names]}
            return [encode(v) for v in x]
        return x

    return {"~": keys, "view": encode(view)}


def split_view(packed: dict) -> tuple[dict, dict, dict]:
    """(what the page embeds before the app, the sections that follow it, the PARTS published beside the page):
    "late" tells the app to expect the second."""
    first, late, parts = {}, {}, {}
    for name, section in packed["view"].items():
        if isinstance(section, dict):
            for part, wanted in PARTS.items():
                if taken := {k: section[k] for k in wanted.get(name, ()) if k in section}:
                    parts.setdefault(part, {})[name] = taken
                    section = {k: v for k, v in section.items() if k not in taken}
        if name not in FIRST_SECTIONS:
            late[name] = section
            continue
        waits = LATE_KEYS.get(name, ()) if isinstance(section, dict) else ()
        if rest := {k: section[k] for k in waits if k in section}:
            late[name] = rest
            section = {k: v for k, v in section.items() if k not in waits}
        first[name] = section
    return {"~": packed["~"], "late": bool(late), "view": first}, late, parts


VENDOR_KEPT_S = 2 * 86400   # a page opened before the last analysis still finds its files
HASHED = re.compile(r"-1\.[0-9a-f]{12}\.js")


def _hashed(name: str, script: str) -> str:
    return f"vendor/{name}-1.{hashlib.sha256(script.encode()).hexdigest()[:12]}.js"


def _vendor(folder: Path, name: str, script: str) -> str:
    """Write a script to vendor/ under a name that follows its content, so that browsers and the edge keep it for good
    (mesh.caddy: @vendor). Returns its address."""
    path = _hashed(name, script)
    (folder / "vendor").mkdir(exist_ok=True)
    (folder / path).write_text(script, encoding="utf-8")
    return path


def publish_vendor(stage: Path, out: Path):
    """Move what render() wrote to stage/vendor beside the published pages, before the pages that name it, with the
    licences of all that is published there or built into the pages."""
    for file in (WEB / "app" / "licenses.txt", *(WEB / "vendor").glob("*-LICENSE.txt"), *(WEB / "vendor").glob("*-OFL.txt")):
        shutil.copyfile(file, stage / "vendor" / file.name)
    (out / "vendor").mkdir(exist_ok=True)
    for file in (stage / "vendor").iterdir():
        file.replace(out / "vendor" / file.name)
    for file in (out / "vendor").iterdir():
        if HASHED.search(file.name) and file.stat().st_mtime < time.time() - VENDOR_KEPT_S:
            file.unlink(missing_ok=True)


BOARDS = {      # community board -> its title, and what it is
    "fr": {"workers": ("Calculateurs bénévoles", "Les machines de bénévoles qui calculent la carte de couverture, et ce qu'elles font en ce moment."),
           "compute": ("Classement calcul", "Qui calcule la carte de couverture, et combien."),
           "wardrive": ("Classement wardriving", "Qui mesure le réseau sur le terrain, et combien de mailles.")},
    "nl": {"workers": ("Vrijwillige rekenaars", "De machines van vrijwilligers die de dekkingskaart berekenen, en wat ze nu doen."),
           "compute": ("Ranglijst rekenwerk", "Wie de dekkingskaart berekent, en hoeveel."),
           "wardrive": ("Ranglijst wardriving", "Wie het netwerk op het terrein meet, en hoeveel vakken.")},
    "en": {"workers": ("Volunteer workers", "The volunteers' machines that compute the coverage map, and what they are doing now."),
           "compute": ("Compute leaderboard", "Who computes the coverage map, and how much."),
           "wardrive": ("Wardriving leaderboard", "Who measures the network in the field, and how many cells.")}}


def community_path(path, lang):
    return path if lang == "fr" else f"{path}?lang={lang}"


def _shell_links(region_meta, lang):
    """Menu links that depend on the deployment: support, the ideas board, the community leaderboards, the BBS."""
    links = []
    if region_meta.get("code") == "be":
        links += [{"href": f"/{STATUS_PAGES[lang]}", "label": SHELL[lang]["status"]}, {"href": f"/{GUIDE_PAGES[lang]}", "label": SHELL[lang]["guide"]}]
        if region_meta.get("support_page"):     # the requests are open on this deployment (support.active)
            links.append({"href": SUPPORT_PAGES[lang], "label": "Support"})
        from .compute.community import PAGES, enabled
        boards = enabled()
        if environ.get("BEMESH_FEEDBACK") == "1":   # the ideas and bugs board (feedback.py), served by the same origin
            links.append({"href": {"fr": "/idees", "nl": "/ideeen", "en": "/ideas"}[lang],
                          "label": {"fr": "Idées et bugs", "nl": "Ideeën en bugs", "en": "Ideas and bugs"}[lang]})
        if environ.get("BEMESH_IMAGES") == "1":     # images shared by link (images.py), served by the same origin
            links.append({"href": {"fr": "/partage", "nl": "/delen", "en": "/share"}[lang],
                          "label": {"fr": "Partager une image", "nl": "Een afbeelding delen", "en": "Share an image"}[lang]})
        links += [{"href": community_path(url, lang), "label": BOARDS[lang][board][0]} for url, board in PAGES.items() if board in boards]
        if region_meta.get("channels"):     # config channels.enabled
            from .channels import PAGES as CHANNEL_PAGES
            links.append({"href": CHANNEL_PAGES[lang], "label": {"fr": "Canaux", "nl": "Kanalen", "en": "Channels"}[lang]})
        if region_meta.get("tropo"):        # config tropo.enabled
            links.append({"href": TROPO_PAGES[lang], "label": {"fr": "Prévision tropo", "nl": "Tropo-voorspelling", "en": "Tropo forecast"}[lang]})
        links.append({"href": SOLAR_PAGES[lang], "label": {"fr": "Soleil d’un nœud solaire", "nl": "Zon voor een zonnenode", "en": "Sun for a solar node"}[lang]})
        links.append({"href": FLASH_PAGES[lang],
                      "label": {"fr": "Installer sur un T-Deck", "nl": "Installeren op een T-Deck", "en": "Install on a T-Deck"}[lang]})
        if region_meta.get("node_page"):    # hide, export or erase one's own node (mynode.py), config privacy.self_service
            from .mynode import PAGES as NODE_PAGES
            links.append({"href": NODE_PAGES[lang], "label": NODE_TITLES[lang]})
        if region_meta.get("repeater_page"):    # claim and describe one's own repeater (repeaters.py), config repeaters.enabled
            links.append({"href": {"fr": "/mon-repeteur", "nl": "/mijn-repeater", "en": "/my-repeater"}[lang],
                          "label": {"fr": "Mon répéteur", "nl": "Mijn repeater", "en": "My repeater"}[lang]})
    bbs = region_meta.get("bbs_url") or ""
    if bbs.startswith("https://"):  # optional link to the separate BBS service, off unless configured
        links.append({"href": bbs, "label": "BBS"})
    links.append({"href": PRIVACY_PAGES[lang], "label": PRIVACY_TITLES[lang]})
    return links


def _about_links(region_meta, lang):
    """The pages the national home names in plain links: a crawler follows no # and opens no menu. Empty elsewhere."""
    if region_meta.get("code") != "be":
        return []
    named = {f"/{STATUS_PAGES[lang]}", f"/{GUIDE_PAGES[lang]}", TROPO_PAGES[lang], SOLAR_PAGES[lang], FLASH_PAGES[lang]}
    return [link for link in _shell_links(region_meta, lang) if link["href"] in named] + [
        {"href": API_PAGES[lang], "label": SHELL[lang]["api"]}, {"href": SERVICES_PAGES[lang], "label": SHELL[lang]["services"]}]


ABOUT = ("What this site shows",
         "BeMeshLink is the live map and health report of the Belgian MeshCore network, a LoRa radio mesh run by volunteers. It shows which repeaters are up, where there is radio coverage and what is down, from the packets that observers receive.")


def _home_about(links, messages):
    """What the site is and where it leads, as the React home says it (frontend/src/views/home: About)."""
    if not links:
        return ""
    title, text = (html.escape(messages.get(said, said), quote=False) for said in ABOUT)
    ways = "".join(f'<li><a href="{link["href"]}">{html.escape(link["label"])}</a></li>' for link in links)
    return f'<section class="first-paint-about"><h2>{title}</h2><p>{text}</p><ul>{ways}</ul></section>'


def _home_credits(credits, messages):
    """Who the packets come from, as the React home says it (frontend/src/views/home: DataFrom)."""
    links = ", ".join(f'<a href="{html.escape(c["href"])}">{html.escape(c["label"])}</a>' for c in credits)
    said = html.escape(messages.get("Data: {0}", "Data: {0}"), quote=False)
    return f'<p class="mb-3 text-sm">{said.replace("{0}", links)}</p>' if credits else ""


APP = re.compile(r'<script type="module" async>(.*?)</script>', re.S)


def render(report: dict, path: str | Path, lang: str = "fr", ask: bool = False, support: bool = False):
    """Write the page to ``path``, and the scripts it loads to vendor/ beside it (publish_vendor moves both parts)."""
    french = lang == "fr"
    dutch = lang == "nl"
    messages = json.loads((WEB / f"{lang}.json").read_text(encoding="utf-8")) if lang != "en" else {}
    m = report["meta"]
    gen_dt = datetime.fromtimestamp(m["generated"], tz=timezone.utc)
    gen = gen_dt.strftime("%Y-%m-%d %H:%M UTC")
    sources = ", ".join(sorted({s["source"].split(":")[0] for s in m["sources"]}))
    region_meta = m["region"]
    region = region_meta["name"]
    if french:
        region = region_meta.get("name_fr", "Bruxelles" if region == "Brussels" else region)
    if dutch:
        region = region_meta.get("name_nl", "Brussel" if region == "Brussels" else region)
    brand = region_meta.get("brand", "BeMeshLink")
    title = {"fr": f"{brand} · Carte et santé du réseau MeshCore · {region}",
             "nl": f"{brand} · Kaart en gezondheid van het MeshCore-netwerk · {region}",
             "en": f"{brand} · {region} MeshCore network map and health"}[lang]
    if region_meta.get("code") == "be":     # what people search for first, the name last
        title = {"fr": f"Carte MeshCore de Belgique : répéteurs et couverture en direct · {brand}",
                 "nl": f"MeshCore-kaart van België: repeaters en dekking live · {brand}",
                 "en": f"MeshCore map of Belgium: live repeaters and coverage · {brand}"}[lang]
    network_link, network_label = PORTAL, "Belgian networks"
    canonical = ""
    alternates = "".join(f'<link rel="alternate" hreflang="{code}" href="{page}">'
                         for code, (_, page, _) in LANGUAGES.items() if code != lang)
    if region_meta.get("code") == "be":
        # Absolute URLs matching the clean paths Caddy serves (/, /nl, /en), self-reference and x-default included.
        urls = {"fr": PORTAL, "nl": PORTAL + "nl", "en": PORTAL + "en", "x-default": PORTAL}
        canonical = (f'<link rel="canonical" href="{urls[lang]}">\n'
                     f'<meta property="og:url" content="{urls[lang]}">\n<meta property="og:locale" content="{OG_LOCALES[lang]}">')
        if lang == "fr":    # the name search engines show: they read it on the root of the domain only
            canonical += '\n<script type="application/ld+json">' + _script_json(
                {"@context": "https://schema.org", "@type": "WebSite", "name": brand, "alternateName": DOMAIN, "url": PORTAL}) + "</script>"
        alternates = "".join(f'<link rel="alternate" hreflang="{code}" href="{url}">' for code, url in urls.items())
        feed_title = {"fr": "Pannes du réseau", "nl": "Storingen in het netwerk", "en": "Network outages"}[lang]
        alternates += f'<link rel="alternate" type="application/atom+xml" title="{feed_title}" href="{PORTAL}{INCIDENTS_FEED[1:]}?lang={lang}">'
    template_path = WEB / "app" / "index.html"
    if not template_path.exists():
        raise FileNotFoundError(f"{template_path} is missing: build it with `npm --prefix frontend run build`")
    template = template_path.read_text(encoding="utf-8")
    out = _localize_template(template, messages) if messages else template
    about = _about_links(region_meta, lang)
    credits = data_credits(s["source"] for s in m["sources"])
    shell = {
        **({"about": about} if about else {}),
        **({"credits": credits} if credits else {}),
        "lang": lang, "brand": brand, "region": region, "links": _shell_links(region_meta, lang),
        "languages": _languages(lang, region_meta.get("code") == "be"), "apiPage": API_PAGES[lang],
        "networkLink": {"href": network_link, "label": messages.get(network_label, network_label)},
        "generated": gen if m.get("last_reception", m["generated"]) is not None else "—",
        "generatedIso": gen_dt.strftime("%Y-%m-%dT%H:%M:%SZ"), "window": f"{m['window_h']:g}",
        "sources": sources or {"fr": "base locale", "nl": "lokale opslag", "en": "local store"}[lang],
        "compute": str(m.get("compute_s", "")),
        **({"ask": MERLE} if ask else {}),           # the assistant (assistant/) answers on this server: its name shows its view
        **({"support": True} if support else {}),    # the requests are open (support.py): show the way to /support
    }
    first, late, parts = split_view(pack(dashboard_view(report)))
    folder = Path(path).parent
    shell["parts"] = {name: _vendor(folder, name, f"(globalThis.PARTS??={{}}).{name}={_script_json(part)}") for name, part in parts.items()}
    app = _vendor(folder, f"app-{lang}", f'globalThis.TRANSLATIONS={_script_json(messages)};(()=>{{"use strict";{APP.search(out)[1]}\n}})()')
    fonts = _vendor(folder, "fonts", f'document.head.append(Object.assign(document.createElement("style"),{{textContent:{json.dumps(fonts_css())}}}))')
    depth = _vendor(folder, "depth", (WEB / "app" / "depth.js").read_text(encoding="utf-8"))   # the 3D map, loaded when it is raised
    if OFFICE_SCRIPT.is_file():     # the support page, rendered by the server (support.py), names it
        _vendor(folder, "office", OFFICE_SCRIPT.read_text(encoding="utf-8"))
    out = APP.sub(lambda _: f'<script async src="{app}"></script>', out, count=1)
    assets = {
        "__TITLE__": html.escape(title),
        "__REGION__": html.escape(region),
        "__BRAND__": html.escape(brand),
        "__CANONICAL__": canonical,
        "__LANG__": lang,
        "__ALTERNATES__": alternates,
        "__ICON__": icon_uri(),
        "__METHOD__": (WEB / ("method.fr.html" if french else "method.en.html")).read_text(encoding="utf-8"),
        "__MANIFEST__": LANGUAGES[lang][2],
        # the last one is no file: the list of the repeaters their owner scanned, which the 3D map asks for once close
        "__MAP_ASSETS__": html.escape(json.dumps({**MAP_ASSETS, "depth": depth, **({"models": "api/v1/repeaters/models"} if region_meta.get("scans") else {})})),
        # the titles' 8 KB with the first paint, or the headline is drawn again when the whole face arrives
        "__HEAD_STYLES__": f'<link rel="preload" as="script" fetchpriority="high" href="{app}">\n<style>{TITLE_FACE}{theme_css(font=False)}</style>',
        "__THEME_JS__": (WEB / "theme.js").read_text(encoding="utf-8"),
        "__SHELL__": _script_json(shell),
        "__DATA__": _script_json(first),
        "__LATE_DATA__": _script_json(late),
        "__FONTS__": fonts,
        **_home_first_paint(report, messages, lang),
        "__HOME_ABOUT__": _home_about(about, messages),
        "__HOME_CREDITS__": _home_credits(credits, messages),
    }
    # Substitute in one pass so names and embedded assets cannot trigger a second replacement.
    out = re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), out)
    Path(path).write_text(out, encoding="utf-8")


# Pages beside the dashboard: web/page.html is the shell (band, languages, footer), web/page.css the family's type, buttons,
# fields, steps and states. A page brings its content (web/<name>.html) and what only it needs (web/<name>.css, .js).
SHELL = {"fr": {"skip": "Aller au contenu", "home": "Carte du réseau", "status": "État du réseau", "services": "État des services", "guide": "Débuter avec MeshCore", "api": "API et MCP", "languages": "Langue"},
         "nl": {"skip": "Naar de inhoud", "home": "Netwerkkaart", "status": "Toestand van het netwerk", "services": "Toestand van de diensten", "guide": "Beginnen met MeshCore", "api": "API en MCP", "languages": "Taal"},
         "en": {"skip": "Skip to content", "home": "Network map", "status": "Network status", "services": "Service status", "guide": "Get started with MeshCore", "api": "API & MCP", "languages": "Language"}}
STATUS_PAGES = {"fr": "statut", "nl": "toestand", "en": "status"}
SERVICES_PAGES = {"fr": "https://status.bemeshlink.app/", "nl": "https://status.bemeshlink.app/nl", "en": "https://status.bemeshlink.app/en"}     # status/, on another machine
GUIDE_PAGES = {"fr": "rejoindre", "nl": "meedoen", "en": "join"}      # how to join, served by pages.py like the status page
API_PAGES = {"fr": "api.html", "nl": "api.nl.html", "en": "api.en.html"}
OG_LOCALES = {"fr": "fr_BE", "nl": "nl_BE", "en": "en_GB"}
CURRENT = ' aria-current="page"'


def _css(*names, font=True):
    """The tokens, the shell's stylesheet and the page's own."""
    css = "".join((WEB / f"{name}.css").read_text(encoding="utf-8") for name in ("page", *names))
    return theme_css(font), css if font else SMALL_FACES + css


def language_links(lang, pages):
    """``pages``: {language: path of this page}."""
    return "".join(f'<a href="{page}" hreflang="{code}" lang="{code}"{CURRENT if code == lang else ""} '
                   f'aria-label="{code.upper()} – {LANGUAGES[code][0]}">{code.upper()}</a>' for code, page in pages.items())


def head_links(lang, pages, title, description, brand, origin="", image=None):
    """Canonical, alternates, description and social preview. Without ``origin`` (a site whose address is not known) only
    relative alternates and the description: the rest needs absolute addresses."""
    full = {code: f"{origin}/{page.lstrip('/')}" if origin else page for code, page in pages.items()}
    links = (f'<link rel="canonical" href="{full[lang]}">' if origin else "") + "".join(
        f'<link rel="alternate" hreflang="{code}" href="{page}">' for code, page in full.items())
    if origin and "fr" in full:
        links += f'<link rel="alternate" hreflang="x-default" href="{full["fr"]}">'
    links += f'<meta name="description" content="{html.escape(description)}">'
    if not origin:
        return links
    return links + "".join(f'<meta property="og:{key}" content="{html.escape(value)}">' for key, value in (
        ("type", "website"), ("site_name", brand), ("title", title), ("description", description), ("url", full[lang]),
        ("locale", OG_LOCALES[lang]), ("image", f"{origin}{image or '/badge/network.png?lang=' + lang}"), ("image:width", "1200"), ("image:height", "630"),
        ("image:alt", title))) + '<meta name="twitter:card" content="summary_large_image">'


def page(lang, title, content, *, links, pages, css, brand="BeMeshLink", home=None, scripts="", tools="", root=""):
    """One page in the shell; ``root``: prefix of the links in the footer, "/" for a page below the root. ``home``: HOMES on the
    national site; without it the dashboard's own file, for a site served without the clean paths."""
    home = home or LANGUAGES[lang][1]
    words = SHELL[lang]
    assets = {
        "__LANG__": lang, "__TITLE__": html.escape(title), "__LINKS__": links, "__BRAND__": html.escape(brand), "__ICON__": icon_uri(),
        "__THEME_JS__": (WEB / "theme.js").read_text(encoding="utf-8"), "__THEME_CSS__": css[0], "__CSS__": css[1],
        "__SKIP__": words["skip"], "__HOME__": home, "__HOME_LABEL__": words["home"], "__TOOLS__": tools,
        "__LANGUAGE_LABEL__": words["languages"], "__LANGUAGES__": language_links(lang, pages), "__CONTENT__": content,
        "__SCRIPTS__": scripts, "__LEGAL__": legal_footer(lang, root, home),
    }
    return re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), (WEB / "page.html").read_text(encoding="utf-8"))


def _messages(name, lang):
    return json.loads((WEB / f"{name}.{lang}.json").read_text(encoding="utf-8")) if lang != "en" else {}


def _content(name, lang, values=None):
    """(title, description, content) of web/<name>.html in ``lang``: its first line is the description, and its title the <title>
    that may follow, in the words of a search, or else its heading."""
    out = _localize_template((WEB / f"{name}.html").read_text(encoding="utf-8"), _messages(name, lang))
    out = re.sub(r"__[A-Z_]+__", lambda m: (values or {}).get(m[0], m[0]), out)
    head = re.match(r'<meta name="description" content="([^"]*)">\s*(?:<title>([^<]*)</title>\s*)?', out)
    title = head[2] or re.search(r"<h1[^>]*>([^<]+)</h1>", out)[1]
    return html.unescape(title), html.unescape(head[1]), out[head.end():]


def _script(name, lang, messages=None, also=()):
    """The page's script, after its translations in the constant named ``messages``; ``also``: the parts it shares them with."""
    js = (WEB / f"{name}.js").read_text(encoding="utf-8").replace("</script", "<\\/script")
    said = f"<script>const {messages} = {_script_json({k: v for part in (name, *also) for k, v in _messages(part, lang).items()})}, PAGE_LANG = \"{lang}\";</script>\n" if messages else ""
    return f"{said}<script>{js}</script>"


def _api_field(parameter, messages):
    name = parameter["name"]
    description = parameter["description"]
    description = html.escape(messages.get(description, description))
    schema = parameter["schema"]
    if schema["type"] == "boolean" or "enum" in schema:
        choices = schema.get("enum", ("true", "false"))
        any_value = html.escape(messages.get("Any", "Any"))
        options = [f'<option value="">{any_value}</option>']
        options += [f'<option value="{value}">{html.escape(messages.get(value, value))}</option>' for value in choices]
        control = f'<select name="{name}">{"".join(options)}</select>'
    elif schema["type"] == "number":
        control = (f'<input type="number" name="{name}" step="any" min="{schema["minimum"]}" '
                   f'max="{schema["maximum"]}"{" required" if parameter["required"] else ""}>')
    elif schema["type"] == "integer":
        control = (f'<input type="number" name="{name}" min="{schema["minimum"]}" '
                   f'max="{schema["maximum"]}" placeholder="{schema["default"]}">')
    elif parameter["required"]:
        control = f'<input type="text" name="{name}" required pattern="(?!\\.{{1,2}}$).+">'
    else:
        control = f'<input type="text" name="{name}" maxlength="{schema["maxLength"]}">'
    return f'<label><code>{name}</code><span class="sub">{description}</span>{control}</label>'


def render_api(lang="fr", origin="", brand="BeMeshLink"):
    messages = _messages("api", lang)
    routes = []
    open_response = html.escape(messages.get("Open JSON response", "Open JSON response"))
    for path, methods in openapi()["paths"].items():
        operation = methods["get"]
        title = operation["summary"]
        title = html.escape(messages.get(title, title))
        fields = "".join(_api_field(parameter, messages) for parameter in operation["parameters"])
        routes.append(
            '<details class="api-route pg-fold">'
            f'<summary><span class="verb">GET</span> <code class="route-path">{path}</code>'
            f'<span class="route-title">{title}</span></summary>'
            f'<form data-endpoint="{html.escape(origin + path, quote=True)}">'
            f'<div class="api-fields">{fields}</div>'
            f'<button type="submit" class="pg-btn" hidden>{open_response}</button></form></details>'
        )
    title, description, content = _content("api", lang, {
        "__BRAND__": html.escape(brand),
        "__NODES_URL__": html.escape(f"{origin}{PREFIX}/nodes", quote=True),
        "__MCP_URL__": html.escape(origin + MCP_PATH, quote=True),
        "__ROUTES__": "\n".join(routes),
    })
    national = origin if origin + "/" == PORTAL else ""    # the national site: absolute addresses, as on the dashboard
    return page(lang, f"{title} · {brand}", content, pages=API_PAGES, css=_css("api"), brand=brand, scripts=_script("api", lang),
                home=HOMES[lang] if national else None,
                links=head_links(lang, API_PAGES, title, description, brand, national))


def render_feedback(lang="fr", brand="BeMeshLink"):
    """The ideas and bugs board (feedback.py): one self-contained file per language."""
    from .feedback import PAGES
    pages = {code: path for path, code in PAGES.items()}
    title, description, content = _content("feedback", lang)
    leave = _messages("feedback", lang).get("Leave owner mode", "Leave owner mode")
    # served by the national origin only (BEMESH_FEEDBACK)
    return page(lang, f"{title} · {brand}", content, pages=pages, css=_css("feedback"), brand=brand, home=HOMES[lang],
                scripts=_script("feedback", lang, "FB_MESSAGES"), links=head_links(lang, pages, title, description, brand, PORTAL[:-1]),
                tools=f'\n  <button type="button" class="fb-owner-tag" id="fb-lock" hidden>{html.escape(leave)}</button>')


def render_images(lang="fr", brand="BeMeshLink"):
    """The page that shares an image by link (images.py): one self-contained file per language."""
    from .images import PAGES
    pages = {code: path for path, code in PAGES.items()}
    title, description, content = _content("images", lang, {"__PRIVACY__": PRIVACY_PAGES[lang] + "#images"})
    # served by the national origin only (BEMESH_IMAGES)
    return page(lang, f"{title} · {brand}", content, pages=pages, css=_css("images"), brand=brand, home=HOMES[lang],
                scripts=_script("images", lang, "IM_MESSAGES"), links=head_links(lang, pages, title, description, brand, PORTAL[:-1]))


def render_image(lang="fr", brand="BeMeshLink"):
    """The page behind a link: images.py fills in __STATE__, __ID__ and __EXPIRES__ at each view. It gives no picture to the
    previews of chat applications: their copy would outlive the image."""
    from .images import PAGES
    share = next(path for path, code in PAGES.items() if code == lang)
    content = _localize_template((WEB / "image.html").read_text(encoding="utf-8"), _messages("images", lang)).replace("__SHARE__", share)
    title = html.unescape(re.search(r"<h1[^>]*>([^<]+)</h1>", content)[1])
    return page(lang, f"{title} · {brand}", content, pages={code: f"?lang={code}" for code in ("fr", "nl", "en")}, css=_css("images"), brand=brand,
                home=HOMES[lang], scripts=_script("images", lang, "IM_MESSAGES"), links='<meta name="robots" content="noindex">', root="/")


def render_community(path, boards, lang="fr", brand="BeMeshLink", scans=False):
    """The volunteers' machines and the leaderboards (compute/community.py), written in French. Their CSP allows neither
    inline code nor data: images, so the shell's styles, script and logo are files here. ``scans``: they build 3D models too."""
    from .compute.community import PAGES
    messages = json.loads((WEB / f"community.{lang}.json").read_text(encoding="utf-8")) if lang != "fr" else {}
    title, lead = BOARDS[lang][PAGES[path]]
    ways = "".join(f'<a href="{community_path(url, lang)}"{CURRENT if url == path else ""}>{BOARDS[lang][board][0]}</a>'
                   for url, board in PAGES.items() if board in boards)
    content = (WEB / "community.html").read_text(encoding="utf-8")
    if not scans or PAGES[path] == "wardrive":
        content = re.sub(r"<!--scans-->.*?<!--/scans-->", "", content, flags=re.S)
    content = _localize_template(content, messages)
    values = {"__BOARD__": PAGES[path], "__HEADING__": title, "__LEAD__": html.escape(lead), "__BOARDS__": ways}
    pages = {code: community_path(path, code) for code in ("fr", "nl", "en")}
    out = page(lang, f"{title} · {brand}", re.sub(r"__[A-Z_]+__", lambda m: values[m[0]], content), pages=pages, css=("", ""), brand=brand,
               home=HOMES[lang], links=head_links(lang, pages, title, lead, brand, PORTAL[:-1])
               + '<link rel="stylesheet" href="/community-theme.css"><link rel="stylesheet" href="/community.css">',
               scripts=f'<script type="application/json" id="messages">{_script_json(messages)}</script>\n<script src="/community.js"></script>', root="/")
    out = re.sub(r"<script data-system>.*?</script>", '<script data-system src="/theme.js"></script>', out, count=1, flags=re.S)
    return out.replace("<style></style>\n", "").replace(icon_uri(), "/app-192.png")


FLASH_PAGES = {"fr": "flash.html", "nl": "flash.nl.html", "en": "flash.en.html"}
ESPTOOL = "vendor/esptool-js-0.7.1.js"   # loaded by flash.js on the first install (Web Serial flasher)


TROPO_PAGES = {"fr": "tropo.html", "nl": "tropo.nl.html", "en": "tropo.en.html"}


def render_tropo(lang="fr", brand="BeMeshLink", origin=""):
    """The tropospheric forecast (tropo.py): one self-contained file per language, which reads tropo.json beside it."""
    title, description, content = _content("tropo", lang)
    return page(lang, f"{title} · {brand}", content, pages=TROPO_PAGES, css=_css("tropo"), brand=brand, home=HOMES[lang] if origin else None,
                scripts=_script("tropo", lang, "TROPO_MESSAGES"), links=head_links(lang, TROPO_PAGES, title, description, brand, origin))


SOLAR_PAGES = {"fr": "solar.html", "nl": "solar.nl.html", "en": "solar.en.html"}


def render_solar(lang="fr", brand="BeMeshLink", origin=""):
    """The sun's path at the place of a solar node, over the phone's camera (solar.js): one self-contained file per language."""
    title, description, content = _content("solar", lang)
    return page(lang, f"{title} · {brand}", content, pages=SOLAR_PAGES, css=_css("solar"), brand=brand, home=HOMES[lang] if origin else None,
                scripts=_script("solar", lang, "SOLAR_MESSAGES"), links=head_links(lang, SOLAR_PAGES, title, description, brand, origin))


# The settings of the join view (frontend/src/views/join/Join.tsx: CLI)
REPEATER_COMMANDS = ("set radio 869.618,62.5,8,8", "set path.hash.mode 1", "set tx 17", "set dutycycle 10", "set loop.detect moderate",
                     "set flood.advert.interval 47", "set advert.interval 0", "set flood.max.unscoped 4")
LAW = {"fr": "https://www.ibpt.be/secteurs/telecoms/spectre/autorisations-generales-d-utilisation-du-spectre-radioelectrique",
       "nl": "https://www.bipt.be/sectoren/telecom/spectrum/algemene-machtigingen-voor-radiospectrumgebruik",
       "en": "https://www.bipt.be/operators/general-authorisations-for-the-use-of-the-radio-spectrum"}


def render_guide(lang="fr", preset=None, brand="BeMeshLink", origin=""):
    """How to join the mesh, for those who search before they know the site: the join view's words at an address of their own.
    ``preset``: the radio settings the last analysis measured (meta.radio.preset); without it the page gives no figure."""
    messages, settings = _messages("guide", lang), ""
    tr = lambda text: messages.get(text, text)
    if preset and preset.get("mhz"):
        rows = (("Frequency", f"{_figure(preset['mhz'], lang, 3)} <small>MHz</small>"), ("Bandwidth", f"{_figure(preset['bw_khz'], lang, 1)} <small>kHz</small>"),
                ("Spreading factor", f"SF{preset['sf']}"), ("Coding rate", f"CR{preset['cr']}"))
        settings = '<dl class="pg-figures is-settings">' + "".join(f"<div><dt>{tr(name)}</dt><dd>{value}</dd></div>" for name, value in rows) + "</dl>"
        if preset.get("cr_share"):
            settings += f'<p class="pg-help">{tr("Measured on {} of the receptions of the last analysis.").format(_percent(preset["cr_share"], lang))}</p>'
    title, description, content = _content("guide", lang, {
        "__SETTINGS__": settings, "__COMMANDS__": "\n".join(REPEATER_COMMANDS), "__HOME__": HOMES[lang], "__STATUS__": f"/{STATUS_PAGES[lang]}",
        "__SOLAR__": f"/{SOLAR_PAGES[lang]}", "__FLASH__": f"/{FLASH_PAGES[lang]}", "__LAW__": LAW[lang]})
    return page(lang, f"{title} · {brand}", content, pages={code: f"/{path}" for code, path in GUIDE_PAGES.items()}, css=_css(font=False), brand=brand,
                home=HOMES[lang], links=head_links(lang, GUIDE_PAGES, title, description, brand, origin), root="/")


def render_flash(lang="fr", brand="BeMeshLink", origin=""):
    """The T-Deck web flasher (flash.js): one self-contained file per language, plus ESPTOOL beside it."""
    title, description, content = _content("flash", lang)
    return page(lang, f"{title} · {brand}", content, pages=FLASH_PAGES, css=_css("flash"), brand=brand, home=HOMES[lang] if origin else None,
                scripts=_script("flash", lang, "FLASH_MESSAGES"), links=head_links(lang, FLASH_PAGES, title, description, brand, origin))


# Privacy policy and legal notice, one page per dashboard language. /privacy (Caddy, api.py) is the French
# page: the address the Android app and its Play listing give.
NODE_TITLES = {"fr": "Mon nœud", "nl": "Mijn node", "en": "My node"}
# what an erasure really does here: the queue job only runs when the publisher turned it on (config privacy.erase_queue)
NODE_ERASE = {
    True: {"fr": "Le nœud est masqué tout de suite, puis tout ce que nous gardons à son sujet est supprimé {after}. D’ici là, « Montrer » annule tout.",
           "nl": "De node wordt meteen verborgen, daarna wordt alles wat we erover bewaren gewist {after}. Tot dan maakt “Tonen” alles ongedaan.",
           "en": "The node is hidden at once, then everything we keep about it is deleted {after}. Until then, “Show” undoes it all."},
    False: {"fr": "Le nœud est masqué tout de suite. L’éditeur supprime ensuite lui-même ce que nous gardons à son sujet, au plus tôt {after} et dans le mois. D’ici là, « Montrer » annule tout.",
            "nl": "De node wordt meteen verborgen. De uitgever wist daarna zelf wat we erover bewaren, ten vroegste {after} en binnen een maand. Tot dan maakt “Tonen” alles ongedaan.",
            "en": "The node is hidden at once. The publisher then deletes what we keep about it by hand, no sooner than {after} and within a month. Until then, “Show” undoes it all."}}
NODE_AFTER = {"fr": "{} après votre preuve", "nl": "{} na het bewijs", "en": "{} after your proof"}


NODE_HOW = {
    True: {"fr": 'La page <a href="/noeud">Mon nœud</a> masque, montre, exporte ou efface un nœud, sans compte : la radio prouve qu’elle est la vôtre en envoyant une annonce signée portant un code à usage unique. Vous pouvez aussi écrire à {{email}} en indiquant la clé publique : nous répondons dans le mois et pouvons demander la même preuve.',
           "nl": 'Op de pagina <a href="/mijn-node">Mijn node</a> verbergt, toont, exporteert of wist u een node, zonder account: de radio bewijst dat hij van u is met een ondertekende aankondiging die een eenmalige code draagt. U kunt ook schrijven naar {{email}} met de publieke sleutel: we antwoorden binnen een maand en kunnen hetzelfde bewijs vragen.',
           "en": 'The <a href="/node">My node</a> page hides, shows, exports or erases a node, without an account: the radio proves it is yours by sending a signed advert that carries a one-time code. You can also write to {{email}} with the public key: we answer within one month and may ask for the same proof.'},
    False: {"fr": "Écrivez à {{email}} en indiquant la clé publique et ce que vous voulez : masquer, montrer, exporter ou effacer. Nous répondons dans le mois et pouvons vous demander de prouver que la radio est la vôtre, en changeant brièvement son nom.",
            "nl": "Schrijf naar {{email}} met de publieke sleutel en wat u wilt: verbergen, tonen, exporteren of wissen. We antwoorden binnen een maand en kunnen u vragen te bewijzen dat de radio van u is, door zijn naam even te wijzigen.",
            "en": "Write to {{email}} with the public key and what you want: hide, show, export or erase. We answer within one month and may ask you to prove the radio is yours, by briefly changing its name."}}


def node_erasure(lang, cfg):
    """The sentence that says what "erase" does on this deployment (my node page, privacy page)."""
    p = {**DEFAULT_CONFIG["privacy"], **(cfg.get("privacy") or {})}
    after = NODE_AFTER[lang].format(DAYS[lang].format(f"{p['erase_delay_days']:g}"))
    return html.escape(NODE_ERASE[p["erase_queue"] is True][lang].format(after=after), quote=False)


NODE_REPEATER = {        # on the "my node" page, while the page it leads to is served
    "fr": '<p class="pg-help nd-foot">C’est un répéteur ? <a href="/mon-repeteur">Décrivez-le</a> : son matériel, son antenne, sa hauteur.</p>',
    "nl": '<p class="pg-help nd-foot">Is het een repeater? <a href="/mijn-repeater">Beschrijf hem</a>: zijn hardware, zijn antenne, zijn hoogte.</p>',
    "en": '<p class="pg-help nd-foot">Is it a repeater? <a href="/my-repeater">Describe it</a>: its hardware, its antenna, its height.</p>'}


def node_repeater(lang, cfg):
    from .repeaters import active
    return NODE_REPEATER[lang] if active({**DEFAULT_CONFIG, **cfg}) else ""


def render_node(lang="fr", cfg=None, brand="BeMeshLink", origin=""):
    """The "my node" page (mynode.py): one self-contained file per language."""
    from .mynode import PAGES
    cfg = DEFAULT_CONFIG if cfg is None else cfg
    title, description, content = _content("node", lang, {"__ERASE__": node_erasure(lang, cfg), "__REPEATER__": node_repeater(lang, cfg),
                                                          "__PRIVACY__": PRIVACY_PAGES[lang] + "#radio"})
    return page(lang, f"{title} · {brand}", content, pages=PAGES, css=_css("node"), brand=brand, home=HOMES[lang],
                scripts=_script("node", lang, "NODE_MESSAGES"), links=head_links(lang, PAGES, title, description, brand, origin))


def repeater_scanner(lang, cfg):
    """The 3D scanner of the "my repeater" page (scans.py), empty while it is off."""
    from .repeaters import scanning
    return _localize_template((WEB / "scanner.html").read_text(encoding="utf-8"), _messages("scanner", lang)) if scanning(cfg) else ""


def render_repeater(lang="fr", cfg=None, brand="BeMeshLink", origin=""):
    """The "my repeater" page (repeaters.py): one self-contained file per language, with the 3D scanner where it is on."""
    from .repeaters import PAGES
    pages, scanner = {code: path for path, code in PAGES.items()}, repeater_scanner(lang, DEFAULT_CONFIG if cfg is None else cfg)
    title, description, content = _content("repeater", lang, {"__PRIVACY__": PRIVACY_PAGES[lang] + "#repeaters", "__SCANNER__": scanner})
    also = ["scanner"] if scanner else []
    scripts = _script("repeater", lang, "REPEATER_MESSAGES", also) + "".join(_script(name, lang) for name in (*also, "model") if scanner)
    return page(lang, f"{title} · {brand}", content, pages=pages, css=_css("repeater", *also), brand=brand, home=HOMES[lang],
                scripts=scripts, links=head_links(lang, pages, title, description, brand, origin))


def render_channels(lang="fr", cfg=None, brand="BeMeshLink", origin=""):
    """The channels page (channels.py): one self-contained file per language. Its script is built from frontend/src/pages/channels.js."""
    from .channels import PAGES
    days = (DEFAULT_CONFIG if cfg is None else cfg)["channels"]["days"]
    title, description, content = _content("channels", lang, {"__DAYS__": f"{days:g}", "__PRIVACY__": PRIVACY_PAGES[lang] + "#channels"})
    return page(lang, f"{title} · {brand}", content, pages=PAGES, css=_css("channels"), brand=brand, home=HOMES[lang],
                scripts=_script("channels", lang, "CHANNEL_MESSAGES"),
                links='<meta name="robots" content="noindex">' + head_links(lang, PAGES, title, description, brand, origin))


# each language names itself: /support alone follows the browser's
SUPPORT_PAGES = {code: f"/support?lang={code}" for code in ("fr", "nl", "en")}


def support_phone(lang, cfg):
    """The telephone on the support page (team/phone.py), empty without its number."""
    from . import team
    if not (team.active(cfg) and team.settings(cfg)["phone"]["number"]):
        return ""
    return _localize_template((WEB / "support-phone.html").read_text(encoding="utf-8"), _messages("support-phone", lang)).replace("__PRIVACY__", f"/{PRIVACY_PAGES[lang]}#support")


def render_support(lang="fr", cfg=None, brand="BeMeshLink"):
    """The support page (support.py serves it): the request, its steps in words, and the office where the team handles it."""
    phone = support_phone(lang, DEFAULT_CONFIG if cfg is None else cfg)
    also = ["support-phone"] if phone else []
    script = "/" + _hashed("office", OFFICE_SCRIPT.read_text(encoding="utf-8")) if OFFICE_SCRIPT.is_file() else None
    files = {name: "/" + path for name, path in OFFICE.items()}
    # what a visitor had on screen, under the names the dashboard gives it (assistant/views.json: written from its sources)
    words = {} if lang == "en" else json.loads((WEB / f"{lang}.json").read_text(encoding="utf-8"))
    views = {view: texts[0] for view, texts in json.loads((WEB.parent / "assistant" / "views.json").read_text(encoding="utf-8")).items()}
    places = {**{view: words.get(name, name) for view, name in {**views, "help": "Help & method"}.items()}, "ask": MERLE, **{code: area[lang] for code, area in REGIONS.items()}}
    title, description, content = _content("support", lang, {
        "__PHONE__": phone, "__PRIVACY__": f"/{PRIVACY_PAGES[lang]}#support", "__PLACES__": html.escape(json.dumps(places)), "__OFFICE__": html.escape(json.dumps({"script": script, "assets": files})),
        "__STILLS__": ";".join(f"--{when}:url({files[name]})" for when in ("day", "night") if (name := f"still-{when}.webp") in files)})
    # served by the national origin only
    return page(lang, f"{title} · {brand}", content, pages=SUPPORT_PAGES, css=_css("support", *also), brand=brand, home=HOMES[lang], root="/",
                scripts=_script("support", lang, "SUPPORT_MESSAGES", also),
                links='<meta name="robots" content="noindex">' + head_links(lang, SUPPORT_PAGES, title, description, brand, PORTAL[:-1]))


PRIVACY_PAGES = {"fr": "privacy.html", "nl": "privacy.nl.html", "en": "privacy.en.html"}
PRIVACY_TITLES = {"fr": "Vie privée et mentions légales", "nl": "Privacy en wettelijke vermeldingen",
                  "en": "Privacy and legal notice"}
LEGAL_LINKS = {"fr": ("Vie privée", "Mentions légales"), "nl": ("Privacy", "Wettelijke vermeldingen"),
               "en": ("Privacy", "Legal notice")}
TODO = {"fr": "à compléter\u00a0:", "nl": "in te vullen:", "en": "to be completed:"}
COMPANY = {"fr": "numéro d’entreprise", "nl": "ondernemingsnummer", "en": "enterprise number"}
# head links: /privacy (the address the app, its Play listing and the sitemap give) is the French page's canonical
PRIVACY_CANONICAL = {**PRIVACY_PAGES, "fr": "privacy"}
DAYS = {"fr": "{} jours", "nl": "{} dagen", "en": "{} days"}
FOREVER = {"fr": "sans limite de durée\u00a0: aucune suppression automatique n’est réglée",
           "nl": "zonder termijn: er is geen automatische verwijdering ingesteld",
           "en": "without a time limit: no automatic deletion is set"}


def legal_links(lang):
    """Links to the privacy page and its legal notice: relative, as every page sits at the site root."""
    page = PRIVACY_PAGES.get(lang, PRIVACY_PAGES["en"])
    privacy, legal = LEGAL_LINKS.get(lang, LEGAL_LINKS["en"])
    return f'<a href="{page}">{privacy}</a><a href="{page}#legal">{legal}</a>'


def legal_footer(lang, root, home):
    """The footer every page beside the dashboard carries: the way back, then the legal notices."""
    words = SHELL[lang]
    national = home in (PORTAL, *HOMES.values())     # Belgian settings and services: on the national site only
    guide = f'<a href="{GUIDE_PAGES[lang]}">{words["guide"]}</a>' if national else ""
    services = f'<a href="{SERVICES_PAGES[lang]}">{words["services"]}</a>' if national else ""
    links = (f'<a href="{STATUS_PAGES[lang]}">{words["status"]}</a>{guide}<a href="{API_PAGES[lang]}">{html.escape(words["api"])}</a>'
             + legal_links(lang)).replace('href="', f'href="{root}')
    return f'<footer class="legal-foot"><a href="{home}">{words["home"]}</a>{links}{services}</footer>'


# The privacy page's account of where the packets come from, built from the enabled sources of the config.
SOURCE_TEXT = {
    "fr": {"feeds": "BeMeshLink les reçoit de {}.", "analyzer": "l’analyseur CoreScope {} ({}), qui est un responsable de traitement distinct",
           "broker": "du serveur MQTT {} ({}), qui est un responsable de traitement distinct", "controller": " exploité par {}",
           "and": " et ", "own": "Les observateurs reliés à notre serveur MQTT alimentent aussi les analyses, comme les autres sources.",
           "live": "Les réceptions des observateurs reliés à notre serveur MQTT n’alimentent que le flux en direct, pas les analyses.",
           "map": "Une fois par jour, BeMeshLink lit aussi la carte publique {} ({}) et garde les répéteurs et salons belges dont "
                  "l’annonce signée est valide (clé, nom, position), pour montrer ceux qu’aucun de nos observateurs n’a identifiés ; "
                  "un nœud retiré de cette carte disparaît à la lecture suivante.",
           "journal": "Journal des réceptions en direct reçues par MQTT, avec ses annonces, ses nœuds et ses observateurs : 1 jour. "},
    "nl": {"feeds": "BeMeshLink krijgt ze van {}.", "analyzer": "de CoreScope-analyzer {} ({}), een afzonderlijke verwerkingsverantwoordelijke",
           "broker": "de MQTT-server {} ({}), een afzonderlijke verwerkingsverantwoordelijke", "controller": " van {}",
           "and": " en ", "own": "Observers die verbonden zijn met onze MQTT-server voeden ook de analyses, zoals de andere bronnen.",
           "live": "Ontvangsten van observers die verbonden zijn met onze MQTT-server voeden alleen de live feed, niet de analyses.",
           "map": "Eén keer per dag leest BeMeshLink ook de openbare kaart {} ({}) en bewaart de Belgische repeaters en rooms waarvan "
                  "de ondertekende aankondiging geldig is (sleutel, naam, positie), om te tonen welke geen enkele observer van ons heeft geïdentificeerd; "
                  "een node die van die kaart verdwijnt, verdwijnt bij de volgende lezing.",
           "journal": "Journaal van live ontvangsten via MQTT, met zijn aankondigingen, nodes en observers: 1 dag. "},
    "en": {"feeds": "BeMeshLink receives them from {}.", "analyzer": "the CoreScope analyzer {} ({}), a separate controller",
           "broker": "the MQTT server {} ({}), a separate controller", "controller": " run by {}",
           "and": " and ", "own": "Observers connected to our MQTT server also feed the analyses, like the other sources.",
           "live": "Receptions of observers connected to our MQTT server only feed the live feed, not the analyses.",
           "map": "Once a day, BeMeshLink also reads the public map {} ({}) and keeps the Belgian repeaters and rooms whose signed "
                  "advert is valid (key, name, position), to show those none of our observers has identified; a node removed from that map "
                  "disappears at the next reading.",
           "journal": "Journal of live receptions received over MQTT, with its adverts, nodes and observers: 1 day. "},
}


def source_values(lang, cfg):
    """{{sources}}, {{source_names}} and {{mqtt_journal}} of the privacy page. A source may carry "label",
    "link" and "controller" (who runs it) in the config; ours is the MQTT broker on this machine."""
    copy = SOURCE_TEXT[lang]
    feeds, maps, names, own = [], [], [], False
    for src in enabled_sources(cfg, "corescope", "mqtt", "meshcore_map"):
        host = src.get("host") or urlsplit(src.get("url") or "https://map.meshcore.io").netloc
        if src["type"] == "mqtt" and local_broker(src):
            own = True
            continue
        label = html.escape(source_label(src))
        names.append(label)
        if src.get("controller"):
            label += copy["controller"].format(html.escape(str(src["controller"])))
        link = str(src.get("link") or "")
        address = f"<code>{html.escape(host)}</code>"
        if urlsplit(link).scheme in ("http", "https"):
            address = f'<a href="{html.escape(link, quote=True)}">{address}</a>'
        if src["type"] == "meshcore_map":
            maps.append(copy["map"].format(label, address))
        else:
            feeds.append(copy["analyzer" if src["type"] == "corescope" else "broker"].format(label, address))
    listed = "; ".join(feeds[:-1]) + (f";{copy['and']}" if len(feeds) > 1 else "") + (feeds[-1] if feeds else "")
    return {"sources": " ".join([*([copy["feeds"].format(listed)] if feeds else []), copy["own" if own else "live"], *maps]),
            "source_names": ", ".join(names) or "BeMeshLink", "mqtt_journal": "" if own else copy["journal"]}


def privacy_values(lang, cfg):
    """{{key}} values of web/privacy.<lang>.html: the owner's config.legal entries (a visible marker while
    empty, never an invented value) and the retention periods this deployment's config actually sets."""
    from .store import Store

    def days(value):   # None: no purge; 0 really deletes at once (Store.prune)
        return html.escape(FOREVER[lang] if value is None else DAYS[lang].format(f"{value:g}"))

    values = _optional_notices(lang, cfg)
    legal = cfg.get("legal") or {}
    for key in DEFAULT_LEGAL:
        value = legal.get(key)
        if isinstance(value, dict):   # free text in the page's language: {"fr": …, "nl": …, "en": …}
            value = value.get(lang) or value.get("en")
        if key == "company_number":   # only where the publisher has one: no marker, nothing shown when unset
            values[key] = f", {COMPANY[lang]} {html.escape(str(value))}" if value else ""
        elif not value:
            values[key] = f'<mark class="todo">{TODO[lang]} legal.{key}</mark>'
        elif key == "email":
            values[key] = _mailto(value)
        else:
            values[key] = html.escape(str(value))
    how = NODE_HOW[{**DEFAULT_CONFIG["privacy"], **(cfg.get("privacy") or {})}["self_service"] is True][lang]
    values.update(node_how=how.replace("{{email}}", values["email"]).replace(" :", "\u00a0:"), node_erase=node_erasure(lang, cfg),
                  **{name: values[name].replace("{{email}}", values["email"]).replace("{{controller}}", values["controller"])
                     for name in ("support", "images", "repeaters", "channels")})
    retention = cfg.get("retention_days")
    limits = [v for v in (retention, cfg.get("ciphertext_days")) if v is not None]
    values.update(retention_observations=days(retention),
                  # prune keeps advert packets while their advert row lives (ADVERT_KEEP_DAYS); no prune without a limit
                  retention_adverts=days(None if retention is None else max(retention, Store.ADVERT_KEEP_DAYS)),
                  # a packet's bytes go with the packet, or before it (Store.age_ciphertext)
                  retention_ciphertext=days(min(limits, default=None)),
                  wardrive_uploads=days((cfg.get("wardrive") or {}).get("retention_days")),
                  feedback_clients=days((cfg.get("feedback") or {}).get("client_days")),
                  feedback_votes=days((cfg.get("feedback") or {}).get("vote_days")),
                  compute_inactive=days((cfg.get("compute") or {}).get("retention_days")),
                  private_receptions=days((cfg.get("private_observers") or {}).get("retention_days")),
                  **source_values(lang, cfg))
    return values


def _mailto(address):
    # Cloudflare would swap the address for a script, unreadable without JavaScript
    return f'<!--email_off--><a href="mailto:{html.escape(address, quote=True)}">{html.escape(address)}</a><!--/email_off-->'


def _optional_notices(lang, cfg):
    """The parts of the privacy page about the assistant, the requests to support, the shared images and the claimed
    repeaters (web/privacy-<name>.json): empty while each is not really in service here."""
    from . import team
    from .repeaters import active as repeaters_active, scanning
    from .support import active as support_active, settings as support_settings
    from .team.mail import GMAIL
    out, ask, human = {}, assistant_active(cfg), support_active(cfg)
    # the channels change what the page promises about message contents: one wording or the other, never both
    channels = {**DEFAULT_CONFIG["channels"], **(cfg.get("channels") or {})}
    texts = json.loads((WEB / "privacy-channels.json").read_text(encoding="utf-8"))[lang]["on" if channels["enabled"] is True else "off"]
    out |= {key: text.replace("{days}", DAYS[lang].format(f"{channels['days']:g}")) for key, text in texts.items()}
    for name, shown in (("assistant", ask), ("support", human), ("images", environ.get("BEMESH_IMAGES") == "1"),
                        ("repeaters", repeaters_active({**DEFAULT_CONFIG, **cfg})), ("scans", scanning({**DEFAULT_CONFIG, **cfg}))):
        texts = json.loads((WEB / f"privacy-{name}.json").read_text(encoding="utf-8"))[lang]
        out |= {key: text if shown else "" for key, text in texts.items()}
    days = DAYS[lang].format(f"{support_settings(cfg)['retention_days']:g}")
    for name in ("images", "repeaters"):
        out[name] = out[name].replace("{days}", days)       # a report is a request too
    out |= dict.fromkeys(("support_recipient", "support_rights"), "")
    at_google, suite = "", None
    if team.active(cfg):        # who answers changes nearly every sentence: another section, then what the mailbox adds to it
        words = json.loads((WEB / "privacy-team.json").read_text(encoding="utf-8"))[lang]
        mail, contact = team.mail_address(cfg), (cfg.get("legal") or {}).get("email")
        out |= {name: words[name] for name in ("support", "support_rights", "assistant_recipient")}
        out["support"] = out["support"].replace("{mail}", words["support_mail"] if mail else "").replace("{address}", "" if mail == contact else words["support_address"])
        if mail:
            host = "support_recipient_google" if team.settings(cfg)["mail"]["imap"].lower() == GMAIL else "support_recipient"
            out["support_recipient"] = words[host].replace("{mail}", _mailto(mail))
            out["support"] = out["support"].replace("{mail}", _mailto(mail))
            if mail == contact:
                out["support_rights"] += words["support_rights_mail"]
        if team.settings(cfg)["phone"]["number"]:       # without one, not a word about a telephone
            out |= {name: out[name] + text for name, text in json.loads((WEB / "privacy-phone.json").read_text(encoding="utf-8"))[lang].items()}
        if suite := team.workspace(cfg):
            words = json.loads((WEB / "privacy-google.json").read_text(encoding="utf-8"))[lang]
            at_google = words["google"]
            for name in ("support_toc", "support", "support_recipient"):
                out[name] += re.sub(r"\{(booking|booked|purpose|kept|bin|meet)\}", lambda m: words[m[1]] if suite["hours"] else "", words[name])
    if human:
        telegram = json.loads((WEB / "privacy-telegram.json").read_text(encoding="utf-8"))[lang] if support_settings(cfg)["telegram"] else {}      # off: not a word about it
        # what the owner asks their secretariat there (team/secretary.py): the same
        desk = json.loads((WEB / "privacy-secretary.json").read_text(encoding="utf-8"))[lang] if telegram and support_settings(cfg)["secretary"] and team.active(cfg) else {}
        out |= {name: out[name] + telegram.get(name, "") + desk.get(name, "") for name in ("support_toc", "support", "support_recipient")}
        for mark, text in (("asked", desk.get("asked", "")), ("telegram", telegram.get("telegram", "") + at_google), ("meeting", telegram.get("meeting", "") if suite and suite["hours"] else ""), ("summary", telegram.get("summary", "") if team.active(cfg) else ""), ("days", days), ("draft", out["support_draft"] if ask else "")):
            out["support"] = out["support"].replace(f"{{{mark}}}", text)
    if ask:
        out["assistant"] = out["assistant"].replace("{draft}", out["assistant_draft"] if human else "")
    return out


PRIVACY_LEAD = {"fr": "Ce que BeMeshLink reçoit du réseau radio MeshCore, ce qu’il garde, combien de temps, et comment masquer ou effacer votre nœud.",
                "nl": "Wat BeMeshLink van het MeshCore-radionetwerk ontvangt, wat het bewaart, hoe lang, en hoe u uw node verbergt of wist.",
                "en": "What BeMeshLink receives from the MeshCore radio network, what it keeps, for how long, and how to hide or erase your node."}


def render_privacy(lang="fr", cfg=None, brand="BeMeshLink", origin=""):
    """The privacy policy and legal notice: web/privacy.<lang>.html in the page shell, one self-contained file
    readable without JavaScript."""
    values = privacy_values(lang, DEFAULT_CONFIG if cfg is None else cfg)
    body = (WEB / f"privacy.{lang}.html").read_text(encoding="utf-8")
    body = re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], body)   # KeyError: a token the page must not carry
    title = PRIVACY_TITLES[lang]
    return page(lang, f"{title} · {brand}", f'<main class="pg-main" id="content">\n{body}\n</main>', pages=PRIVACY_PAGES, css=_css("privacy"),
                brand=brand, home=HOMES[lang] if origin else None, links=head_links(lang, PRIVACY_CANONICAL, title, PRIVACY_LEAD[lang], brand, origin))


def render_404(brand="BeMeshLink"):
    """The page Caddy (and GitHub Pages) serves for unknown paths: self-contained, with system fonts rather
    than the embedded face. Links are absolute because a 404 can answer at any depth, on any host."""
    pages = {"fr": PORTAL, "nl": PORTAL + "nl", "en": PORTAL + "en"}
    said = {"fr": ("Cette adresse ne mène nulle part", "Le lien est peut-être ancien, ou le répéteur n’est plus suivi.", ("Carte du réseau", ""), ("Tous les répéteurs", "#repeaters"), ("Rejoindre le réseau", "#join")),
            "nl": ("Dit adres leidt nergens heen", "Misschien is de link oud, of wordt de repeater niet meer gevolgd.", ("Netwerkkaart", ""), ("Alle repeaters", "#repeaters"), ("Meedoen", "#join")),
            "en": ("This address leads nowhere", "The link may be old, or the repeater is no longer followed.", ("Network map", ""), ("All repeaters", "#repeaters"), ("Join the network", "#join"))}
    parts = []
    for lang, (heading, why, *ways) in said.items():
        tag, css = ("h1", ' class="page-title"') if lang == "fr" else ("h2", "")
        links = " · ".join(f'<a href="{pages[lang]}{view}">{label}</a>' for label, view in ways)
        parts.append(f'<section lang="{lang}"><{tag}{css}>{heading}</{tag}><p>{why}</p><p>{links}</p></section>')
    out = page("fr", f"Page introuvable · {brand}", f'<main class="pg-main" id="content">{"".join(parts)}</main>', pages=pages, brand=brand,
               css=_css(font=False), home=PORTAL, links='<meta name="robots" content="noindex">', root=PORTAL)
    return out.replace(CURRENT, "")      # the page exists in no language of its own
