"""The site's data as short cards for the vector index: every repeater, observer and area, every finding, and the figures
of the views no other tool reads.

A vector ages, a figure must not: what is embedded says what a card is about (a name, a place, the words people ask with)
and changes seldom; ``data`` is read from the current report. Built from ``api.Snapshot`` like everything else here, so a
hidden node has no card. Phones (type "chat") get none: they are somebody's.
"""
from __future__ import annotations

from hashlib import sha256
from math import cos, radians

from ..belgium import REGIONS
from .tools import PLACES, clean

ALL = ("fr", "nl", "en")
TOWNS = [([n for n in names.split("|") if not n.isdigit()], *where) for names, where in PLACES.items()]


def _card(kind, title, about, href, data=None, pk=None):
    return {"source": "live", "kind": kind, "title": title, "text": about, "href": href, "langs": ALL, "data": data, "pk": pk,
            "hash": sha256(f"{title}\n{about}".encode()).hexdigest()}


def _names(area):
    known = REGIONS.get(area) or {}
    return " ".join(dict.fromkeys(known[lang] for lang in ALL if known.get(lang)))


def _town(lat, lon):
    """The names of the nearest municipality, within 12 km: none, one, or one per language."""
    if lat is None or lon is None:
        return []
    squeeze = cos(radians(50.6))
    names, far = min(((names, (lat - a) ** 2 + ((lon - b) * squeeze) ** 2) for names, a, b in TOWNS), key=lambda t: t[1])
    return list(dict.fromkeys(names)) if far < (12 / 111.2) ** 2 else []


def _r(value, digits=1):
    return round(value, digits) if isinstance(value, float) else value


def _some(section, *keys, digits=3):
    return {k: _r(section[k], digits) for k in keys if section.get(k) is not None}


def _pct(value):
    return None if value is None else round(100 * value, 1)


# (view, title, the words people ask with in three languages, what the current report says)
SECTIONS = (
    ("radio", "Radio model", "How far does a signal carry, path loss exponent, decode threshold, noise. Portée, affaiblissement, exposant de distance, seuil "
     "de décodage, bruit. Bereik, padverlies, decodeerdrempel, ruis.",
     lambda r: {**_some(r["radio"]["model"], "path_loss_exponent", "tau", "n_links", "n_samples", "r2"), "path_loss_exponent_range": r["radio"]["model"].get("exponent_ci"),
                "decode_threshold_db": r["radio"].get("decode_threshold"), "median_noise_dbm": r["radio"].get("noise_median_dbm")}),
    ("validation", "Is the coverage forecast right", "Validation of the model, reliability, error, Brier, AUC, log loss, trust. Fiabilité de la prévision de "
     "couverture, erreur du modèle, confiance. Betrouwbaarheid van de dekkingsvoorspelling, fout van het model.",
     lambda r: {**_some(r["validation"]["overall"], "n", "n_effective", "brier", "log_loss", "auc", "ece", "base_rate", "skill"), "window_days": r["validation"].get("window_days"),
                "note": "pings compared with maps published before them; skill below 0 = no better than always answering the base rate; AUC 0.5 = chance"}),
    ("wardrive", "Wardriving campaign", "How many pings, samples, volunteers, measured area, residents measured. Campagne de mesures, relevés, bénévoles, part "
     "des habitants mesurés. Meetcampagne, metingen, vrijwilligers, gemeten inwoners.",
     lambda r: {**_some(r["wardrive"], "days", "contributors"), "samples": r["wardrive"]["counts"].get("samples"), "pings": r["wardrive"]["tx"].get("n"),
                "pings_answered": r["wardrive"]["tx"].get("success"), "residents_where_measured_pct": _pct((r["wardrive"].get("survey") or {}).get("measured_share")),
                "corrections_applied_to_the_map": (r["wardrive"].get("calibration") or {}).get("applied")}),
    ("map", "Coverage of Belgium", "Share of the country and of the residents covered, km², street, window, roof. Part du pays et des habitants couverts, rue, "
     "fenêtre, toit. Aandeel van het land en de inwoners met dekking, straat, raam, dak.",
     lambda r: {"residents_with_an_even_chance_in_the_street_pct": _pct(r["coverage"]["inside"].get("people_50")), "residents_with_80_pct_chance_pct": _pct(r["coverage"]["inside"].get("people_80")),
                "area_with_an_even_chance_pct": _pct(r["coverage"]["inside"].get("share_50")), "residents": r["coverage"]["inside"].get("residents"),
                "area_km2": _r(r["coverage"]["inside"].get("area_km2"), 0)}),
    ("overview", "Availability of the week", "Mean availability, average time between failures, time to repair, outages in seven days. Disponibilité moyenne, durée des pannes, "
     "retour en service. Gemiddelde beschikbaarheid, duur van storingen, herstel.",
     lambda r: {"mean_availability_7d_pct": _pct(r["uptime"].get("mean_up7")), **_some(r["uptime"], "measured", "too_rare", "incidents_7d", "open", "mtbf_h", "mttr_median_h", digits=1),
                "note": "mttr_median_h: half of the outages are over within that time, those under way (open) counted; hours; absent when fewer than half are over"}),
    ("quality", "How sure are the routes", "Identification of the repeaters a packet went through, ambiguous hops, accuracy of the resolver. Identification des relais, "
     "sauts ambigus, exactitude. Herkenning van de repeaters, dubbelzinnige hops, nauwkeurigheid.",
     lambda r: {"hops_with_one_candidate_pct": _pct(r["quality"].get("share_single_candidate")), "hops_identified_with_confidence_pct": _pct(r["quality"].get("share_confident")),
                "accuracy_checked_pct": _pct((r["quality"].get("validation") or {}).get("accuracy_map")), "checked_on_hops": (r["quality"].get("validation") or {}).get("hops")}),
    ("quality", "Clocks of the nodes", "Wrong clock, time never set, drift, reboot. Horloge fausse, heure jamais réglée, dérive, redémarrage. Verkeerde klok, tijd nooit "
     "ingesteld, afwijking, herstart.",
     lambda r: {"nodes_by_state": r["clock"]["summary"], "note": "ok under 5 minutes; drift under an hour; wrong above; reset = lost the time; unset = never set"}),
    ("join", "Shared key prefixes", "Repeaters with the same path hash, collision, free prefix. Préfixe de clé partagé, collision, préfixe libre. Gedeeld sleutelprefix, "
     "botsing, vrij prefix.",
     lambda r: _some(r["collisions"], "region_relays", "region_relays_sharing_1byte", "region_relays_sharing_2byte")),
    ("packets", "Packets of the last 24 hours", "Number of packets, receptions, which types of message, routes. Nombre de paquets, réceptions, quels types de messages circulent. Aantal pakketten, "
     "ontvangsten, welke soorten berichten.",
     lambda r: {**_some(r["meta"]["counts"], "packets", "observations", "observers", "nodes_known"), "types": r["traffic"].get("type_mix"), "routes": r["traffic"].get("route_mix")}),
    ("traffic", "Airtime", "Who fills the channel, share of relays, adverts and messages in the transmitting time. Temps d’antenne, qui remplit le canal, part des relais, "
     "des annonces et des messages. Zendtijd, wie vult het kanaal, aandeel van doorgegeven berichten en aankondigingen.",
     lambda r: {"relays_share_pct": _pct(r["airtime_accounting"].get("relay_share")), "messages_share_pct": _pct(r["airtime_accounting"].get("application_share")),
                **_some(r["airtime_accounting"], "floods", "mean_flood_s", digits=1), "note": "lower bound: only what observers heard"}),
    ("quality", "Where the data comes from", "Sources, collection, last reception, decoding errors. Sources des données, collecte, dernière réception. Gegevensbronnen, "
     "verzameling, laatste ontvangst.",
     lambda r: {"sources": [_some(s, "source", "packets", "observations", "observers", "hash_mismatch") for s in r["meta"]["sources"][:6]], "report_version": r["meta"].get("version")}),
)


