"""Names shared by the modules of the BeMeshLink integration."""
from __future__ import annotations

from datetime import timedelta

DOMAIN = "bemeshlink"
DEFAULT_URL = "https://bemeshlink.app"
ATTRIBUTION = "Data provided by BeMeshLink"
ATTRIBUTION_TROPO = "Data provided by BeMeshLink and Open-Meteo.com (CC BY 4.0)"

# One conditional request, answered 304 without a body until the server publishes a new analysis
SCAN_INTERVAL = timedelta(minutes=2)
# The site answers 502 for about a minute at each deployment: figures that are half an hour old by
# nature stay shown that long rather than turn every entity unavailable
GRACE = timedelta(minutes=15)
# The server calls its own analysis stale after an hour (/healthz)
STALE_AFTER = timedelta(hours=1)

CONF_AREAS = "areas"
CONF_LIVE = "live"
CONF_OUTAGE_MAP = "outage_map"

SUBENTRY_REPEATER = "repeater"
SUBENTRY_PLACE = "place"
CONF_PUBLIC_KEY = "public_key"

STATUSES = ["up", "uncertain", "silent", "likely_down", "down", "idle", "retired"]
FAILING = ("likely-down", "down")
DOUBTFUL = ("uncertain", *FAILING)       # an outage stays declared while its repeater climbs back to "uncertain" unheard
DEVICES = ("street", "window", "roof")


def signal_advert(entry_id: str, public_key: str) -> str:
    """Dispatcher signal of an advert of one repeater, heard live."""
    return f"{DOMAIN}_{entry_id}_advert_{public_key}"


def signal_live(entry_id: str) -> str:
    """Dispatcher signal of the live feed connecting or dropping."""
    return f"{DOMAIN}_{entry_id}_live"
