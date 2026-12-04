"""Configuration (defaults target the Brussels mesh; override with a JSON file)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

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
    "radio": {"sf": 8, "bw_khz": 62.5, "cr": 8},
    "duty_cycle_limit": 0.10,
    "liveness": {"failures_per_day": 1 / 30},   # prior outage rate per repeater (see analysis.liveness)
    "sources": [
        {"type": "corescope", "url": "https://analyzer.on8ar.eu", "seed_nodes": True},
    ],
    "node_link_template": "https://analyzer.on8ar.eu/#/nodes/{pubkey}",
    "weights": {"liveness": 30, "resilience": 20, "rf": 20, "flow": 15, "congestion": 15},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | Path | None) -> dict:
    if path and Path(path).exists():
        return _merge(DEFAULT_CONFIG, json.loads(Path(path).read_text(encoding="utf-8")))
    return copy.deepcopy(DEFAULT_CONFIG)
