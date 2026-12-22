"""Render the self-contained dashboard (single HTML file, GitHub Pages friendly)."""
from __future__ import annotations

import base64
import html
import json
import re
from os import environ
from urllib.parse import quote, urlsplit
from datetime import datetime, timezone
from pathlib import Path

from .api import INCIDENTS_FEED, MCP_PATH, PREFIX, openapi
from .belgium import PORTAL
from .config import DEFAULT_CONFIG, enabled_sources, local_broker, source_label

WEB = Path(__file__).with_name("web")
DEFAULT_LEGAL = DEFAULT_CONFIG["legal"]   # the owner placeholders of the privacy page, listed once
# Map libraries the dashboard loads on demand, served beside index.html (cli.py copies them):
# MapLibre's CSP build runs its worker from a file, as the production policy allows no blob: worker.
MAP_ASSETS = {"maplibre": "vendor/maplibre-gl-5.24.2-csp.js", "worker": "vendor/maplibre-gl-5.24.2-csp-worker.js",
              "pmtiles": "vendor/pmtiles-4.5.0.js"}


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


HOME_LEVELS = {"ok": "The network is working well", "warn": "The network is working, with some problems", "bad": "The network is badly disrupted"}
HOME_OUTAGES = 4


def followed_out(report):
    """The followed repeaters whose outage is declared, the latest to go silent first: the open ones of
    /statut (pages.py), as frontend/src/lib/outages.ts counts them."""
    since = lambda n: n["silent_since"] if n.get("silent_since") is not None else n["outage_start"]
    return sorted((n for n in report.get("nodes") or [] if n.get("region") and n.get("status") != "retired"
                   and n.get("measurable") is not False and n.get("outage_start") is not None), key=lambda n: (-since(n), n["pk"]))


def _home_sentence(report, tr, lang):
    """What the light rests on, sentence by sentence, with the words of frontend/src/lib/outages.ts."""
    s, out = report.get("summary") or {}, followed_out(report)
    if not s:
        return ""
    now = report["meta"]["generated"]
    fresh = sum(now - (n["silent_since"] if n.get("silent_since") is not None else n["outage_start"]) < 86400 for n in out)
    fill = lambda text, *values: tr(text).format(*values)
    up, total = (s.get("repeaters_followed_up", s.get("repeaters_up")), s.get("repeaters_followed", s.get("repeaters_in_service")))
    parts = [fill("{0} of {1} followed repeaters are up.", _figure(up, lang), _figure(total, lang)),
             tr("None is out.") if not out else tr("One is out.") if len(out) == 1
             else fill("{0} are out, {1} of them for less than a day.", len(out), fresh) if fresh else fill("{0} are out.", len(out))]
    doubt = (total or 0) - (up or 0) - len(out)          # neither up nor out: the three add up to the total
    if doubt > 0:
        parts.append(tr("One is uncertain.") if doubt == 1 else fill("{0} are uncertain.", doubt))
    if "traffic_low" in s.get("reasons", ()):
        parts.append(fill("Relayed traffic is at {0} of its usual level.", _percent(s["flow_ratio"], lang)))
    if "low_score" in s.get("reasons", ()):
        parts.append(tr("The health score is unusually low."))
    return " ".join(parts)


def _home_first_paint(report, messages, lang):
    """The verdict, its reasons, the latest outages and the figures of the home view, written into the page so
    they paint before the report (several MB) has arrived and been parsed; the React home
    (frontend/src/views/home) then draws them with the same words and figures."""
    tr = lambda text: html.escape(messages.get(text, text), quote=False)
    s = report.get("summary") or {}
    level = s.get("level") if s.get("level") in HOME_LEVELS else "warn"
    people = s.get("coverage_people")
    findings = "".join(f"<li>{html.escape(n.get('name') or n['pk'][:8])}</li>" for n in followed_out(report)[:HOME_OUTAGES]) if s else ""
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


