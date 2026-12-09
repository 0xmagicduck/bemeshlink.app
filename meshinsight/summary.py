"""Plain-language layer of the report, for readers new to the mesh.

``build`` gives one status (ok, warn or bad) with the reasons behind it, a sentence in English and
French, the few numbers the Simple mode shows and up to three problems with what to do about them.
``annotate`` tells, for every finding, whether it matters to everyone (``simple``) or only to people
who tune the network (``expert``), with a short title and a suggested action.

Status rules (the first that matches wins; documented in the method):

* bad:  no regional repeater in service, fewer than 60 % of them up, regional relaying under 30 % of
  its usual level, a health score under 35, or no packet for more than 6 h;
* warn: fewer than 85 % up, an important repeater probably down, relaying under 60 % of its usual
  level, a score under 55, or no packet for more than 2 h;
* ok otherwise.
"""
from __future__ import annotations

LEVELS = ("ok", "warn", "bad")
MAX_PROBLEMS = 3


def _plural(n, one, many):
    return (one if n == 1 else many).format(n=n)


# kind -> audience, title (one, many), French title (one, many), action, French action
GUIDE = {
    "repeaters_down": ("simple",
        ("{n} important repeater seems to be down", "{n} important repeaters seem to be down"),
        ("{n} répéteur important semble en panne", "{n} répéteurs importants semblent en panne"),
        "If one is yours, check its power and antenna, then restart it. Messages take other routes where the mesh allows it.",
        "Si l’un d’eux est à vous, vérifiez l’alimentation et l’antenne, puis redémarrez-le. Les messages passent par d’autres répéteurs quand le réseau le permet."),
    "repeaters_quiet": ("simple",
        ("{n} important repeater is quieter than usual", "{n} important repeaters are quieter than usual"),
        ("{n} répéteur important est plus calme que d’habitude", "{n} répéteurs importants sont plus calmes que d’habitude"),
        "Often temporary: check again in an hour. If one is yours, make sure it still has power.",
        "C’est souvent passager : revenez dans une heure. Si l’un d’eux est à vous, vérifiez qu’il est toujours alimenté."),
    "single_points": ("simple",
        ("{n} repeater alone links part of the mesh", "{n} repeaters alone link parts of the mesh"),
        ("{n} répéteur relie seul une partie du réseau", "{n} répéteurs relient seuls des parties du réseau"),
        "If one of them stops, the nodes behind it are cut off. A repeater nearby, or a better antenna on a neighbour, adds a second path: the Planner shows where.",
        "Si l’un d’eux s’arrête, les nœuds qui en dépendent sont coupés du reste. Un répéteur à proximité, ou une meilleure antenne chez un voisin, ajoute un second chemin : la planification indique où."),
    "one_byte_hashes": ("simple",
        ("{n}% of messages still use 1-byte repeater addresses", "{n}% of messages still use 1-byte repeater addresses"),
        ("{n} % des messages utilisent encore des adresses de répéteurs d’un octet", "{n} % des messages utilisent encore des adresses de répéteurs d’un octet"),
        "Repeater owners: update to MeshCore 1.14 or later, which relays 2-byte path hashes (older repeaters drop them). Once most repeaters have, companions can pick 2-byte hashes in the app’s experimental settings. New repeaters: pick a free prefix in Join.",
        "Propriétaires de répéteurs : passez à MeshCore 1.14 ou plus récent, qui relaie les hash de chemin sur 2 octets (les répéteurs plus anciens les ignorent). Quand la plupart des répéteurs seront à jour, les compagnons pourront choisir 2 octets dans les réglages expérimentaux de l’application. Nouveaux répéteurs : choisissez un préfixe libre dans Rejoindre."),
    "two_byte_collisions": ("expert",
        ("{n} pair shares a 2-byte prefix", "{n} pairs share a 2-byte prefix"),
        ("{n} paire partage un préfixe de 2 octets", "{n} paires partagent un préfixe de 2 octets"),
        "Only 3-byte path hashes tell them apart; a new key for one of them also works (Join suggests free prefixes).",
        "Seuls des hash de chemin sur 3 octets les distinguent ; une nouvelle clé pour l’un d’eux règle aussi le problème (Rejoindre propose des préfixes libres)."),
    "clock_unset": ("expert",
        ("{n} repeater has a clock that was never set", "{n} repeaters have a clock that was never set"),
        ("{n} répéteur a une horloge jamais réglée", "{n} répéteurs ont une horloge jamais réglée"),
        "Set the clock from the companion app after each reboot, or fit a real-time clock or GPS.",
        "Réglez l’horloge depuis l’application compagnon après chaque redémarrage, ou ajoutez une horloge temps réel ou un GPS."),
    "clock_wrong": ("expert",
        ("{n} repeater has a clock off by more than an hour", "{n} repeaters have a clock off by more than an hour"),
        ("{n} répéteur a plus d’une heure d’écart d’horloge", "{n} répéteurs ont plus d’une heure d’écart d’horloge"),
        "Set the clock from the companion app.",
        "Réglez l’horloge depuis l’application compagnon."),
    "clock_reset": ("expert",
        ("{n} repeater lost the time when it restarted", "{n} repeaters lost the time when they restarted"),
        ("{n} répéteur a perdu l’heure en redémarrant", "{n} répéteurs ont perdu l’heure en redémarrant"),
        "Usually fixed at the next sync; set the clock from the companion app if it stays wrong.",
        "En général corrigé à la prochaine synchronisation ; réglez l’horloge depuis l’application compagnon si l’écart persiste."),
    "reboots": ("simple",
        ("{n} repeater restarted several times this week", "{n} repeaters restarted several times this week"),
        ("{n} répéteur a redémarré plusieurs fois cette semaine", "{n} répéteurs ont redémarré plusieurs fois cette semaine"),
        "If one is yours, check its power supply (solar panel, battery) and update its firmware.",
        "Si l’un d’eux est à vous, vérifiez l’alimentation (panneau solaire, batterie) et mettez le micrologiciel à jour."),
    "weak_transmitters": ("expert",
        ("{n} repeater is heard weaker than expected", "{n} repeaters are heard weaker than expected"),
        ("{n} répéteur est reçu plus faiblement que prévu", "{n} répéteurs sont reçus plus faiblement que prévu"),
        "Check the antenna, cable and connectors, the mounting height and the transmit power.",
        "Vérifiez l’antenne, le câble et les connecteurs, la hauteur d’installation et la puissance d’émission."),
    "strong_transmitters": ("expert",
        ("{n} repeater is heard better than average", "{n} repeaters are heard better than average"),
        ("{n} répéteur est mieux reçu que la moyenne", "{n} répéteurs sont mieux reçus que la moyenne"),
        "Nothing to do: their installations are good references.",
        "Rien à faire : leurs installations sont de bons exemples."),
    "busy_airtime": ("expert",
        ("{n} repeater transmits more than 5% of the time", "{n} repeaters transmit more than 5% of the time"),
        ("{n} répéteur émet plus de 5 % du temps", "{n} répéteurs émettent plus de 5 % du temps"),
        "Look for a busy neighbour or a flood loop; the legal limit on this band is 10% of the time.",
        "Cherchez un voisin très bavard ou une boucle de diffusion ; la limite légale sur cette bande est de 10 % du temps."),
    "observer_sensitivity": ("expert",
        ("Some measurements depend on a single observer", "Some measurements depend on a single observer"),
        ("Certaines mesures dépendent d’un seul observateur", "Certaines mesures dépendent d’un seul observateur"),
        "More observers in different places make the measurements steadier.",
        "Davantage d’observateurs, à des endroits différents, stabilisent les mesures."),
    "observer_dependency": ("expert",
        ("{n} repeater’s status relies on one observer", "{n} repeaters’ status relies on one observer"),
        ("L’état de {n} répéteur repose sur un seul observateur", "L’état de {n} répéteurs repose sur un seul observateur"),
        "A second observer near those repeaters would remove this blind spot.",
        "Un second observateur près de ces répéteurs supprimerait cet angle mort."),
    "traffic_low": ("simple",
        ("Traffic is at {n}% of its usual level", "Traffic is at {n}% of its usual level"),
        ("Le trafic est à {n} % de son niveau habituel", "Le trafic est à {n} % de son niveau habituel"),
        "Often a busy repeater or an observer has stopped: look at the repeaters list.",
        "Souvent, un répéteur très utilisé ou un observateur s’est arrêté : consultez la liste des répéteurs."),
    "radio_exponent": ("expert",
        ("How fast signals fade with distance", "How fast signals fade with distance"),
        ("Vitesse d’affaiblissement des signaux avec la distance", "Vitesse d’affaiblissement des signaux avec la distance"),
        "Nothing to do: the radio model uses it for every prediction.",
        "Rien à faire : le modèle radio s’en sert pour toutes ses prévisions."),
    "noisy_observers": ("expert",
        ("{n} observer listens through local noise", "{n} observers listen through local noise"),
        ("{n} observateur écoute à travers du bruit local", "{n} observateurs écoutent à travers du bruit local"),
        "Move the antenna away from computers and power supplies, or add a filter or a choke on the cable.",
        "Éloignez l’antenne des ordinateurs et des alimentations, ou ajoutez un filtre ou une ferrite sur le câble."),
    "off_band": ("expert",
        ("{n} observer is on another radio profile", "{n} observers are on another radio profile"),
        ("{n} observateur utilise un autre profil radio", "{n} observateurs utilisent un autre profil radio"),
        "Nothing to do here: their receptions are kept out of the radio model.",
        "Rien à faire : leurs réceptions sont exclues du modèle radio."),
    "best_site": ("simple",
        None, None,
        "Thinking of installing a repeater? The Planner ranks sites and shows the links one would make.",
        "Vous pensez installer un répéteur ? La planification classe les emplacements et montre les liaisons qu’il établirait."),
    "best_upgrade": ("expert",
        None, None,
        "A better antenna, cable or mounting height there would help most.",
        "Une meilleure antenne, un meilleur câble ou une installation plus haute y seraient les plus utiles."),
}


