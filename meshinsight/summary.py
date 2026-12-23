"""Plain-language layer of the report, for readers new to the mesh.

``build`` gives one status (ok, warn or bad) with the reasons behind it, a sentence in English and
French, the few numbers the Simple mode shows and up to three problems with what to do about them.
``annotate`` tells, for every finding, whether it matters to everyone (``simple``) or only to people
who tune the network (``expert``), with a short title and a suggested action.

Status rules (the first that matches wins; documented in the method):

* bad:  no regional repeater in service, fewer than 60 % of the followed ones up, regional relaying
  under 30 % of its usual level, a score of the present state (score.now) under 35, or no packet for
  more than 6 h;
* warn: fewer than 85 % of the followed ones up, more than 5 % of the key ones (top quarter by
  importance) down, relaying under 60 % of its usual level, a score of the present state below its
  usual level (score.alert), or no packet for more than 2 h;
* ok otherwise.

"Followed" repeaters are those heard often enough for an outage to show within a day (the node's
``measurable``). One key repeater or another is down on most days of a mesh of 600: each is told by
its finding and its alert, the level waits for more than the usual.
"""
from __future__ import annotations

LEVELS = ("ok", "warn", "bad")
MAX_PROBLEMS = 3
MAX_OUTAGES = 5
OUTAGE_NEW_H = 24.0
FAILING = ("down", "likely-down")
KEY_DOWN = 0.05         # share of the key repeaters down from which the level says so


def _plural(n, one, many):
    return (one if n == 1 else many).format(n=n)