def atlas_js() -> str:
    """The vendored 3D helpers (three.js maths, MIT) the relief engine reads as the global Atlas."""
    vendor = WEB / "vendor"
    licenses = (vendor / "atlas-LICENSE.txt").read_text(encoding="utf-8")
    return f"/*! {licenses} */\n" + (vendor / "atlas.js").read_text(encoding="utf-8").replace("</script", "<\\/script")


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
            r'\b(?:aria-label|title|placeholder|content|data-copied|data-failed)="(?P<text>[^"]+)"', translated, part))

    # only the markup: a script (the dashboard's whole bundle) carries its own translations
    parts = re.split(r"(<script\b[^>]*>.*?</script>)", template, flags=re.S)
    return "".join(part if i % 2 else markup(part) for i, part in enumerate(parts))


# Dashboard languages: label in the language itself, page and PWA manifest. French is the default page.
LANGUAGES = {"fr": ("Français", "index.html", "manifest.webmanifest"),
             "nl": ("Nederlands", "index.nl.html", "manifest.nl.webmanifest"),
             "en": ("English", "index.en.html", "manifest.en.webmanifest")}


def _languages(lang):
    """The dashboard in the other languages, for the header and the menu."""
    return [{"code": code, "href": page, "label": name} for code, (name, page, _) in LANGUAGES.items() if code != lang]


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
LATE_KEYS = {"coverage": ("clutter", "field", "main", "learned")}   # parts of a first section that can wait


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


def split_view(packed: dict) -> tuple[dict, dict]:
    """(what the page embeds before the app, the sections that follow it): "late" tells the app to expect the second."""
    first, late = {}, {}
    for name, section in packed["view"].items():
        if name not in FIRST_SECTIONS:
            late[name] = section
            continue
        waits = LATE_KEYS.get(name, ()) if isinstance(section, dict) else ()
        if rest := {k: section[k] for k in waits if k in section}:
            late[name] = rest
            section = {k: v for k, v in section.items() if k not in waits}
        first[name] = section
    return {"~": packed["~"], "late": bool(late), "view": first}, late


def _shell_links(region_meta, lang):
    """Menu links that depend on the deployment: the ideas board, the community leaderboards, the BBS."""
    links = []
    if region_meta.get("code") == "be":
        from .compute.community import PAGES, enabled
        boards = enabled()
        labels = {"fr": {"workers": "Calculateurs bénévoles", "compute": "Classement calcul", "wardrive": "Classement wardriving"},
                  "nl": {"workers": "Vrijwillige rekenaars", "compute": "Klassement rekenwerk", "wardrive": "Klassement wardriving"},
                  "en": {"workers": "Volunteer workers", "compute": "Compute leaderboard", "wardrive": "Wardriving leaderboard"}}[lang]
        if environ.get("BEMESH_FEEDBACK") == "1":   # the ideas and bugs board (feedback.py), served by the same origin
            links.append({"href": "/idees" if lang == "fr" else "/ideas",
                          "label": {"fr": "Idées et bugs", "nl": "Ideeën en bugs", "en": "Ideas and bugs"}[lang]})
        links += [{"href": url, "label": labels[board]} for url, board in PAGES.items() if board in boards]
        links.append({"href": "flash.en.html" if lang == "en" else "flash.html",
                      "label": {"fr": "Installer sur un T-Deck", "nl": "Installeren op een T-Deck", "en": "Install on a T-Deck"}[lang]})
        if region_meta.get("node_page"):    # hide, export or erase one's own node (mynode.py), config privacy.self_service
            from .mynode import PAGES as NODE_PAGES
            links.append({"href": NODE_PAGES[lang], "label": NODE_TITLES[lang]})
    bbs = region_meta.get("bbs_url") or ""
    if bbs.startswith("https://"):  # optional link to the separate BBS service, off unless configured
        links.append({"href": bbs, "label": "BBS"})
    links.append({"href": PRIVACY_PAGES[lang], "label": PRIVACY_TITLES[lang]})
    return links