def annotate(insights):
    """Add audience, simple_title(_fr) and action(_fr) to every finding (in place)."""
    for i in insights:
        audience, en, fr, action, action_fr = GUIDE[i["kind"]]
        n = i.get("n")
        i["audience"] = audience
        i["simple_title"] = _plural(n, *en) if en else i["title"]
        i["simple_title_fr"] = _plural(n, *fr) if fr else i.get("title_fr", i["title"])
        i["action"], i["action_fr"] = action, action_fr
    return insights


def level(share_up, in_service, flow_ratio, score, stale_h, important_down):
    """(level, reasons) from the rules in the module docstring."""
    bad, warn = [], []
    if not in_service:
        bad.append("no_repeaters")
    elif share_up < 0.6:
        bad.append("few_up")
    elif share_up < 0.85:
        warn.append("some_down")
    if important_down:
        warn.append("important_down")
    if flow_ratio is not None:
        if flow_ratio < 0.3:
            bad.append("traffic_low")
        elif flow_ratio < 0.6:
            warn.append("traffic_low")
    if score is not None:
        if score < 35:
            bad.append("low_score")
        elif score < 55:
            warn.append("low_score")
    if stale_h is not None:
        if stale_h > 6:
            bad.append("stale")
        elif stale_h > 2:
            warn.append("stale")
    if bad:
        return "bad", bad + warn
    return ("warn", warn) if warn else ("ok", [])