# kind -> audience, title (one, many), French title, Dutch title, action, French action, Dutch action
GUIDE = {
    "repeaters_down": ("simple",
        ("{n} important repeater seems to be down", "{n} important repeaters seem to be down"),
        ("{n} répéteur important semble en panne", "{n} répéteurs importants semblent en panne"),
        ("{n} belangrijke repeater lijkt uitgevallen", "{n} belangrijke repeaters lijken uitgevallen"),
        "If one is yours, check its power and antenna, then restart it. Messages take other routes where the mesh allows it.",
        "Si l’un d’eux est à vous, vérifiez l’alimentation et l’antenne, puis redémarrez-le. Les messages passent par d’autres répéteurs quand le réseau le permet.",
        "Is er één van jou, controleer dan de voeding en de antenne en herstart hem. Berichten nemen andere routes waar de mesh dat toelaat."),
    "repeaters_quiet": ("simple",
        ("{n} important repeater is quieter than usual", "{n} important repeaters are quieter than usual"),
        ("{n} répéteur important est plus calme que d’habitude", "{n} répéteurs importants sont plus calmes que d’habitude"),
        ("{n} belangrijke repeater is stiller dan gewoonlijk", "{n} belangrijke repeaters zijn stiller dan gewoonlijk"),
        "Often temporary: check again in an hour. If one is yours, make sure it still has power.",
        "C’est souvent passager : revenez dans une heure. Si l’un d’eux est à vous, vérifiez qu’il est toujours alimenté.",
        "Vaak tijdelijk: kijk over een uur opnieuw. Is er één van jou, controleer dan of hij nog stroom heeft."),
    "single_points": ("simple",
        ("{n} repeater alone links part of the mesh", "{n} repeaters alone link parts of the mesh"),
        ("{n} répéteur relie seul une partie du réseau", "{n} répéteurs relient seuls des parties du réseau"),
        ("{n} repeater verbindt als enige een deel van de mesh", "{n} repeaters verbinden als enige delen van de mesh"),
        "If one of them stops, the nodes behind it lose the only path seen in the past 7 days. A repeater nearby, or a better antenna on a neighbour, would add a second one.",
        "Si l’un d’eux s’arrête, les nœuds qui en dépendent perdent le seul chemin vu en 7 jours. Un répéteur à proximité, ou une meilleure antenne chez un voisin, en ajouterait un second.",
        "Valt er één uit, dan verliezen de knooppunten erachter het enige pad dat in 7 dagen is gezien. Een repeater in de buurt, of een betere antenne bij een buur, zou een tweede toevoegen."),
    "one_byte_hashes": ("simple",
        ("{n}% of messages still use 1-byte repeater addresses", "{n}% of messages still use 1-byte repeater addresses"),
        ("{n} % des messages utilisent encore des adresses de répéteurs d’un octet", "{n} % des messages utilisent encore des adresses de répéteurs d’un octet"),
        ("{n}% van de berichten gebruikt nog repeateradressen van 1 byte", "{n}% van de berichten gebruikt nog repeateradressen van 1 byte"),
        "Repeater owners: update to MeshCore 1.14 or later, which relays 2-byte path hashes (older repeaters drop them). Once most repeaters have, companions can pick 2-byte hashes in the app’s experimental settings. New repeaters: pick a free prefix in Join.",
        "Propriétaires de répéteurs : passez à MeshCore 1.14 ou plus récent, qui relaie les hash de chemin sur 2 octets (les répéteurs plus anciens les ignorent). Quand la plupart des répéteurs seront à jour, les compagnons pourront choisir 2 octets dans les réglages expérimentaux de l’application. Nouveaux répéteurs : choisissez un préfixe libre dans Rejoindre.",
        "Eigenaars van repeaters: update naar MeshCore 1.14 of nieuwer, dat padhashes van 2 bytes doorstuurt (oudere repeaters laten ze vallen). Zodra de meeste repeaters bijgewerkt zijn, kunnen companions 2 bytes kiezen in de experimentele instellingen van de app. Nieuwe repeaters: kies een vrij prefix in Meedoen."),
    "two_byte_collisions": ("expert",
        ("{n} pair shares a 2-byte prefix", "{n} pairs share a 2-byte prefix"),
        ("{n} paire partage un préfixe de 2 octets", "{n} paires partagent un préfixe de 2 octets"),
        ("{n} paar deelt een prefix van 2 bytes", "{n} paren delen een prefix van 2 bytes"),
        "Only 3-byte path hashes tell them apart; a new key for one of them also works (Join suggests free prefixes).",
        "Seuls des hash de chemin sur 3 octets les distinguent ; une nouvelle clé pour l’un d’eux règle aussi le problème (Rejoindre propose des préfixes libres).",
        "Alleen padhashes van 3 bytes onderscheiden ze; een nieuwe sleutel voor een van beide werkt ook (Meedoen stelt vrije prefixen voor)."),
    "clock_unset": ("expert",
        ("{n} repeater has a clock that was never set", "{n} repeaters have a clock that was never set"),
        ("{n} répéteur a une horloge jamais réglée", "{n} répéteurs ont une horloge jamais réglée"),
        ("{n} repeater heeft een klok die nooit is ingesteld", "{n} repeaters hebben een klok die nooit is ingesteld"),
        "Set the clock from the companion app after each reboot, or fit a real-time clock or GPS.",
        "Réglez l’horloge depuis l’application compagnon après chaque redémarrage, ou ajoutez une horloge temps réel ou un GPS.",
        "Stel de klok in vanuit de companion-app na elke herstart, of voeg een echte-tijdklok of gps toe."),
    "clock_wrong": ("expert",
        ("{n} repeater has a clock off by more than an hour", "{n} repeaters have a clock off by more than an hour"),
        ("{n} répéteur a plus d’une heure d’écart d’horloge", "{n} répéteurs ont plus d’une heure d’écart d’horloge"),
        ("{n} repeater heeft een klok die meer dan een uur afwijkt", "{n} repeaters hebben een klok die meer dan een uur afwijkt"),
        "Set the clock from the companion app.",
        "Réglez l’horloge depuis l’application compagnon.",
        "Stel de klok in vanuit de companion-app."),
    "clock_reset": ("expert",
        ("{n} repeater lost the time when it restarted", "{n} repeaters lost the time when they restarted"),
        ("{n} répéteur a perdu l’heure en redémarrant", "{n} répéteurs ont perdu l’heure en redémarrant"),
        ("{n} repeater verloor de tijd bij het herstarten", "{n} repeaters verloren de tijd bij het herstarten"),
        "Usually fixed at the next sync; set the clock from the companion app if it stays wrong.",
        "En général corrigé à la prochaine synchronisation ; réglez l’horloge depuis l’application compagnon si l’écart persiste.",
        "Meestal hersteld bij de volgende synchronisatie; stel de klok in vanuit de companion-app als ze fout blijft."),
    "reboots": ("simple",
        ("{n} repeater restarted several times this week", "{n} repeaters restarted several times this week"),
        ("{n} répéteur a redémarré plusieurs fois cette semaine", "{n} répéteurs ont redémarré plusieurs fois cette semaine"),
        ("{n} repeater herstartte deze week meerdere keren", "{n} repeaters herstartten deze week meerdere keren"),
        "If one is yours, check its power supply (solar panel, battery) and update its firmware.",
        "Si l’un d’eux est à vous, vérifiez l’alimentation (panneau solaire, batterie) et mettez le micrologiciel à jour.",
        "Is er één van jou, controleer dan de voeding (zonnepaneel, batterij) en werk de firmware bij."),
    "weak_transmitters": ("expert",
        ("{n} repeater is heard weaker than expected", "{n} repeaters are heard weaker than expected"),
        ("{n} répéteur est reçu plus faiblement que prévu", "{n} répéteurs sont reçus plus faiblement que prévu"),
        ("{n} repeater wordt zwakker ontvangen dan verwacht", "{n} repeaters worden zwakker ontvangen dan verwacht"),
        "Check the antenna, cable and connectors, the mounting height and the transmit power.",
        "Vérifiez l’antenne, le câble et les connecteurs, la hauteur d’installation et la puissance d’émission.",
        "Controleer de antenne, de kabel en de connectoren, de montagehoogte en het zendvermogen."),
    "strong_transmitters": ("expert",
        ("{n} repeater is heard better than average", "{n} repeaters are heard better than average"),
        ("{n} répéteur est mieux reçu que la moyenne", "{n} répéteurs sont mieux reçus que la moyenne"),
        ("{n} repeater wordt beter ontvangen dan gemiddeld", "{n} repeaters worden beter ontvangen dan gemiddeld"),
        "Nothing to do: their installations are good references.",
        "Rien à faire : leurs installations sont de bons exemples.",
        "Niets te doen: hun installaties zijn goede voorbeelden."),
    "busy_airtime": ("expert",
        ("{n} repeater transmits more than 5% of the time", "{n} repeaters transmit more than 5% of the time"),
        ("{n} répéteur émet plus de 5 % du temps", "{n} répéteurs émettent plus de 5 % du temps"),
        ("{n} repeater zendt meer dan 5% van de tijd", "{n} repeaters zenden meer dan 5% van de tijd"),
        "Look for a busy neighbour or a flood loop; the legal limit on this band is 10% of the time.",
        "Cherchez un voisin très bavard ou une boucle de diffusion ; la limite légale sur cette bande est de 10 % du temps.",
        "Zoek een drukke buur of een floodlus; de wettelijke limiet op deze band is 10% van de tijd."),
    "observer_sensitivity": ("expert",
        ("Some measurements depend on a single observer", "Some measurements depend on a single observer"),
        ("Certaines mesures dépendent d’un seul observateur", "Certaines mesures dépendent d’un seul observateur"),
        ("Sommige metingen hangen af van één observer", "Sommige metingen hangen af van één observer"),
        "More observers in different places make the measurements steadier.",
        "Davantage d’observateurs, à des endroits différents, stabilisent les mesures.",
        "Meer observers op verschillende plaatsen maken de metingen stabieler."),
    "observer_dependency": ("expert",
        ("{n} repeater’s status relies on one observer", "{n} repeaters’ status relies on one observer"),
        ("L’état de {n} répéteur repose sur un seul observateur", "L’état de {n} répéteurs repose sur un seul observateur"),
        ("De status van {n} repeater steunt op één observer", "De status van {n} repeaters steunt op één observer"),
        "A second observer near those repeaters would remove this blind spot.",
        "Un second observateur près de ces répéteurs supprimerait cet angle mort.",
        "Een tweede observer bij die repeaters zou deze blinde vlek wegnemen."),
    "traffic_low": ("simple",
        ("Traffic is at {n}% of its usual level", "Traffic is at {n}% of its usual level"),
        ("Le trafic est à {n} % de son niveau habituel", "Le trafic est à {n} % de son niveau habituel"),
        ("Het verkeer staat op {n}% van het gewone niveau", "Het verkeer staat op {n}% van het gewone niveau"),
        "Often a busy repeater or an observer has stopped: look at the repeaters list.",
        "Souvent, un répéteur très utilisé ou un observateur s’est arrêté : consultez la liste des répéteurs.",
        "Vaak is een drukke repeater of een observer gestopt: bekijk de lijst van repeaters."),
    "area_traffic_low": ("simple",
        None, None, None,
        "Look for a busy repeater that stopped in that province. Its observers are still receiving, so this is not a gap in the measurements.",
        "Cherchez un répéteur très utilisé qui s’est arrêté dans cette province. Ses observateurs reçoivent toujours : ce n’est pas un trou dans les mesures.",
        "Zoek een drukke repeater die in die provincie is gestopt. De observers daar ontvangen nog steeds: dit is geen gat in de metingen."),
    "observers_silent": ("expert",
        ("{n} observer stopped sending packets", "{n} observers stopped sending packets"),
        ("{n} observateur n’envoie plus de paquets", "{n} observateurs n’envoient plus de paquets"),
        ("{n} observer stuurt geen pakketten meer", "{n} observers sturen geen pakketten meer"),
        "If one is yours, check its power, its internet connection and its MQTT settings.",
        "Si l’un d’eux est à vous, vérifiez son alimentation, sa connexion internet et ses réglages MQTT.",
        "Is er één van jou, controleer dan de voeding, de internetverbinding en de MQTT-instellingen."),
    "radio_exponent": ("expert",
        ("How fast signals fade with distance", "How fast signals fade with distance"),
        ("Vitesse d’affaiblissement des signaux avec la distance", "Vitesse d’affaiblissement des signaux avec la distance"),
        ("Hoe snel signalen verzwakken met de afstand", "Hoe snel signalen verzwakken met de afstand"),
        "Nothing to do: the radio model uses it for every prediction.",
        "Rien à faire : le modèle radio s’en sert pour toutes ses prévisions.",
        "Niets te doen: het radiomodel gebruikt dit voor elke voorspelling."),
    "noisy_observers": ("expert",
        ("{n} observer listens through local noise", "{n} observers listen through local noise"),
        ("{n} observateur écoute à travers du bruit local", "{n} observateurs écoutent à travers du bruit local"),
        ("{n} observer luistert door lokale ruis heen", "{n} observers luisteren door lokale ruis heen"),
        "Move the antenna away from computers and power supplies, or add a filter or a choke on the cable.",
        "Éloignez l’antenne des ordinateurs et des alimentations, ou ajoutez un filtre ou une ferrite sur le câble.",
        "Zet de antenne verder van computers en voedingen, of voeg een filter of een ferriet op de kabel toe."),
    "off_band": ("expert",
        ("{n} observer is on another radio profile", "{n} observers are on another radio profile"),
        ("{n} observateur utilise un autre profil radio", "{n} observateurs utilisent un autre profil radio"),
        ("{n} observer gebruikt een ander radioprofiel", "{n} observers gebruiken een ander radioprofiel"),
        "Nothing to do here: their receptions are kept out of the radio model.",
        "Rien à faire : leurs réceptions sont exclues du modèle radio.",
        "Hier niets te doen: hun ontvangsten blijven buiten het radiomodel."),
    "best_site": ("simple",
        None, None, None,
        "Thinking of installing a repeater? The Planner ranks sites and shows the links one would make.",
        "Vous pensez installer un répéteur ? La planification classe les emplacements et montre les liaisons qu’il établirait.",
        "Denk je aan een repeater? De Planner rangschikt locaties en toont de verbindingen die hij zou maken."),
    "best_upgrade": ("expert",
        None, None, None,
        "A better antenna, cable or mounting height there would help most.",
        "Une meilleure antenne, un meilleur câble ou une installation plus haute y seraient les plus utiles.",
        "Een betere antenne, kabel of montagehoogte zou daar het meest helpen."),
}