def render(report: dict, path: str | Path, lang: str = "fr", ask: bool = False):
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
    network_link, network_label = PORTAL, "Belgian networks"
    canonical = ""
    alternates = "".join(f'<link rel="alternate" hreflang="{code}" href="{page}">'
                         for code, (_, page, _) in LANGUAGES.items() if code != lang)
    if region_meta.get("code") == "be":
        network_link, network_label = ("scan.html" if french else "scan.en.html"), "Street scan"
        # Absolute URLs matching the clean paths Caddy serves (/, /nl, /en), self-reference and x-default included.
        urls = {"fr": PORTAL, "nl": PORTAL + "nl", "en": PORTAL + "en", "x-default": PORTAL}
        canonical = (f'<link rel="canonical" href="{urls[lang]}">\n'
                     f'<meta property="og:url" content="{urls[lang]}">')
        alternates = "".join(f'<link rel="alternate" hreflang="{code}" href="{url}">' for code, url in urls.items())
        feed_title = {"fr": "Pannes du réseau", "nl": "Storingen in het netwerk", "en": "Network outages"}[lang]
        alternates += f'<link rel="alternate" type="application/atom+xml" title="{feed_title}" href="{PORTAL}{INCIDENTS_FEED[1:]}?lang={lang}">'
    template_path = WEB / "app" / "index.html"
    if not template_path.exists():
        raise FileNotFoundError(f"{template_path} is missing: build it with `npm --prefix frontend run build`")
    template = template_path.read_text(encoding="utf-8")
    out = _localize_template(template, messages) if messages else template
    shell = {
        "lang": lang, "brand": brand, "region": region, "links": _shell_links(region_meta, lang),
        "languages": _languages(lang), "apiPage": "api.html" if french else "api.en.html",
        "networkLink": {"href": network_link, "label": messages.get(network_label, network_label)},
        "generated": gen if m.get("last_reception", m["generated"]) is not None else "—",
        "generatedIso": gen_dt.strftime("%Y-%m-%dT%H:%M:%SZ"), "window": f"{m['window_h']:g}",
        "sources": sources or {"fr": "base locale", "nl": "lokale opslag", "en": "local store"}[lang],
        "compute": str(m.get("compute_s", "")),
        **({"ask": True} if ask else {}),    # the assistant (assistant/) answers on this server: show its view
    }
    first, late = split_view(pack(dashboard_view(report)))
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
        "__MAP_ASSETS__": html.escape(json.dumps(MAP_ASSETS)),
        "__HEAD_STYLES__": f"<style>{theme_css(font=False)}</style>",
        "__FONT_STYLES__": f"<style>{fonts_css()}</style>",   # 100 KB: after the first paint, which it would hold back
        "__THEME_JS__": (WEB / "theme.js").read_text(encoding="utf-8"),
        "__ATLAS_JS__": atlas_js(),
        "__TRANSLATIONS__": _script_json(messages),
        "__SHELL__": _script_json(shell),
        "__DATA__": _script_json(first),
        "__LATE_DATA__": _script_json(late),
        **_home_first_paint(report, messages, lang),
    }
    # Substitute in one pass so names and embedded assets cannot trigger a second replacement.
    out = re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), out)
    Path(path).write_text(out, encoding="utf-8")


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
    french = lang == "fr"
    messages = json.loads((WEB / "api.fr.json").read_text(encoding="utf-8")) if french else {}
    template = _localize_template((WEB / "api.html").read_text(encoding="utf-8"), messages)
    routes = []
    open_response = html.escape(messages.get("Open JSON response", "Open JSON response"))
    for path, methods in openapi()["paths"].items():
        operation = methods["get"]
        title = operation["summary"]
        title = html.escape(messages.get(title, title))
        fields = "".join(_api_field(parameter, messages) for parameter in operation["parameters"])
        routes.append(
            '<details class="api-route">'
            f'<summary><span class="verb">GET</span><code class="route-path">{path}</code>'
            f'<span class="route-title">{title}</span></summary>'
            f'<form data-endpoint="{html.escape(origin + path, quote=True)}">'
            f'<div class="api-fields">{fields}</div>'
            f'<button type="submit" class="btn" hidden>{open_response}</button></form></details>'
        )
    pages = {"fr": "api.html", "en": "api.en.html"}
    if origin + "/" == PORTAL:  # the national site: absolute canonical and alternates, as on the dashboard
        links = f'<link rel="canonical" href="{PORTAL}{pages[lang]}">' + "".join(
            f'<link rel="alternate" hreflang="{code}" href="{PORTAL}{page}">' for code, page in pages.items())
    else:
        other = "en" if french else "fr"
        links = f'<link rel="alternate" hreflang="{other}" href="{pages[other]}">'
    assets = {
        "__BRAND__": html.escape(brand),
        "__LANG__": lang,
        "__LINKS__": links,
        "__OTHER_LANG__": "en" if french else "fr",
        "__OTHER_LANG_SHORT__": "EN" if french else "FR",
        "__OTHER_LABEL__": "English" if french else "Français",
        "__OTHER_PAGE__": "api.en.html" if french else "api.html",
        "__DASHBOARD__": "index.html" if french else "index.en.html",
        "__NODES_URL__": html.escape(f"{origin}{PREFIX}/nodes", quote=True),
        "__MCP_URL__": html.escape(origin + MCP_PATH, quote=True),
        "__ROUTES__": "\n".join(routes),
        "__ICON__": icon_uri(),
        "__THEME_CSS__": theme_css(),
        "__THEME_JS__": (WEB / "theme.js").read_text(encoding="utf-8"),
        "__API_CSS__": (WEB / "api.css").read_text(encoding="utf-8"),
        "__API_JS__": (WEB / "api.js").read_text(encoding="utf-8"),
        "__LEGAL__": legal_footer(lang),
    }
    return re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), template)