_FR_DU = ("Brabant", "Hainaut", "Limbourg", "Luxembourg")   # masculine names take "du"


def _of_fr(name: str) -> str:
    """French "of" before a place name: du Brabant flamand, d’Anvers, de Belgique."""
    if name.startswith(_FR_DU):
        return f"du {name}"
    return f"d’{name}" if name[:1].upper() in "AEIOUÉÈ" else f"de {name}"


def _sentences(region, region_fr, lvl, up, total, down, flow_ratio, stale_h):
    lead = {"ok": f"The {region} mesh is working well", "warn": f"The {region} mesh is working, with some problems",
            "bad": f"The {region} mesh is badly disrupted"}[lvl]
    of = _of_fr(region_fr)
    lead_fr = {"ok": f"Le réseau {of} fonctionne bien", "warn": f"Le réseau {of} fonctionne, avec quelques problèmes",
               "bad": f"Le réseau {of} est fortement perturbé"}[lvl]
    if not total:
        en, fr = f"{lead}: no repeater in the region is in service.", f"{lead_fr} : aucun répéteur de la région n’est en service."
    else:
        en = f"{lead}: {up} of {total} repeaters are up" + (
            f", {down} seem{'s' if down == 1 else ''} to be down." if down else ".")
        fr = f"{lead_fr} : {up} répéteur{'s' if up > 1 else ''} sur {total} {'sont' if up > 1 else 'est'} en service" + (
            f", {down} semble{'nt' if down > 1 else ''} en panne." if down else ".")
    if flow_ratio is not None and flow_ratio < 0.6:
        en += f" Relayed traffic is at {flow_ratio * 100:.0f}% of its usual level."
        fr += f" Le trafic relayé est à {flow_ratio * 100:.0f} % de son niveau habituel."
    if stale_h is not None and stale_h > 2:
        en += f" These figures are {stale_h:.0f} h old: no new packet has arrived since."
        fr += f" Ces chiffres datent de {stale_h:.0f} h : aucun nouveau paquet n’est arrivé depuis."
    return en, fr


