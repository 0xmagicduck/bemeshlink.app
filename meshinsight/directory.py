"""Render the Belgian directory from the same registry used by deployment."""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from .belgium import BOUNDARIES, REGIONS, leaves, origin
from .config import DEFAULT_CONFIG, enabled_sources, source_label
from .render import WEB, _script_json, icon_uri, legal_links, theme_css

COPY = {
    "fr": {
        "title": "Le réseau MeshCore en Belgique",
        "intro": "Explorez les relais, la couverture et l’activité MeshCore par région, à partir des observations {sources}.",
        "national": "Tableau de bord national", "networks": "Réseaux régionaux",
        "map_label": "Carte interactive des provinces belges", "source": "Régions MeshCore · {sources}",
        "languages": "Langue", "skip": "Aller au contenu",
        "boundary_source": "Limites administratives · Statbel",
    },
    "nl": {
        "title": "Het MeshCore-netwerk in België",
        "intro": "Bekijk repeaters, dekking en MeshCore-activiteit per regio op basis van waarnemingen van {sources}.",
        "national": "Nationaal dashboard", "networks": "Regionale netwerken",
        "map_label": "Interactieve kaart van de Belgische provincies", "source": "MeshCore-regio’s · {sources}",
        "languages": "Taal", "skip": "Naar inhoud",
        "boundary_source": "Administratieve grenzen · Statbel",
    },
    "en": {
        "title": "The MeshCore network in Belgium",
        "intro": "Explore repeaters, coverage and MeshCore activity by region using observations from {sources}.",
        "national": "National dashboard", "networks": "Regional networks",
        "map_label": "Interactive map of Belgian provinces", "source": "MeshCore regions · {sources}",
        "languages": "Language", "skip": "Skip to content",
        "boundary_source": "Administrative boundaries · Statbel",
    },
}
ROUTES = {"fr": "/", "nl": "/nl", "en": "/en"}
FILES = {"fr": "belgium.html", "nl": "belgium.nl.html", "en": "belgium.en.html"}
GROUPS = ("be-bru", "be-vlg", "be-wal")


def _link(code, lang, css=""):
    title = html.escape(REGIONS[code][lang])
    url = origin(code)
    # BruMesh keeps its historical 18 km radio radius, wider than the Brussels-Capital polygon
    # drawn on the map: say so where the polygon links to it
    scope = REGIONS[code].get("scope", {}).get(lang)
    note = f" · {html.escape(scope)}" if scope else ""
    return (f'<a class="{css}" id="{code}" href="{url}/"><span><strong>{title}</strong>'
            f'<span class="host">{urlsplit(url).netloc}{note}</span></span><span class="arrow" aria-hidden="true">↗</span></a>')


def publish(out: Path, cfg: dict | None = None):
    sources = ", ".join(source_label(src) for src in enabled_sources(cfg or DEFAULT_CONFIG))
    areas = json.loads(BOUNDARIES.read_text(encoding="utf-8"))
    group_of = {leaf: group for group in GROUPS for leaf in leaves(group)}
    for area in areas["features"]:
        area["properties"]["group"] = group_of[area["id"]]
    template = (WEB / "belgium.html").read_text(encoding="utf-8")
    assets = {
        "AREAS": _script_json(areas),
        "ICON": icon_uri(),
        "THEME_CSS": theme_css(),
        "CSS": "".join((WEB / f"{name}.css").read_text(encoding="utf-8") for name in ("page", "belgium")),
        "JS": (WEB / "belgium.js").read_text(encoding="utf-8"),
        "LEAFLET_CSS": (WEB / "vendor" / "leaflet.css").read_text(encoding="utf-8"),
        "LEAFLET_JS": (WEB / "vendor" / "leaflet.js").read_text(encoding="utf-8"),
    }
    out.mkdir(parents=True, exist_ok=True)
    for lang, name in FILES.items():
        groups = []
        for code in GROUPS:
            provinces = sorted(REGIONS[code].get("children", []), key=lambda leaf: REGIONS[leaf][lang])
            members = "".join(f'<li>{_link(leaf, lang, "region-link")}</li>' for leaf in provinces)
            groups.append(f'<section class="group"><h3>{_link(code, lang)}</h3>'
                          + (f"<ul>{members}</ul>" if members else "") + "</section>")
        values = {**{key.upper(): html.escape(value.replace("{sources}", sources)) for key, value in COPY[lang].items()},
                  **assets, "LANG": lang, "SELF": ROUTES[lang], "COUNTRY": REGIONS["be"][lang],
                  "NATIONAL_URL": {"en": "/index.en.html", "nl": "/index.nl.html"}.get(lang, "/index.html"),
                  "DIRECTORY": "".join(groups), "LEGAL_LINKS": legal_links(lang),
                  **{f"{other.upper()}_CURRENT": 'aria-current="page"' if lang == other else "" for other in ROUTES}}
        target = out / name
        stage = target.with_suffix(".tmp")
        stage.write_text(re.sub(r"__([A-Z_]+)__", lambda m: values[m[1]], template), encoding="utf-8")
        stage.chmod(0o644)
        stage.replace(target)