def render_scan_viewer(brand="BeMeshLink"):
    """The private viewer of the walks (French only: one operator), one self-contained file."""
    assets = {
        "__TITLE__": html.escape(f"Scans de rue · visualiseur · {brand}"),
        "__BRAND__": html.escape(brand),
        "__ICON__": icon_uri(),
        "__THEME_CSS__": theme_css(),
        "__LEAFLET_CSS__": (WEB / "vendor" / "leaflet.css").read_text(encoding="utf-8"),
        "__LEAFLET_JS__": (WEB / "vendor" / "leaflet.js").read_text(encoding="utf-8").replace("</script", "<\\/script"),
        "__JS__": (WEB / "scan-viewer.js").read_text(encoding="utf-8").replace("</script", "<\\/script"),
    }
    template = (WEB / "scan-viewer.html").read_text(encoding="utf-8")
    return re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), template)


def render_scan(lang="fr", brand="BeMeshLink"):
    """The street scan page (pilot): one self-contained file, French or English."""
    french = lang == "fr"
    messages = json.loads((WEB / "scan.fr.json").read_text(encoding="utf-8")) if french else {}
    template = (WEB / "scan.html").read_text(encoding="utf-8")
    out = _localize_template(template, messages) if french else template
    title = "Scan de rue" if french else "Street scan"
    assets = {
        "__LANG__": lang,
        "__TITLE__": html.escape(f"{title} · {brand}"),
        "__BRAND__": html.escape(brand),
        "__ICON__": icon_uri(),
        "__OTHER_LANG__": "en" if french else "fr",
        "__OTHER_LANG_SHORT__": "EN" if french else "FR",
        "__OTHER_PAGE__": "scan.en.html" if french else "scan.html",
        "__OTHER_LABEL__": "English" if french else "Français",
        "__DASHBOARD__": "index.html" if french else "index.en.html",
        "__THEME_CSS__": theme_css(),
        "__THEME_JS__": (WEB / "theme.js").read_text(encoding="utf-8"),
        "__CSS__": (WEB / "scan.css").read_text(encoding="utf-8"),
        "__TRANSLATIONS__": _script_json(messages),
        "__JS__": (WEB / "scan.js").read_text(encoding="utf-8").replace("</script", "<\\/script"),
        "__LEGAL__": legal_footer(lang),
    }
    return re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), out)