def _areas(code, in_service):
    """Repeaters up / in service in each area one level below a Belgian ``code`` (Brussels,
    Flanders and Wallonia for the country), counted on their located position; [] elsewhere."""
    if not code:
        return []
    from .belgium import REGIONS, leaves, province, subareas
    try:
        subs = subareas(code)
    except KeyError:
        return []
    where = {}
    for n in in_service:
        lat, lon = n.get("lat"), n.get("lon")
        if lat is None or lon is None or (abs(lat) < 0.01 and abs(lon) < 0.01):
            continue
        where.setdefault(province(lat, lon), []).append(n)
    out = []
    for area in subs:
        members = [n for leaf in leaves(area) for n in where.get(leaf, [])]
        if members:
            out.append({"code": area, "name": REGIONS[area]["en"], "name_fr": REGIONS[area]["fr"],
                        "up": sum(n["status"] == "up" for n in members), "in_service": len(members),
                        "down": sum(n["status"] in ("down", "likely-down") for n in members)})
    return out


def build(report):
    """The report's summary section (needs nodes, insights, traffic, planner and score)."""
    meta = report["meta"]
    region = meta["region"]["name"]
    region_fr = meta["region"].get("name_fr") or ("Bruxelles" if region == "Brussels" else region)
    reg = [n for n in report["nodes"] if n["region"]]
    in_service = [n for n in reg if n["status"] != "retired"]
    up = sum(n["status"] == "up" for n in in_service)
    down = sum(n["status"] in ("down", "likely-down") for n in in_service)
    uncertain = sum(n["status"] == "uncertain" for n in in_service)
    share = up / len(in_service) if in_service else 0.0
    flow = report.get("traffic", {}).get("flow_ratio")
    score = report.get("score", {}).get("value")
    last = meta.get("last_reception")
    stale_h = round(max(0.0, (meta["computed_at"] - last) / 3600), 1) if last else None
    insights = report.get("insights", [])
    important_down = any(i["kind"] == "repeaters_down" for i in insights)
    lvl, reasons = level(share, len(in_service), flow, score, stale_h, important_down)
    sentence, sentence_fr = _sentences(region, region_fr, lvl, up, len(in_service), down, flow, stale_h)
    # reaching the main mesh (coverage.py); the planner's best single link if that is missing
    cov = report.get("coverage") if (report.get("coverage") or {}).get("ok") else (report.get("planner") or {}).get("coverage") or {}
    area = cov.get("inside") or cov
    problems = [{k: i.get(k) for k in ("kind", "severity", "simple_title", "simple_title_fr", "action", "action_fr")}
                | {"nodes": i.get("nodes", [])[:8]}
                for i in insights if i.get("audience") == "simple" and i["severity"] in ("critical", "warning")][:MAX_PROBLEMS]
    return {
        "level": lvl, "reasons": reasons, "sentence": sentence, "sentence_fr": sentence_fr,
        "repeaters_up": up, "repeaters_in_service": len(in_service), "repeaters_down": down,
        "repeaters_uncertain": uncertain, "share_up": round(share, 3),
        "coverage_share": None if area.get("share_50") is None else round(area["share_50"], 3), "coverage_km2": area.get("expected_km2"),
        "coverage_scope": "inside" if cov.get("inside") else "disc",
        "coverage_people": area.get("people_50"), "residents": area.get("residents"), "areas": _areas(meta["region"].get("code"), in_service),
        "relays_1h": round(sum(n.get("relays_1h") or 0 for n in reg)),
        "flow_ratio": flow, "stale_h": stale_h, "problems": problems,
    }
