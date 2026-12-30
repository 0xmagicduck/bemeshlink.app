"""Configuration (defaults target the Brussels mesh; override with a JSON file)."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from urllib.parse import urlsplit

# What the operator of the ON8AR analyzer asks of who reads it (docs/installation.md). enabled_sources imposes it on every
# config: with our key, new packets only (neither directory), a request a minute at most, here one round every five.
ON8AR = "analyzer.on8ar.eu"
ON8AR_TERMS = {"api_key_env": "MESHINSIGHT_ON8AR_KEY", "observers": False, "seed_nodes": False}
ON8AR_LEAST = {"gap_s": 60.0, "interval_s": 300.0}

DEFAULT_CONFIG = {
    "region": {
        "name": "Brussels",
        "lat": 50.8503,
        "lon": 4.3517,
        "radius_km": 18.0,
        "name_tokens": [
            "BE-BRU", "BRU-", "BRU_", "BRUSSEL", "BRUXEL", "IXELLES", "ELSENE", "UCCLE", "UKKEL",
            "SCHAERBEEK", "SCHAARBEEK", "ANDERLECHT", "MOLENBEEK", "ETTERBEEK", "FOREST", "VORST",
            "EVERE", "GANSHOREN", "KOEKELBERG", "WATERMAAL", "BOITSFORT", "WOLUWE", "JETTE",
            "AUDERGHEM", "OUDERGEM", "SAINT-GILLES", "SINT-GILLIS", "SAINT-JOSSE", "SINT-JOOST",
        ],
        "exclude_prefixes": ["NL-", "NL_", "DE-", "DE_", "LU-", "LU_", "FR-", "FR_"],
    },
    "window_hours": 24.0,
    "retention_days": 7.0,
    # days the bytes of the encrypted packets are kept (store.age_ciphertext); None: as long as the packet
    "ciphertext_days": None,
    "radio": {"sf": 8, "bw_khz": 62.5, "cr": 8},
    "liveness": {"failures_per_day": 1 / 30},   # prior outage rate per repeater (see analysis.liveness)
    # censored radio model (radio.py): receiver noise figure, SNR above which RSSI replaces it,
    # farthest never-decoded pair modelled, prior spread of transmitter / receiver effects
    "radio_model": {"noise_figure_db": 6.0, "sat_snr": 10.0, "max_pair_km": 60.0, "sigma_tx_db": 8.0, "sigma_rx_db": 6.0, "relay_links": True},
    "localization": {"enabled": True, "apply": True, "max_radius_km": 3.0, "wardrive": True,
                     "links": True, "links_days": 7.0,      # links between repeaters (placement.py) and days of them read
                     "links_apply": False},                 # let them correct a position in the models: a diagnostic until then
    # node planner (planner.py): see planner.DEFAULTS for every key
    "planner": {"grid_km": 1.5, "p_link": 0.5, "companion_offset_db": -20.0, "new_node_offset_db": 0.0, "upgrade_db": 6.0,
                "site_sigma_db": 4.0},      # spread of a site nobody measured, coverage map included
    # packet feeds, most trusted first: "corescope" (url, page_size, api_key_env: the variable that holds the operator's
    # key, gap_s: least seconds between two requests, observers and seed_nodes: read its two directories too), "mqtt" (host, port, tls,
    # websocket_path, topics, username or username_env, password_env) and "meshcore_map" (repeaters announced on
    # the MeshCore map). Every entry also takes "enabled", "name", "interval_s", "timeout_s" and, for the
    # privacy page, "label", "link" and "controller". config.example.json lists the known ones, all off but ON8AR
    "sources": [
        {"type": "corescope", "url": "https://analyzer.on8ar.eu"},
    ],
    "node_link_template": "https://analyzer.on8ar.eu/#/nodes/{pubkey}",
    "weights": {"liveness": 20, "reliability": 15, "resilience": 15, "rf": 15, "coverage": 15, "congestion": 10, "flow": 10},
    # tropospheric propagation forecast (tropo.py): off; asks Open-Meteo about every six hours when on
    "tropo": {"enabled": False},
    # weather and aircraft of the moment on the 3D map (sky.py): off; serve asks Open-Meteo and adsb.lol while somebody looks
    "sky": {"enabled": False},
    # MeshCore channels read in the browser (channels.py): off; the site then gives everybody the encrypted channel
    # messages of the last days. hidden_names: authors the page leaves out of the public channels
    "channels": {"enabled": False, "days": 7.0, "hidden_names": []},
    # the page where the owner of a repeater describes it (repeaters.py): off; the proof is the one of "privacy" below.
    # scans: and photographs it, for its own 3D model on the map (scans.py, the job "scans")
    "repeaters": {"enabled": False, "scans": False},
    # ideas and bugs board (feedback.py): days the hashed addresses are kept on posts and comments, and on votes
    "feedback": {"client_days": None, "vote_days": None},
    # compute pool (compute maintain): a worker unseen this many days loses its machine description and nickname
    "compute": {"retention_days": None},
    # private observers pilot (privobs.py): off; see privobs.DEFAULTS for every key
    "private_observers": {"enabled": False},
    # node rights (privacy.py): the "my node" page, and the erasures asked for there. A proven erasure hides the
    # node at once and waits erase_delay_days; nothing is ever deleted by itself unless erase_queue is true.
    "privacy": {"self_service": True, "erase_delay_days": 7.0, "erase_queue": False},
    # Merle, questions answered by Claude, and AI briefs (assistant/): on, silent until the host has a key; see
    # assistant.DEFAULTS and docs/assistant.md. "explicit" is written by load_config, never by hand
    "assistant": {"enabled": True, "explicit": False},
    # requests answered by a person in /admin (support.py): on, served only where /admin has its password;
    # retention_days counts from the closing of a request, or from its last message
    "support": {"enabled": True, "retention_days": 90},
    # the five AI agents who answer those requests alone (team/): on, in service only with serve --support-team; "web": two of them may ask
    # the internet through Anthropic; see team.DEFAULTS for the budget, the mailbox and the telephone, whose secrets are never here
    "team": {"enabled": True, "web": True},
    # privacy policy and legal notice (render.render_privacy): what only the site's owner knows, filled in once.
    # An empty value shows a visible "to be completed" marker on the page instead of inventing it.
    "legal": {
        "controller": None,      # name of the publisher and data controller
        "email": None,           # contact address for privacy requests
        "address": None,         # postal address of the controller
        "company_number": None,  # enterprise number (BCE/KBO, also the VAT number) if the publisher has one, e.g. "BE 0123.456.789"
        "log_retention": None,   # how long the server journal keeps the origin's logs, e.g. "30 jours"
        "transfers": None,       # safeguards for transfers outside the EU (Cloudflare, Hugging Face, GitHub)
    },
}


def enabled_sources(cfg: dict, *types: str) -> list[dict]:
    """The source entries in use, in the order of the config, of these types or of any."""
    return [on_terms(s) for s in cfg.get("sources") or () if isinstance(s, dict) and s.get("enabled", True) is not False
            and (not types or s.get("type") in types)]


def on_terms(src: dict) -> dict:
    """The entry with its operator's terms, whatever an older config says: a slower rhythm is kept, a faster one is not."""
    if src.get("type") != "corescope" or urlsplit(src.get("url") or "").hostname != ON8AR:
        return src
    return {**src, **ON8AR_TERMS, **{key: max(least, float(src.get(key) or 0)) for key, least in ON8AR_LEAST.items()}}