def render_feedback(lang="fr", brand="BeMeshLink"):
    """The ideas and bugs board (feedback.py): one self-contained file, French or English."""
    french = lang == "fr"
    messages = json.loads((WEB / "feedback.fr.json").read_text(encoding="utf-8")) if french else {}
    template = (WEB / "feedback.html").read_text(encoding="utf-8")
    out = _localize_template(template, messages) if french else template
    title = "Idées et bugs" if french else "Ideas and bugs"
    pages = {"fr": "idees", "en": "ideas"}  # served by the national origin only (BEMESH_FEEDBACK)
    assets = {
        "__LANG__": lang,
        "__LINKS__": f'<link rel="canonical" href="{PORTAL}{pages[lang]}">' + "".join(
            f'<link rel="alternate" hreflang="{code}" href="{PORTAL}{page}">' for code, page in pages.items()),
        "__TITLE__": html.escape(f"{title} · {brand}"),
        "__BRAND__": html.escape(brand),
        "__ICON__": icon_uri(),
        "__OTHER_LANG__": "en" if french else "fr",
        "__OTHER_LANG_SHORT__": "EN" if french else "FR",
        "__OTHER_PAGE__": "/ideas" if french else "/idees",
        "__OTHER_LABEL__": "English" if french else "Français",
        "__DASHBOARD__": "/" if french else "/en",
        "__THEME_CSS__": theme_css(),
        "__THEME_JS__": (WEB / "theme.js").read_text(encoding="utf-8"),
        "__CSS__": (WEB / "feedback.css").read_text(encoding="utf-8"),
        "__TRANSLATIONS__": _script_json(messages),
        "__JS__": (WEB / "feedback.js").read_text(encoding="utf-8").replace("</script", "<\\/script"),
        "__LEGAL__": legal_footer(lang),
    }
    return re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), out)


FLASH_PAGES = {"fr": "flash.html", "en": "flash.en.html"}
ESPTOOL = "vendor/esptool-js-0.7.1.js"   # loaded by flash.js on the first install (Web Serial flasher)


def render_flash(lang="fr", brand="BeMeshLink"):
    """The T-Deck web flasher (flash.js): one self-contained file, French or English, plus ESPTOOL beside it."""
    french = lang == "fr"
    messages = json.loads((WEB / "flash.fr.json").read_text(encoding="utf-8")) if french else {}
    out = _localize_template((WEB / "flash.html").read_text(encoding="utf-8"), messages) if french else (
        WEB / "flash.html").read_text(encoding="utf-8")
    title = "Installer BeMeshLink sur un T-Deck" if french else "Install BeMeshLink on a T-Deck"
    other = "en" if french else "fr"
    assets = {
        "__LANG__": lang,
        "__LINKS__": "".join(f'<link rel="alternate" hreflang="{code}" href="{page}">' for code, page in FLASH_PAGES.items()),
        "__TITLE__": html.escape(f"{title} · {brand}"),
        "__BRAND__": html.escape(brand),
        "__ICON__": icon_uri(),
        "__OTHER_LANG__": other,
        "__OTHER_LANG_SHORT__": other.upper(),
        "__OTHER_PAGE__": FLASH_PAGES[other],
        "__OTHER_LABEL__": "English" if french else "Français",
        "__DASHBOARD__": "index.html" if french else "index.en.html",
        "__THEME_CSS__": theme_css(),
        "__THEME_JS__": (WEB / "theme.js").read_text(encoding="utf-8"),
        "__CSS__": (WEB / "flash.css").read_text(encoding="utf-8"),
        "__TRANSLATIONS__": _script_json(messages),
        "__JS__": (WEB / "flash.js").read_text(encoding="utf-8").replace("</script", "<\\/script"),
        "__LEGAL__": legal_footer(lang),
    }
    return re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), out)