def declared(n):
    """Whether a repeater counts as out of service: a declared outage (history.py). A report written before that
    field, which a new version serves until its first analysis, has only the state."""
    return n["outage_start"] is not None if "outage_start" in n else n["status"] in FAILING


def silent_from(n, now):
    """When it fell silent: its last sign of life, else when its outage was declared, else what its silence says."""
    start = n["silent_since"] if n.get("silent_since") is not None else n.get("outage_start")
    return start if start is not None else now - (n.get("gap_h") or 0) * 3600


def _important_out(pks, nodes):
    """Those of ``pks`` every page counts as down: followed, and the outage declared."""
    by = {n["pk"]: n for n in nodes}
    return [by[pk] for pk in pks if pk in by and by[pk].get("region") and by[pk].get("status") != "retired"
            and by[pk].get("measurable") is not False and declared(by[pk])]


def important_out(report):
    """The important repeaters that are down, most important first: what the verdict must say before anything good."""
    problems = (report.get("summary") or {}).get("problems") or ()
    return _important_out([pk for p in problems if p.get("kind") == "repeaters_down" for pk in p.get("nodes") or ()], report.get("nodes") or ())


def verdict(report):
    """The level as the pages say it: "partly" when all is well but for important repeaters that are down
    (frontend/src/lib/outages.ts: verdict)."""
    lvl = (report.get("summary") or {}).get("level")
    return "partly" if lvl == "ok" and important_out(report) else lvl