def cards(report):
    """Every card of the current report. A section an older report lacks has none."""
    out, noise = [], {x["id"]: x for x in (report.get("radio") or {}).get("receivers") or ()}
    for n in report.get("nodes") or ():
        if n.get("region") and n.get("type") in ("repeater", "room") and (name := clean(n.get("name"))):
            what = "répéteur repeater" if n["type"] == "repeater" else "room salon"
            out.append(_card("repeater", name, f"{what}. {_names(n.get('area'))}. {' '.join(_town(n.get('lat'), n.get('lon')))}", "#node=" + n["pk"], pk=n["pk"]))
    phones = {n["pk"] for n in report.get("nodes") or () if n.get("type") == "chat"}
    for o in report.get("observers") or ():
        if o.get("region") and str(o["id"]).lower() not in phones and (name := clean(o.get("name"))):
            heard, town = noise.get(o["id"]) or {}, _town(o.get("lat"), o.get("lon"))
            out.append(_card("observer", name, f"observateur observer waarnemer, récepteur receiver ontvanger. {' '.join(town)}", "#observers", {
                **_some(o, "packets", "unique_packets", "observations", "median_snr", "last_seen_h", digits=1), **({"silent": True} if o.get("silent") else {}),
                "near": town[0] if town else None,
                **{k: clean(o[k]) for k in ("firmware", "model") if o.get(k)},
                **({"noise_floor_dbm": _r(heard["noise_dbm"])} if heard.get("noise_dbm") is not None else {}),
                **({"local_noise_above_thermal_db": _r(heard["desense_db"])} if heard.get("desense_db") is not None else {})}, o["id"]))
    for i in report.get("insights") or ():
        title = clean(i.get("title"), 160)
        about = " ".join(clean(i[k], 160) for k in ("simple_title", "title_fr", "title_nl") if i.get(k))
        out.append(_card("finding", title, about, "#overview", {"severity": i.get("severity"), "detail": clean(i.get("detail"), 400), **({"what_to_do": clean(i["action"], 300)} if i.get("action") else {})}))
    for code, a in (report.get("areas") or {}).items():
        out.append(_card("area", a["name"], f"{_names(code)}. province région provincie gewest region", f"#regions?area={code}", {"area": code, "score": a.get("value"), "in_service": a.get("in_service"), "up": a.get("up")}))
    for s in (report.get("planner") or {}).get("provinces") or ():
        out.append(_card("site", f"Best new site: {REGIONS[s['area']]['en']}", f"Où installer un répéteur, meilleur emplacement. Beste plaats voor een nieuwe repeater. {_names(s['area'])}. {' '.join(_town(s['lat'], s['lon']))}",
                         "#planner", {"area": s["area"], **_some(s, "lat", "lon", digits=4), "residents_gained": s.get("coverage_people"), "links": s.get("n_links")}))
    for view, title, about, read in SECTIONS:
        try:
            data = read(report)
        except (AttributeError, KeyError, TypeError):
            continue
        out.append(_card("figures", title, about, "#" + view, {k: v for k, v in data.items() if v is not None}))
    return out