# Privacy policy and legal notice, one page per dashboard language. /privacy (Caddy, api.py) is the French
# page: the address the Android app and its Play listing give.
NODE_TITLES = {"fr": "Mon nœud", "nl": "Mijn node", "en": "My node"}
# what an erasure really does here: the queue job only runs when the publisher turned it on (config privacy.erase_queue)
NODE_ERASE = {
    True: {"fr": "Le nœud est masqué tout de suite, puis tout ce que nous gardons à son sujet est supprimé {after}. D'ici là, « Montrer » annule tout.",
           "nl": "De node wordt meteen verborgen, daarna wordt alles wat we erover bewaren gewist {after}. Tot dan maakt \"Tonen\" alles ongedaan.",
           "en": "The node is hidden at once, then everything we keep about it is deleted {after}. Until then, \"Show\" undoes it all."},
    False: {"fr": "Le nœud est masqué tout de suite. L'éditeur supprime ensuite lui-même ce que nous gardons à son sujet, au plus tôt {after} et dans le mois. D'ici là, « Montrer » annule tout.",
            "nl": "De node wordt meteen verborgen. De uitgever wist daarna zelf wat we erover bewaren, ten vroegste {after} en binnen een maand. Tot dan maakt \"Tonen\" alles ongedaan.",
            "en": "The node is hidden at once. The publisher then deletes what we keep about it by hand, no sooner than {after} and within a month. Until then, \"Show\" undoes it all."}}
NODE_AFTER = {"fr": "{} après votre preuve", "nl": "{} na uw bewijs", "en": "{} after your proof"}


NODE_HOW = {
    True: {"fr": 'La page <a href="/noeud">Mon nœud</a> masque, montre, exporte ou efface un nœud, sans compte : la radio prouve qu\'elle est la vôtre en envoyant une annonce signée portant un code à usage unique. Vous pouvez aussi écrire à {{email}} en indiquant la clé publique : nous répondons dans le mois et pouvons demander la même preuve.',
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


def render_node(lang="fr", cfg=None, brand="BeMeshLink"):
    """The "my node" page (mynode.py): one self-contained file per language, in the flasher's shell."""
    from .mynode import PAGES
    messages = json.loads((WEB / f"node.{lang}.json").read_text(encoding="utf-8")) if lang != "en" else {}
    assets = {
        "__LANG__": lang,
        "__TITLE__": html.escape(f"{NODE_TITLES[lang]} · {brand}"),
        "__LINKS__": f'<link rel="canonical" href="{PAGES[lang]}">' + "".join(
            f'<link rel="alternate" hreflang="{code}" href="{page}">' for code, page in PAGES.items()),
        "__BRAND__": html.escape(brand),
        "__ICON__": icon_uri(),
        "__DASHBOARD__": {"fr": "/", "nl": "/nl", "en": "/en"}[lang],
        "__LANGUAGES__": "".join(
            f'<a class="fl-lang" href="{page}" hreflang="{code}" lang="{code}"{CURRENT if code == lang else ""}>{code.upper()}</a>'
            for code, page in PAGES.items()),
        "__THEME_CSS__": theme_css(),
        "__THEME_JS__": (WEB / "theme.js").read_text(encoding="utf-8"),
        "__CSS__": (WEB / "flash.css").read_text(encoding="utf-8") + (WEB / "node.css").read_text(encoding="utf-8"),
        "__ERASE__": node_erasure(lang, DEFAULT_CONFIG if cfg is None else cfg),
        "__PRIVACY__": PRIVACY_PAGES[lang] + "#radio",
        "__TRANSLATIONS__": _script_json(messages),
        "__JS__": (WEB / "node.js").read_text(encoding="utf-8").replace("</script", "<\\/script"),
        "__LEGAL__": legal_footer(lang),
    }
    out = _localize_template((WEB / "node.html").read_text(encoding="utf-8"), messages)
    return re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), out)