def annotate(insights):
    """Add audience, simple_title(_fr, _nl) and action(_fr, _nl) to every finding (in place)."""
    for i in insights:
        audience, en, fr, nl, action, action_fr, action_nl = GUIDE[i["kind"]]
        n = i.get("n")
        i["audience"] = audience
        i["simple_title"] = _plural(n, *en) if en else i["title"]
        i["simple_title_fr"] = _plural(n, *fr) if fr else i.get("title_fr", i["title"])
        i["simple_title_nl"] = _plural(n, *nl) if nl else i.get("title_nl", i["title"])
        i["action"], i["action_fr"], i["action_nl"] = action, action_fr, action_nl
    return insights


def level(share_up, in_service, flow_ratio, now, stale_h, important_down, dropped=False):
    """(level, reasons) from the rules in the module docstring. ``now``: the score of the present
    state (report.score.now); ``dropped``: it raised an alert (report.score.alert)."""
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
    if now is not None and now < 35:
        bad.append("low_score")
    elif dropped:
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


def _sentences(region, region_fr, lvl, up, total, down, rare, flow_ratio, stale_h):
    lead = {"ok": f"The {region} mesh is working well", "warn": f"The {region} mesh is working, with some problems",
            "partly": f"The {region} mesh is working, except in places", "bad": f"The {region} mesh is badly disrupted"}[lvl]
    of = _of_fr(region_fr)
    lead_fr = {"ok": f"Le réseau {of} fonctionne bien", "warn": f"Le réseau {of} fonctionne, avec quelques problèmes",
               "partly": f"Le réseau {of} fonctionne, sauf par endroits", "bad": f"Le réseau {of} est fortement perturbé"}[lvl]
    if not total:
        en, fr = f"{lead}: no repeater in the region is in service.", f"{lead_fr} : aucun répéteur de la région n’est en service."
    else:
        en = f"{lead}: {up} of {total} {'followed ' if rare else ''}repeaters are up" + (
            f", {down} seem{'s' if down == 1 else ''} to be down." if down else ".")
        fr = f"{lead_fr} : {up} répéteur{'s' if up > 1 else ''} {'suivis ' if rare else ''}sur {total} {'sont' if up > 1 else 'est'} en service" + (
            f", {down} semble{'nt' if down > 1 else ''} en panne." if down else ".")
        if rare:
            en += f" {rare} other{' is' if rare == 1 else 's are'} heard too rarely to judge."
            fr += f" {rare} autre{' est entendu' if rare == 1 else 's sont entendus'} trop rarement pour en juger."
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
            out.append({"code": area, "name": REGIONS[area]["en"], "name_fr": REGIONS[area]["fr"], "name_nl": REGIONS[area]["nl"],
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
    # A repeater heard once a day is seldom "up" at any given hour, whatever its health: the light
    # follows those whose outage would show (measurable), dead ones included.
    followed = [n for n in in_service if n.get("measurable", True)] or in_service
    followed_up = sum(n["status"] == "up" for n in followed)
    # what the home and the status page count as out: a declared outage (history.py), not yet a doubtful silence
    followed_down = sum(map(declared, followed))
    rare = len(in_service) - len(followed)
    failing = [n for n in in_service if n["status"] in FAILING]
    fresh = sorted((n for n in failing if (n.get("gap_h") or 0) < OUTAGE_NEW_H),
                   key=lambda n: (n.get("gap_h") or 0, -n.get("importance", 0)))
    flow = report.get("traffic", {}).get("flow_ratio")
    now = (report.get("score", {}).get("now") or {}).get("value")
    dropped = bool(report.get("score", {}).get("alert"))
    last = meta.get("last_reception")
    stale_h = round(max(0.0, (meta["computed_at"] - last) / 3600), 1) if last else None
    insights = report.get("insights", [])
    weights = sorted(n.get("importance") or 0 for n in in_service)
    key = [n for n in followed if (n.get("importance") or 0) >= weights[(len(weights) - 1) * 3 // 4]]
    important_down = sum(n["status"] in FAILING for n in key) > KEY_DOWN * len(key)
    lvl, reasons = level(followed_up / len(followed) if followed else 0.0, len(in_service), flow, now, stale_h, important_down, dropped)
    worst = next((i.get("nodes", []) for i in insights if i["kind"] == "repeaters_down"), [])
    told = "partly" if lvl == "ok" and _important_out(worst, report["nodes"]) else lvl
    sentence, sentence_fr = _sentences(region, region_fr, told, followed_up, len(followed), followed_down, rare, flow, stale_h)
    # reaching the main mesh (coverage.py); the planner's best single link if that is missing
    cov = report.get("coverage") if (report.get("coverage") or {}).get("ok") else (report.get("planner") or {}).get("coverage") or {}
    area = cov.get("inside") or cov
    problems = [{k: i.get(k) for k in ("kind", "severity", "simple_title", "simple_title_fr", "simple_title_nl",
                                     "action", "action_fr", "action_nl")}
                | {"nodes": i.get("nodes", []) if i["kind"] == "repeaters_down" else i.get("nodes", [])[:8]}      # its length is the count shown
                for i in insights if i.get("audience") == "simple" and i["severity"] in ("critical", "warning")][:MAX_PROBLEMS]
    return {
        "level": lvl, "reasons": reasons, "sentence": sentence, "sentence_fr": sentence_fr,
        "repeaters_up": up, "repeaters_in_service": len(in_service), "repeaters_down": down,
        "repeaters_uncertain": uncertain, "share_up": round(share, 3),
        "repeaters_followed": len(followed), "repeaters_followed_up": followed_up, "repeaters_rarely_heard": rare,
        # alive, but nothing seen passing through: no observer near, or no traffic
        "repeaters_up_no_relay": sum(n["status"] == "up" and (n.get("relays_24h") or 0) < 1 for n in in_service),
        # by silence, not by when it was declared; the two counts add up to repeaters_down
        "outages": [{"pk": n["pk"], "area": n.get("area"), "status": n["status"],
                     "since": n.get("silent_since") or round(meta["generated"] - (n.get("gap_h") or 0) * 3600)}
                    for n in fresh[:MAX_OUTAGES]],
        "outages_recent": len(fresh), "outages_older": len(failing) - len(fresh),
        "coverage_share": None if area.get("share_50") is None else round(area["share_50"], 3), "coverage_km2": area.get("expected_km2"),
        "coverage_scope": "inside" if cov.get("inside") else "disc",
        "coverage_people": area.get("people_50"), "residents": area.get("residents"), "areas": _areas(meta["region"].get("code"), in_service),
        "relays_1h": round(sum(n.get("relays_1h") or 0 for n in reg)),
        "flow_ratio": flow, "stale_h": stale_h, "problems": problems,
    }