def source_label(src: dict) -> str:
    """How the site names a source: its ``label``, else its host."""
    if local_broker(src):
        return src.get("label") or "mqtt.bemeshlink.app"
    host = src.get("host") or urlsplit(src.get("url") or "").netloc or "map.meshcore.io"     # the only url with a default
    return src.get("label") or {"analyzer.on8ar.eu": "ON8AR", "map.meshcore.io": "MeshCore map"}.get(host, host)


def data_credits(names) -> list[dict]:
    """{label, href} of the analyzers among the source ``names`` of a report, for the credit on the map and the home."""
    hosts = [name.removeprefix("corescope:") for name in names if name.startswith("corescope:")]
    return [{"label": source_label({"host": host}), "href": f"https://{host}"} for host in dict.fromkeys(hosts)]


def local_broker(src: dict) -> bool:
    """Whether an ``mqtt`` source reads our own broker, which runs beside the collector."""
    return src.get("host") in ("127.0.0.1", "::1", "localhost", "mqtt.bemeshlink.app")


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def check_channels(settings):
    """Refuses a value the page, its privacy notice and its server would not read the same way."""
    days, names = settings["days"], settings["hidden_names"]
    if not isinstance(days, (int, float)) or not 0 < days <= 31:
        raise ValueError("channels.days must be a number of days, 31 at most")
    if not isinstance(names, list) or not all(isinstance(name, str) and name.strip() for name in names):
        raise ValueError("channels.hidden_names must be a list of names")


def load_config(path: str | Path | None) -> dict:
    given = json.loads(Path(path).read_text(encoding="utf-8")) if path else {}
    cfg = _merge(DEFAULT_CONFIG, given)
    check_channels(cfg["channels"])
    # Merle is on by default, but a generic ANTHROPIC_API_KEY of the environment may only spend money when the
    # file itself says so (assistant.api_key): the merge above would lose that difference
    cfg["assistant"] = {**(cfg["assistant"] or {}), "explicit": (given.get("assistant") or {}).get("enabled") is True}
    return cfg