PRIVACY_PAGES = {"fr": "privacy.html", "nl": "privacy.nl.html", "en": "privacy.en.html"}
PRIVACY_TITLES = {"fr": "Vie privée et mentions légales", "nl": "Privacy en wettelijke vermeldingen",
                  "en": "Privacy and legal notice"}
LEGAL_LINKS = {"fr": ("Vie privée", "Mentions légales"), "nl": ("Privacy", "Wettelijke vermeldingen"),
               "en": ("Privacy", "Legal notice")}
TODO = {"fr": "à compléter\u00a0:", "nl": "in te vullen:", "en": "to be completed:"}
COMPANY = {"fr": "numéro d'entreprise", "nl": "ondernemingsnummer", "en": "enterprise number"}
# head links: /privacy (the address the app, its Play listing and the sitemap give) is the French page's canonical
PRIVACY_CANONICAL = {**PRIVACY_PAGES, "fr": "privacy"}
DAYS = {"fr": "{} jours", "nl": "{} dagen", "en": "{} days"}
FOREVER = {"fr": "sans limite de durée\u00a0: aucune suppression automatique n'est réglée",
           "nl": "zonder termijn: er is geen automatische verwijdering ingesteld",
           "en": "without a time limit: no automatic deletion is set"}


def legal_links(lang):
    """Links to the privacy page and its legal notice: relative, as every page sits at the site root."""
    page = PRIVACY_PAGES.get(lang, PRIVACY_PAGES["en"])
    privacy, legal = LEGAL_LINKS.get(lang, LEGAL_LINKS["en"])
    return f'<a href="{page}">{privacy}</a><a href="{page}#legal">{legal}</a>'


def legal_footer(lang):
    """The discreet footer every standalone page carries."""
    return f'<footer class="legal-foot">{legal_links(lang)}</footer>'


# The privacy page's account of where the packets come from, built from the enabled sources of the config.
SOURCE_TEXT = {
    "fr": {"feeds": "BeMeshLink les reçoit de {}.", "analyzer": "l'analyseur CoreScope {} ({}), qui est un responsable de traitement distinct",
           "broker": "du serveur MQTT {} ({}), qui est un responsable de traitement distinct", "controller": " exploité par {}",
           "and": " et ", "own": "Les observateurs reliés à notre serveur MQTT alimentent aussi les analyses, comme les autres sources.",
           "live": "Les réceptions des observateurs reliés à notre serveur MQTT n'alimentent que le flux en direct, pas les analyses.",
           "map": "Une fois par jour, BeMeshLink lit aussi la carte publique {} ({}) et garde les répéteurs et salons belges dont "
                  "l'annonce signée est valide (clé, nom, position), pour montrer ceux qu'aucun de nos observateurs n'a identifiés ; "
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
    from .scan import DEFAULTS as SCAN

    from .store import Store

    def days(value):   # None: no purge; 0 really deletes at once (Store.prune, scanwork)
        return html.escape(FOREVER[lang] if value is None else DAYS[lang].format(f"{value:g}"))

    values = _assistant_notice(lang, cfg)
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
            values[key] = f'<a href="mailto:{html.escape(value, quote=True)}">{html.escape(value)}</a>'
        else:
            values[key] = html.escape(str(value))
    how = NODE_HOW[{**DEFAULT_CONFIG["privacy"], **(cfg.get("privacy") or {})}["self_service"] is True][lang]
    values.update(node_how=how.replace("{{email}}", values["email"]).replace(" :", "\u00a0:"), node_erase=node_erasure(lang, cfg))
    scan = {**SCAN, **(cfg.get("street_scan") or {})}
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
                  scan_positions=days(scan["positions_retention_days"]),
                  scan_originals=days(scan["retention_days"]),
                  scan_results=days(scan["results_retention_days"] or None),   # 0: scanwork never purges results
                  **source_values(lang, cfg))
    return values


def _assistant_notice(lang, cfg):
    """The parts of the privacy page about the assistant (web/privacy-assistant.json): empty while it is off."""
    keys = ("assistant_toc", "assistant", "assistant_recipient")
    if not (cfg.get("assistant") or {}).get("enabled"):
        return dict.fromkeys(keys, "")
    texts = json.loads((WEB / "privacy-assistant.json").read_text(encoding="utf-8"))[lang]
    return {key: texts[key] for key in keys}


CURRENT = ' aria-current="page"'


def render_privacy(lang="fr", cfg=None, brand="BeMeshLink"):
    """The privacy policy and legal notice: web/privacy.<lang>.html in the page shell, one self-contained file
    readable without JavaScript."""
    values = privacy_values(lang, DEFAULT_CONFIG if cfg is None else cfg)
    body = (WEB / f"privacy.{lang}.html").read_text(encoding="utf-8")
    body = re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], body)   # KeyError: a token the page must not carry
    assets = {
        "__LANG__": lang,
        "__TITLE__": html.escape(f"{PRIVACY_TITLES[lang]} · {brand}"),
        "__LINKS__": f'<link rel="canonical" href="{PRIVACY_CANONICAL[lang]}">' + "".join(
            f'<link rel="alternate" hreflang="{code}" href="{page}">' for code, page in PRIVACY_CANONICAL.items()),
        "__BRAND__": html.escape(brand),
        "__ICON__": icon_uri(),
        "__DASHBOARD__": LANGUAGES[lang][1],
        "__LANGUAGES__": "".join(
            f'<a href="{page}" hreflang="{code}" lang="{code}"{CURRENT if code == lang else ""}>{code.upper()}</a>'
            for code, page in PRIVACY_PAGES.items()),
        "__THEME_CSS__": theme_css(),
        "__THEME_JS__": (WEB / "theme.js").read_text(encoding="utf-8"),
        "__CSS__": (WEB / "privacy.css").read_text(encoding="utf-8"),
        "__CONTENT__": body,
        "__LEGAL__": legal_footer(lang),
    }
    return re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), (WEB / "privacy.html").read_text(encoding="utf-8"))


def render_404(brand="BeMeshLink"):
    """The page Caddy (and GitHub Pages) serves for unknown paths: self-contained, with system fonts rather
    than the embedded face. Links are absolute because a 404 can answer at any depth, on any host."""
    brand = html.escape(brand)
    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="robots" content="noindex">
<title>Page introuvable · {brand}</title>
<link rel="icon" type="image/svg+xml" href="{icon_uri()}">
<script>{(WEB / "theme.js").read_text(encoding="utf-8")}</script>
<style>{theme_css(font=False)}
main {{ max-width: 40rem; margin: 0 auto; padding: 0 var(--gutter) 48px; }}
.page-bar {{ margin-bottom: 32px; }}</style>
</head>
<body>
<main>
  <header class="page-bar"><a class="page-brand" href="{PORTAL}"><img src="{icon_uri()}" width="36" height="36" alt=""><strong>{brand}</strong></a></header>
  <h1 class="page-title">Page introuvable</h1>
  <p>Cette adresse ne mène nulle part. <a href="{PORTAL}">Retour à la carte du réseau</a>.</p>
  <p lang="nl">Pagina niet gevonden. <a href="{PORTAL}nl" hreflang="nl">Terug naar de netwerkkaart</a>.</p>
  <p lang="en">Page not found. <a href="{PORTAL}en" hreflang="en">Back to the network map</a>.</p>
</main>
</body>
</html>
"""
