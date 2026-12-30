"""Pages to share, served by the API from the published snapshot: one per repeater, one for the whole
network, an SVG badge, and an Atom feed of the outages.

    /relais/<key>  /repeater/<key>  /relay/<key>     a repeater, in French, Dutch or English
    /statut        /toestand        /status          the network
    /rejoindre     /meedoen         /join            how to join it, with the radio settings measured
    /badge/<key>.svg?lang=nl                         a badge for a README or a website
    /badge/<key>.png  /badge/network.png             the picture a chat shows for a link (preview.py)
    /api/v1/incidents.atom?area=be-vbr&lang=fr       the outages worth a notice, national or per area

``<key>`` is a public key or its first 8 characters or more, when only one repeater starts that way. The
dashboard's own links carry the key behind a #, which no server sees: these addresses give a chat a title
and a preview. Everything comes through the Snapshot, so a hidden node has no page. Names come off the
air: every one is escaped, and stripped of what XML forbids.
"""
from __future__ import annotations

import datetime as dt
import html
import re
import xml.etree.ElementTree as ET
from functools import lru_cache
from threading import Lock

from . import database, repeaters
from . import history as HI
from .api import INCIDENTS_FEED as FEED
from .api import APIError
from .belgium import DOMAIN, REGIONS, leaves, outline
from .render import HOMES as HOME
from .render import GUIDE_PAGES, _css, _script, followed_out, head_links, render_guide
from .render import page as in_shell
from .preview import draw, place
from .summary import declared, important_out, silent_from, verdict

RELAY = {"fr": "/relais", "nl": "/repeater", "en": "/relay"}
STATUS = {"fr": "/statut", "nl": "/toestand", "en": "/status"}
GUIDE = {lang: f"/{page}" for lang, page in GUIDE_PAGES.items()}
CLAIM = {lang: path for path, lang in repeaters.PAGES.items()}
BADGE = "/badge"
NETWORK = "network.png"       # /badge/network.png: the social preview of every page that is not about one repeater
KEY = re.compile(r"[0-9a-f]{8,64}")
CONTROL = re.compile("[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]")
FEED_ENTRIES = 50
OUTAGES = 5              # on a repeater's page
LISTED = 10              # open outages on the network's page
CACHE = 512
FRESH = "public, max-age=60, must-revalidate"      # what the site's proxy sends too
DESCRIBED = b"<!--described-->"      # where relay() leaves room for the owner's words; a name off the air is escaped, so never this
ATOM = "http://www.w3.org/2005/Atom"

STATES = {        # status -> (colour, shape: the dashboard's own, frontend/src/lib/status.ts), then the words
    "up": ("good", "circle", {"fr": "En service", "nl": "In dienst", "en": "In service"}),
    "uncertain": ("warning", "diamond", {"fr": "Plus calme que d’habitude", "nl": "Stiller dan gewoonlijk", "en": "Quieter than usual"}),
    "likely-down": ("serious", "tri", {"fr": "Panne probable", "nl": "Waarschijnlijk uitgevallen", "en": "Likely down"}),
    "down": ("critical", "cross", {"fr": "En panne", "nl": "Uitgevallen", "en": "Down"}),
    "idle": ("idle", "ring", {"fr": "Annonce seule", "nl": "Alleen adverts", "en": "Advert only"}),
    "retired": ("retired", "small", {"fr": "Plus entendu", "nl": "Niet meer gehoord", "en": "No longer heard"}),
}
EARLY = ("warning", "diamond", {"fr": "Incertain, panne pas encore confirmée", "nl": "Onzeker, storing nog niet bevestigd", "en": "Uncertain, outage not confirmed yet"})
RARE = ("warning", "diamond", {"fr": "Silencieux, rarement entendu", "nl": "Stil, zelden gehoord", "en": "Silent, rarely heard"})
SHAPES = {"circle": '<circle cx="8" cy="8" r="5.2" fill="currentColor"/>',
          "diamond": '<path d="M8 2.6 13.4 8 8 13.4 2.6 8Z" fill="none" stroke="currentColor" stroke-width="1.9"/>',
          "tri": '<path d="M2 3.6h12L8 13.8Z" fill="currentColor"/>',
          "cross": '<path d="M3.8 3.8l8.4 8.4m0-8.4-8.4 8.4" stroke="currentColor" stroke-width="2.8" stroke-linecap="square"/>',
          "ring": '<circle cx="8" cy="8" r="4.4" fill="none" stroke="currentColor" stroke-width="1.6"/>',
          "small": '<circle cx="8" cy="8" r="2.6" fill="currentColor"/>'}
# theme.css in light; the amber is its ink, dark enough under white text
BADGE_COLOURS = {"good": "#006b4f", "warning": "#785600", "serious": "#ad4208", "critical": "#980020", "idle": "#3d464c", "retired": "#66717a"}
LEVELS = {"ok": ("up", {"fr": "Le réseau fonctionne bien", "nl": "Het netwerk werkt goed", "en": "The network is working well"}),
          "partly": ("uncertain", {"fr": "Le réseau fonctionne, sauf par endroits", "nl": "Het netwerk werkt, op enkele plaatsen na", "en": "The network is working, except in places"}),
          "warn": ("uncertain", {"fr": "Le réseau fonctionne, avec quelques problèmes", "nl": "Het netwerk werkt, met enkele problemen",
                                 "en": "The network is working, with some problems"}),
          "bad": ("down", {"fr": "Le réseau est fortement perturbé", "nl": "Het netwerk is zwaar verstoord", "en": "The network is badly disrupted"})}

CAUSES = {      # what was seen, never more: {n}, {of}, {days} come from the evidence
    "observer": {"fr": "L’observateur qui l’entendait s’est tu au même moment : le répéteur fonctionne peut-être toujours.",
                 "nl": "De observer die hem hoorde, viel op hetzelfde moment stil: misschien werkt de repeater nog.",
                 "en": "The observer that heard it went silent at the same moment: the repeater may still be working."},
    "radio_settings": {"fr": "Il annonce un autre réglage radio que celui du réseau.", "nl": "Hij meldt een andere radio-instelling dan die van het netwerk.",
                       "en": "It reports another radio setting than the network's."},
    "restart": {"fr": "Il est revenu avec son horloge remise à zéro : il a redémarré.", "nl": "Hij kwam terug met een teruggezette klok: hij is herstart.",
                "en": "It came back with its clock reset: it restarted."},
    "neighbours": {"fr": "{n} de ses {of} voisins connus étaient muets au même moment : il est peut-être seulement hors de portée d’écoute.",
                   "nl": "{n} van zijn {of} bekende buren waren op hetzelfde moment stil: misschien wordt hij alleen niet meer gehoord.",
                   "en": "{n} of its {of} known neighbours were silent at the same moment: it may only be out of earshot."},
    "neighbour": {"fr": "Son seul voisin connu était muet au même moment : il est peut-être seulement hors de portée d’écoute.",
                  "nl": "Zijn enige bekende buur was op hetzelfde moment stil: misschien wordt hij alleen niet meer gehoord.",
                  "en": "Its only known neighbour was silent at the same moment: it may only be out of earshot."},
    "reboots": {"fr": "Il a redémarré {n} fois en {days} jours.", "nl": "Hij is {n} keer herstart in {days} dagen.", "en": "It restarted {n} times in {days} days."},
    "night": {"fr": "Il se tait souvent le soir et revient le matin ({n} nuits en 30 jours) : batterie faible, ou peu de trafic la nuit.",
              "nl": "Hij valt vaak 's avonds stil en komt 's ochtends terug ({n} nachten in 30 dagen): zwakke batterij, of weinig verkeer 's nachts.",
              "en": "It often goes silent in the evening and returns in the morning ({n} nights in 30 days): a weak battery, or little traffic at night."},
    "busy": {"fr": "Il émettait au moins {n} % du temps juste avant.", "nl": "Hij zond vlak daarvoor minstens {n}% van de tijd.",
             "en": "It was transmitting at least {n}% of the time just before."},
    "flapping": {"fr": "Il a eu {n} pannes en {days} jours.", "nl": "Hij had {n} storingen in {days} dagen.", "en": "It had {n} outages in {days} days."},
    "unknown": {"fr": "Cause inconnue.", "nl": "Oorzaak onbekend.", "en": "Cause unknown."},
}
CHECKS = {
    "check_observer": {"fr": "Vérifiez d’abord l’alimentation et la connexion de l’observateur.", "nl": "Controleer eerst de voeding en de verbinding van de observer.",
                       "en": "Check the observer's power and connection first."},
    "check_radio": {"fr": "Comparez sa fréquence et son profil radio à ceux du réseau.", "nl": "Vergelijk zijn frequentie en radioprofiel met die van het netwerk.",
                    "en": "Compare its frequency and radio profile with the network's."},
    "check_power": {"fr": "Vérifiez l’alimentation, puis réglez l’horloge.", "nl": "Controleer de voeding en stel daarna de klok in.",
                    "en": "Check its power supply, then set its clock."},
    "check_neighbours": {"fr": "Regardez d’abord ses voisins.", "nl": "Bekijk eerst zijn buren.", "en": "Look at its neighbours first."},
    "check_battery": {"fr": "Vérifiez la batterie et le panneau solaire, s’il en a un.", "nl": "Controleer de batterij en het zonnepaneel, als hij er een heeft.",
                      "en": "Check the battery, and the solar panel if it has one."},
    "lower_traffic": {"fr": "Limitez les messages qu’il relaie : set flood.max.unscoped 4, et une portée régionale.",
                      "nl": "Beperk wat hij doorstuurt: set flood.max.unscoped 4, en een regionale scope.",
                      "en": "Limit what it relays: set flood.max.unscoped 4, and a region scope."},
    "check_power_antenna": {"fr": "Vérifiez l’alimentation et l’antenne, puis redémarrez-le.", "nl": "Controleer de voeding en de antenne en herstart hem.",
                            "en": "Check its power and antenna, then restart it."},
}
T = {
    "fr": {"week": "Les 7 derniers jours", "avail": "Disponible {} du temps mesuré.", "partly": "Disponible {} du temps mesuré ({} h sur 168).", "w0": "Aucune panne de plus de 30 minutes.", "w1": "Une panne, de {}.", "wn": "{} pannes, la plus longue de {}.",
           "wopen": "Elle dure encore.", "wlast": "La dernière dure encore.", "unknown": "Pas de mesure", "hours": "{} h", "for": "soit {}",
           "relay": "Répéteur MeshCore", "network": "État du réseau MeshCore", "silent": "Silencieux depuis {}", "heard": "Dernier signe de vie : {}",
           "days7": "Disponible sur 7 jours", "days30": "Disponible sur 30 jours", "relays": "Relais vus en 24 h", "rare": "Entendu trop rarement pour mesurer ses pannes.",
           "history": "Les 30 derniers jours", "measured": "Mesuré {} jours sur {}.", "ago30": "il y a 30 jours", "today": "aujourd’hui", "bar": "{} : {}", "nodata": "pas assez de mesures",
           "outages": "Dernières pannes", "none": "Aucune panne de plus de 30 minutes pendant les jours mesurés.", "began": "Silencieux depuis", "ended": "Entendu à nouveau", "length": "Durée", "open": "en cours",
           "why": "Que s’est-il passé ?", "cut": "Sans lui, {} répéteurs n’ont plus de chemin connu vers le réseau.", "cut1": "Sans lui, un répéteur n’a plus de chemin connu vers le réseau.",
           "sheet": "Ouvrir la fiche complète", "map": "Ouvrir la carte du réseau", "badge": "Afficher son état sur votre site", "feed": "Flux Atom des pannes",
           "note": "Calculé le {} à partir des paquets que les observateurs ont entendus. Un répéteur que personne n’écoute paraît silencieux.",
           "share7": "Disponible {} du temps mesuré sur 7 jours", "followed": "Répéteurs suivis en service", "doubt": "Incertains", "now": "Aujourd’hui", "built": "Structure", "likely1": "{} en panne, dont une probable.", "likely": "{} en panne, dont {} probables.", "worst1": "Un répéteur important est en panne.", "worst": "{} répéteurs importants sont en panne.", "provinces": "Par province", "people": "Joignable en rue", "peoplenote": "Joignable en rue : la probabilité moyenne qu’un habitant joigne le réseau avec une radio portative, dehors, selon le modèle radio. L’accueil compte autre chose : les habitants qui vivent là où elle atteint 50 %.", "excerpt": "{} : {} répéteurs suivis sur {} en service, {} en panne. Pannes en cours et état du réseau MeshCore belge, province par province.", "province": "Province", "up": "En service", "chart": "Carte : {} en service, {} en panne, {} incertains", "nowhere": "Sans position en Belgique", "unsure": "Incertain : plus calme que d’habitude, ou pas encore confirmé en panne.", "rarely": "{} autres sont entendus trop rarement pour en juger.", "here": "Sa place en Belgique", "early": "Pas encore compté comme une panne : une deuxième analyse de suite doit le trouver silencieux.", "outs": "En panne",
           "openlist": "Pannes en cours", "key": "Répéteurs importants", "others": "Autres pannes",
           "opennone": "Aucun répéteur suivi n’est en panne.", "back": "Entendu à nouveau {}, après {} de silence.",
           "scores": "Aujourd’hui note les répéteurs entendus, les pannes, le temps d’antenne et le trafic. Structure note les chemins de secours, la marge radio et les habitants couverts.",
           "asof": "Situation du {}.", "feedtitle": "Pannes du réseau MeshCore · {}", "e_open": "{} : silencieux depuis {}", "e_end": "{} : de retour après {} de silence", "together": "{} répéteurs se sont tus dans la même heure · {}",
           "togethertext": "{} se sont tus entre {} et {}. Un tel groupe arrive rarement par hasard : cherchez ce qu’ils ont en commun, comme l’alimentation ou un observateur.",
           "more": "Et {} de plus sur le tableau de bord.",
           "scan": "Modèle 3D du répéteur", "turn": "Tournez-le avec un doigt, la souris ou les flèches du clavier.", "closer": "Agrandir", "farther": "Réduire", "mine": "Il est à vous ? Décrivez-le", "described": "Décrit par son propriétaire", "report": "Signaler cette description", "wrong": "Quel est le problème ? (facultatif)",
           "hides": "La description est masquée tout de suite, jusqu’à notre vérification. Laissez une adresse si vous voulez une réponse.", "send": "Signaler et masquer",
           "sent": "Merci. La description est masquée, et nous allons la vérifier.", "checked": "Nous avons déjà vérifié cette description : elle reste affichée.",
           "unsent": "Le signalement n’est pas parti. Réessayez dans une minute."},
    "nl": {"week": "De laatste 7 dagen", "avail": "Beschikbaar: {} van de gemeten tijd.", "partly": "Beschikbaar: {} van de gemeten tijd ({} van de 168 u).", "w0": "Geen storing van meer dan 30 minuten.", "w1": "Eén storing, van {}.", "wn": "{} storingen, de langste van {}.",
           "wopen": "Ze duurt nog voort.", "wlast": "De laatste duurt nog voort.", "unknown": "Geen meting", "hours": "{} u", "for": "al {}",
           "relay": "MeshCore-repeater", "network": "Toestand van het MeshCore-netwerk", "silent": "Stil sinds {}", "heard": "Laatste teken van leven: {}",
           "days7": "Beschikbaar over 7 dagen", "days30": "Beschikbaar over 30 dagen", "relays": "Doorgestuurd in 24 u", "rare": "Te zelden gehoord om zijn storingen te meten.",
           "history": "De laatste 30 dagen", "measured": "Gemeten op {} van de {} dagen.", "ago30": "30 dagen geleden", "today": "vandaag", "bar": "{}: {}", "nodata": "te weinig metingen",
           "outages": "Laatste storingen", "none": "Geen storing van meer dan 30 minuten op de gemeten dagen.", "began": "Stil sinds", "ended": "Opnieuw gehoord", "length": "Duur", "open": "bezig",
           "why": "Wat is er gebeurd?", "cut": "Zonder hem hebben {} repeaters geen bekend pad naar het netwerk meer.", "cut1": "Zonder hem heeft één repeater geen bekend pad naar het netwerk meer.",
           "sheet": "De volledige fiche openen", "map": "De netwerkkaart openen", "badge": "Zijn toestand op je site tonen", "feed": "Atom-feed van de storingen",
           "note": "Berekend op {} uit de pakketten die de observers hoorden. Een repeater waar niemand naar luistert, lijkt stil.",
           "share7": "Beschikbaar: {} van de gemeten tijd over 7 dagen", "followed": "Gevolgde repeaters in dienst", "doubt": "Onzeker", "now": "Vandaag", "built": "Structuur", "likely1": "{} uitgevallen, waarvan één waarschijnlijk.", "likely": "{} uitgevallen, waarvan {} waarschijnlijk.", "worst1": "Eén belangrijke repeater is uitgevallen.", "worst": "{} belangrijke repeaters zijn uitgevallen.", "provinces": "Per provincie", "people": "Bereikbaar op straat", "peoplenote": "Bereikbaar op straat: de gemiddelde kans dat een inwoner buiten met een draagbare radio het netwerk bereikt, volgens het radiomodel. De startpagina telt iets anders: de inwoners die wonen waar die kans 50% haalt.", "excerpt": "{}: {} van de {} gevolgde repeaters in dienst, {} uitgevallen. Lopende storingen en toestand van het Belgische MeshCore-netwerk, per provincie.", "province": "Provincie", "up": "In dienst", "chart": "Kaart: {} in dienst, {} uitgevallen, {} onzeker", "nowhere": "Zonder positie in België", "unsure": "Onzeker: stiller dan gewoonlijk, of nog niet bevestigd als storing.", "rarely": "{} andere worden te zelden gehoord om erover te oordelen.", "here": "Zijn plaats in België", "early": "Nog niet als storing geteld: een tweede analyse op rij moet hem stil vinden.", "outs": "Uitgevallen",
           "openlist": "Lopende storingen", "key": "Belangrijke repeaters", "others": "Andere storingen",
           "opennone": "Geen enkele gevolgde repeater is uitgevallen.", "back": "Opnieuw gehoord {}, na {} stilte.",
           "scores": "Vandaag beoordeelt de gehoorde repeaters, de storingen, de zendtijd en het verkeer. Structuur beoordeelt de reservepaden, de radiomarge en de gedekte inwoners.",
           "asof": "Toestand op {}.", "feedtitle": "Storingen in het MeshCore-netwerk · {}", "e_open": "{}: stil sinds {}", "e_end": "{}: terug na {} stilte", "together": "{} repeaters vielen binnen hetzelfde uur stil · {}",
           "togethertext": "{} vielen stil tussen {} en {}. Zo'n groep is zelden toeval: zoek wat ze gemeen hebben, zoals de voeding of een observer.",
           "more": "En nog {} op het dashboard.",
           "scan": "3D-model van de repeater", "turn": "Draai hem met een vinger, de muis of de pijltoetsen.", "closer": "Inzoomen", "farther": "Uitzoomen", "mine": "Is hij van jou? Beschrijf hem", "described": "Beschreven door de eigenaar", "report": "Deze beschrijving melden", "wrong": "Wat is er mis mee? (optioneel)",
           "hides": "De beschrijving wordt meteen verborgen, tot we ze hebben nagekeken. Laat een adres achter als je een antwoord wilt.", "send": "Melden en verbergen",
           "sent": "Bedankt. De beschrijving is verborgen, en we kijken ze na.", "checked": "We hebben deze beschrijving al nagekeken: ze blijft zichtbaar.",
           "unsent": "De melding is niet verstuurd. Probeer het over een minuut opnieuw."},
    "en": {"week": "The last 7 days", "avail": "Available {} of the time measured.", "partly": "Available {} of the time measured ({} of 168 h).", "w0": "No outage of more than 30 minutes.", "w1": "One outage, of {}.", "wn": "{} outages, the longest of {}.",
           "wopen": "It is not over.", "wlast": "The latest is not over.", "unknown": "Not measured", "hours": "{} h", "for": "for {}",
           "relay": "MeshCore repeater", "network": "MeshCore network status", "silent": "Silent since {}", "heard": "Last sign of life: {}",
           "days7": "Available over 7 days", "days30": "Available over 30 days", "relays": "Relays seen in 24 h", "rare": "Heard too rarely to measure its outages.",
           "history": "The last 30 days", "measured": "Measured on {} of {} days.", "ago30": "30 days ago", "today": "today", "bar": "{}: {}", "nodata": "not enough measurements",
           "outages": "Latest outages", "none": "No outage of more than 30 minutes on the days measured.", "began": "Silent since", "ended": "Heard again", "length": "Length", "open": "still out",
           "why": "What happened?", "cut": "Without it, {} repeaters have no known path to the network left.", "cut1": "Without it, one repeater has no known path to the network left.",
           "sheet": "Open the full sheet", "map": "Open the network map", "badge": "Show its state on your site", "feed": "Atom feed of outages",
           "note": "Computed on {} from the packets the observers heard. A repeater nobody listens to looks silent.",
           "share7": "Available {} of the time measured over 7 days", "followed": "Followed repeaters in service", "doubt": "Uncertain", "now": "Today", "built": "Structure", "likely1": "{} down, one of them likely.", "likely": "{} down, {} of them likely.", "worst1": "One important repeater is down.", "worst": "{} important repeaters are down.", "provinces": "By province", "people": "Reachable outdoors", "peoplenote": "Reachable outdoors: the average probability that a resident reaches the network with a handheld radio in the street, according to the radio model. The home page counts something else: the residents who live where it reaches 50%.", "excerpt": "{}: {} of {} followed repeaters in service, {} down. Current outages and the state of the Belgian MeshCore network, province by province.", "province": "Province", "up": "In service", "chart": "Map: {} in service, {} down, {} uncertain", "nowhere": "No position in Belgium", "unsure": "Uncertain: quieter than usual, or an outage not confirmed yet.", "rarely": "{} others are heard too rarely to judge.", "here": "Where it is in Belgium", "early": "Not counted as an outage yet: a second analysis in a row has to find it silent.", "outs": "Down",
           "openlist": "Outages under way", "key": "Important repeaters", "others": "Other outages",
           "opennone": "No followed repeater is down.", "back": "Heard again {}, after {} of silence.",
           "scores": "Today rates the repeaters heard, outages, airtime and traffic. Structure rates the spare paths, the radio margin and the residents covered.",
           "asof": "As of {}.", "feedtitle": "MeshCore network outages · {}", "e_open": "{}: silent since {}", "e_end": "{}: back after {} of silence", "together": "{} repeaters went silent within the same hour · {}",
           "togethertext": "{} went silent between {} and {}. Chance rarely makes such a group: look for what they share, such as a power supply or an observer.",
           "more": "And {} more on the dashboard.",
           "scan": "3D model of the repeater", "turn": "Turn it with a finger, the mouse or the arrow keys.", "closer": "Zoom in", "farther": "Zoom out", "mine": "Is it yours? Describe it", "described": "Described by its owner", "report": "Report this description", "wrong": "What is wrong with it? (optional)",
           "hides": "The description is hidden at once, until we have checked it. Leave an address if you want an answer.", "send": "Report and hide",
           "sent": "Thank you. The description is hidden, and we will check it.", "checked": "We have already checked this description: it stays.",
           "unsent": "The report was not sent. Try again in a minute."},
}
WEEKDAYS = {"fr": "lun. mar. mer. jeu. ven. sam. dim.", "nl": "ma di wo do vr za zo", "en": "Mon Tue Wed Thu Fri Sat Sun"}
MONTHS = {"fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
          "nl": "januari februari maart april mei juni juli augustus september oktober november december",
          "en": "January February March April May June July August September October November December"}


def text(value) -> str:
    """A name off the air, without the characters XML 1.0 forbids."""
    return CONTROL.sub("", str(value))


def esc(value) -> str:
    return html.escape(text(value))


def when(ts, lang, tz) -> str:
    """mar. 22 décembre 03:40, in the network's local time."""
    at = dt.datetime.fromtimestamp(ts, tz)
    return f"{WEEKDAYS[lang].split()[at.weekday()]} {at.day} {MONTHS[lang].split()[at.month - 1]} {at:%H:%M}"


def lasted(seconds, lang) -> str:
    """A length of time as the dashboard writes it (frontend/src/lib/format.ts: duration)."""
    minutes = max(1, round(seconds / 60))
    hour, day = {"fr": ("h", "j"), "nl": ("u", "d"), "en": ("h", "d")}[lang]
    if minutes < 60:
        return f"{minutes} min"
    if minutes < 600 and minutes % 60:
        return f"{minutes // 60} {hour} {minutes % 60:02}"
    if minutes < 48 * 60:
        return f"{round(minutes / 60)} {hour}"
    days = minutes / 1440
    return (f"{days:.0f}" if days >= 10 else f"{days:.1f}".removesuffix(".0").replace(".", "." if lang == "en" else ",")) + f" {day}"


def percent(share, lang) -> str:
    if share is None:
        return "—"
    whole = min(int(share * 100 + 0.5), 100 if share >= 1 else 99)     # 99.8 % is not "always"
    return f"{whole} %" if lang == "fr" else f"{whole}%"


def number(value, lang) -> str:
    return f"{round(value):,}".replace(",", {"fr": " ", "nl": ".", "en": ","}[lang])


def state_of(n) -> tuple:
    """A repeater's state as the dashboard names it (relays.ts, stateOf): one heard too rarely to judge is silent, not
    down, and an outage not declared yet is uncertain."""
    if n["status"] not in HI.UNAVAILABLE:
        return STATES[n["status"]]
    return RARE if not n.get("measurable", True) else STATES[n["status"]] if declared(n) else EARLY


def mark(state, n=None) -> str:
    colour, shape, _words = state_of(n) if n else STATES[state]
    return f'<svg class="rl-mark rl-{colour}" viewBox="0 0 16 16" aria-hidden="true">{SHAPES[shape]}</svg>'


@lru_cache(maxsize=1)
def land() -> str:
    """The provinces, in the frame of the social preview."""
    ring = lambda points: "M" + "L".join("{:.0f} {:.0f}".format(*place(*point)) for point in points) + "Z"
    return "".join(f'<path d="{"".join(map(ring, outline(code, 0.8)))}"/>' for code in leaves("be"))


def chart(label, body, kind="") -> str:
    """Belgium with ``body`` drawn on it. Strokes keep their width whatever the size of the map (relay.css)."""
    return (f'<svg class="rl-map {kind}" viewBox="510 42 666 544" role="img" aria-label="{esc(label)}">'
            f'<g class="rl-land"><g id="land">{land()}</g></g><use class="rl-land is-inside" href="#land"/>{body}</svg>')


def pin(n) -> str:
    """A repeater's state on the map: its shape, its name under the pointer."""
    colour, shape, _words = state_of(n)
    return '<g class="rl-pin rl-{}" transform="translate({:.0f} {:.0f})"><title>{}</title><g>{}</g></g>'.format(colour, *place(n["lat"], n["lon"]), esc(n["name"]), SHAPES[shape])


def located(nodes) -> list:
    return [n for n in nodes if n.get("lat") is not None and n.get("lon") is not None]


def followed(report) -> tuple[list, list, list]:
    """The followed repeaters: in service, uncertain, and out, the latest to go silent first. The home page counts the
    same way (render.followed_out, frontend/src/lib/relays.ts): an outage counts once declared."""
    kept = [n for n in report["nodes"] if n.get("region") and n["status"] != "retired" and n.get("measurable") is not False]
    live = [n for n in kept if not declared(n)]
    return [n for n in live if n["status"] == "up"], [n for n in live if n["status"] != "up"], followed_out(report)


def area_name(code, lang) -> str:
    return REGIONS[code][lang] if code in REGIONS else ""


def cause_text(cause, lang) -> str:
    e = cause.get("evidence") or {}
    n = round(e["duty_1h"] * 100) if "duty_1h" in e else e.get("nights", e.get("n"))
    code = "neighbour" if cause["code"] == "neighbours" and e["of"] == 1 else cause["code"]
    return CAUSES[code][lang].format(n=n, of=e.get("of"), days=e.get("days"))


class Pages:
    def __init__(self, snapshot, origin, brand="BeMeshLink", repeaters=None):
        self.snapshot, self.origin, self.brand, self.repeaters = snapshot, (origin or "").rstrip("/"), brand, repeaters
        self._lock, self._of, self._cache = Lock(), None, {}

    @staticmethod
    def is_route(path) -> bool:
        head = "/" + path.lstrip("/").split("/", 1)[0]
        return path == FEED or path in (*STATUS.values(), *GUIDE.values()) or path != head and head in (*RELAY.values(), BADGE)

    def respond(self, path, params) -> tuple[bytes, str, str]:
        """(body, content type, Cache-Control), or an APIError. Kept until the snapshot changes, but for the owner's words."""
        seen = params.get("seen", "")
        if path != FEED and not path.startswith(BADGE + "/"):
            params = {}        # a chat or a social network adds its own (fbclid, utm_source) to a shared address
        elif params.keys() - ({"area", "lang"} if path == FEED else {"lang"}):
            raise APIError(400, "Unknown parameter")
        if params.get("lang", "fr") not in T:
            raise APIError(400, "lang must be fr, nl or en")
        if "area" in params and params["area"] not in REGIONS:
            raise APIError(400, "area must be a Belgian area code such as be-vbr")
        report, target = self.snapshot.read(), None
        head, _, name = path[1:].partition("/")
        if path != FEED and "/" + head in (BADGE, *RELAY.values()):
            if "/" + head == BADGE and not name.endswith((".svg", ".png")):
                raise APIError(404, "Unknown endpoint")
            if path != f"{BADGE}/{NETWORK}":
                target = self.find(report, name[:-4] if "/" + head == BADGE else name)
        # one copy per repeater, whatever the length and case of the key asked for: nobody can fill the cache with aliases
        key = ("/" + head, name[-4:] == ".png", target["pk"], params.get("lang", "fr")) if target else (path, *sorted(params.items()))
        with self._lock:
            if self._of is not report:
                self._of, self._cache = report, {}
            out = self._cache.get(key)
        if out is None:
            out = self._render(report, path, params, target)
            with self._lock:
                if self._of is report and len(self._cache) < CACHE:
                    self._cache[key] = out
        body, kind = out
        if DESCRIBED not in body:
            return body, kind, FRESH
        # asked at each request, and stored by nobody: a description reported or hidden is gone from the next answer
        said = self._described(target["pk"], next(lang for lang, route in RELAY.items() if path.startswith(route + "/")), seen)
        return body.replace(DESCRIBED, said.encode("utf-8")), kind, "no-store" if said else FRESH

    def _render(self, report, path, params, target):
        page = "text/html; charset=utf-8"
        if path == FEED:
            return self.feed(report, params.get("area"), params.get("lang", "fr")), "application/atom+xml; charset=utf-8"
        if path.startswith(BADGE + "/") and path.endswith(".png"):
            return self.picture(report, target, params.get("lang", "fr")), "image/png"
        if path in GUIDE.values():
            preset = (report["meta"].get("radio") or {}).get("preset")
            return render_guide(next(lang for lang, route in GUIDE.items() if path == route), preset, self.brand, self.origin).encode("utf-8"), page
        if target is None:
            return self.status(report, next(lang for lang, route in STATUS.items() if path == route)), page
        if path.startswith(BADGE + "/"):
            return self.badge(target, params.get("lang", "fr")), "image/svg+xml; charset=utf-8"
        return self.relay(report, target, next(lang for lang, route in RELAY.items() if path.startswith(route + "/"))), page

    @staticmethod
    def find(report, key) -> dict:
        key = key.lower()
        found = [n for n in report["nodes"] if n.get("region") and n["pk"].startswith(key)] if KEY.fullmatch(key) else []
        if len(found) != 1:
            raise APIError(404, "Unknown repeater, or more than one starts with this key")
        return found[0]

    def history(self, pk) -> dict:
        try:
            return self.snapshot.history()["nodes"].get(pk) or {}
        except APIError:
            return {}

    def tz(self, report):
        return HI.zone((report.get("uptime") or {}).get("tz") or HI.TZ)

    def _shell(self, lang, title, description, body, routes, feed, extra="", picture=NETWORK):
        """The page, in the shell of the pages beside the dashboard; ``routes``: {language: path of this page}."""
        links = (head_links(lang, routes, title, description, self.brand, self.origin, f"{BADGE}/{picture}?lang={lang}")
                 + f'<link rel="alternate" type="application/atom+xml" title="{esc(T[lang]["feed"])}" href="{html.escape(feed)}">' + extra)
        return in_shell(lang, text(f"{title} · {self.brand}"), f'<main class="pg-main rl-main" id="content">{body}</main>', links=links, pages=routes,
                        css=_css("relay", font=False), brand=self.brand, home=HOME[lang], root="/").encode("utf-8")

    @staticmethod
    def _cut(item, lang) -> str:
        cut = item["impact"].get("n_cut", 0)
        return "" if not cut else T[lang]["cut1"] if cut == 1 else T[lang]["cut"].format(cut)

    def _why(self, item, lang, opened=True) -> str:
        return " ".join([*filter(None, [self._cut(item, lang)]), cause_text(item["cause"], lang), *([CHECKS[item["action"]][lang]] if opened else [])])

    def _time(self, ts, lang, tz) -> str:
        stamp = dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return f'<time datetime="{stamp}">{when(ts, lang, tz)}</time>'

    def _described(self, pk, lang, seen="") -> str:
        """What its owner says of it (repeaters.py), and the way to report it. ``seen``: the publisher's, who still sees it then."""
        t = T[lang]
        try:
            said = self.repeaters.public(pk, lang, seen)
        except (OSError, *database.errors()):      # the rest of the page does not depend on it
            return ""
        if not said["rows"]:
            return ""
        lines = "".join(f"<div><dt>{esc(label)}</dt><dd>{esc(value)}</dd></div>" for label, value in said["rows"])
        scan = said["model"] and (f'<figure class="rl-scan" id="rl-scan" data-model="{said["model"]["url"]}"><canvas tabindex="0" role="img" aria-label="{t["scan"]}"></canvas>'
                                  f'<div><button type="button" class="pg-btn" data-zoom="1.25" aria-label="{t["closer"]}">+</button>'
                                  f'<button type="button" class="pg-btn" data-zoom="0.8" aria-label="{t["farther"]}">−</button></div><figcaption class="pg-help">{t["turn"]}</figcaption></figure>')
        return (f'<section id="rl-described"><h2>{t["described"]}</h2>{scan or ""}<dl class="rl-described">{lines}</dl>'
                f'<details class="pg-fold"><summary>{t["report"]}</summary><form data-to="{repeaters.API}/{pk}/report"><label for="rl-wrong">{t["wrong"]}</label>'
                f'<textarea id="rl-wrong" rows="3" maxlength="{repeaters.REPORT_MAX}" aria-describedby="rl-hides"></textarea><p class="pg-help" id="rl-hides">{t["hides"]}</p>'
                f'<div class="pg-actions"><button type="submit" class="pg-btn">{t["send"]}</button></div></form></details></section>'
                f'<p class="pg-state" id="rl-reported" role="status" tabindex="-1" data-sent="{t["sent"]}" data-checked="{t["checked"]}" data-unsent="{t["unsent"]}"></p>'
                + (_script("model", lang) if scan else "") + _script("relay", lang))

    # ---------------------------------------------------------------- a repeater
    def relay(self, report, n, lang) -> bytes:
        t, tz, pk = T[lang], self.tz(report), n["pk"]
        kept, now = self.history(pk), report["meta"]["generated"]
        words = state_of(n)[2][lang]
        measured = n.get("measurable", True)
        up7, up30 = (kept.get("up7"), kept.get("up30")) if measured else (None, None)       # heard too rarely: no figure to defend
        failing, last = n["status"] in HI.UNAVAILABLE, n.get("silent_since")
        described = [words, *([t["silent"].format(when(last, lang, tz))] if failing and last else []),
                     *([t["share7"].format(percent(up7, lang))] if up7 is not None and n.get("measurable") else [])]
        area = area_name(n.get("area"), lang)
        item = next((x for x in (report.get("incidents") or {}).get("items", ()) if x["pk"] == pk and x["end"] is None), None)
        since = f', {t["for"].format(lasted(now - last, lang))}' if failing and last else ""
        body = [f'<p class="rl-kind">{t["relay"]}{" · " + esc(area) if area else ""}</p><h1 class="page-title">{esc(n["name"])}</h1>'
                f'<section class="rl-now">{self._here(n, lang)}<p class="rl-state">{mark(n["status"], n)}{words}</p>'
                + (f'<p>{t["silent" if failing else "heard"].format(self._time(last, lang, tz))}{since}.</p>' if last else "")
                + (f'<h2 class="rl-why">{t["why"]}</h2><p>{esc(self._why(item, lang))}</p>' if item else f'<p>{t["early"]}</p>' if failing and measured and n.get("outage_start") is None and "outage_start" in n else "")
                + f'<p class="pg-actions"><a class="pg-btn is-primary" href="{HOME[lang]}#node={pk}">{t["sheet"]}</a></p></section>']
        week = any(letter != "." for letter in kept.get("hours") or "")
        if week:
            body.append(f'<h2>{t["week"]}</h2><p>{self._week(kept, n, now, lang)}</p>{self._hours(kept["hours"], now, lang, tz)}')
        body.append(f'<dl class="pg-figures"><div><dt>{t["days7"]}</dt><dd>{percent(up7, lang)}</dd></div>'
                    f'<div><dt>{t["days30"]}</dt><dd>{percent(up30, lang)}</dd></div>'
                    f'<div><dt>{t["relays"]}</dt><dd>{number(n["relays_24h"], lang) if n.get("relays_24h") is not None else "—"}</dd></div></dl>')
        if not measured and not week:
            body.append(f'<p class="pg-help">{t["rare"]}</p>')
        owned = self.repeaters is not None and n.get("type") in ("repeater", "room")
        if owned:
            body.append(DESCRIBED.decode())
        if days := kept.get("days"):
            known = sum(share is not None for share in days)
            partial = f'<p>{t["measured"].format(known, len(days))}</p>' if 0 < known < len(days) else ""
            body.append(f'<h2>{t["history"]}</h2>{partial}{self._bars(days, now, lang, tz)}'
                        f'<p class="rl-scale"><span>{t["ago30"]}</span><span>{t["today"]}</span></p>'
                        + (f'<ul class="rl-legend"><li><i class="rl-gap is-day"></i>{t["nodata"].capitalize()}</li></ul>' if known < len(days) else ""))
        outages = self._outages(kept.get("incidents") or [], n, now, lang, tz) if measured else ""
        if outages or kept and measured:       # without measurements, no list says nothing
            body.append(f'<h2>{t["outages"]}</h2>{outages or "<p>" + t["none"] + "</p>"}')
        page, image = f"{self.origin}{RELAY[lang]}/{pk}", f"{self.origin}{BADGE}/{pk}.svg" + ("" if lang == "fr" else f"?lang={lang}")
        code = f'<a href="{page}"><img src="{image}" alt="{esc(n["name"])}"></a>'
        if owned:
            body.append(f'<p class="rl-mine"><a href="{CLAIM[lang]}#key={pk}">{t["mine"]}</a></p>')
        body.append(f'<details class="pg-fold rl-badge"><summary>{t["badge"]}</summary><p><img src="{BADGE}/{pk}.svg?lang={lang}" alt="{esc(n["name"])}: {words}"></p>'
                    f'<pre>{html.escape(code)}</pre></details>')
        body.append(f'<p class="pg-help">{t["note"].format(self._time(now, lang, tz))}</p>')
        feed = self._feed_url(n.get("area"), lang)
        return self._shell(lang, text(n["name"]), " · ".join(described), "".join(body), {code: f"{RELAY[code]}/{pk}" for code in RELAY}, feed,
                           '<meta name="robots" content="noindex">', f"{pk}.png")

    @staticmethod
    def _here(n, lang) -> str:
        """Where it is: its mark on the brand's yellow, as the dashboard shows the chosen repeater."""
        if not located([n]):
            return ""
        x, y = place(n["lat"], n["lon"])
        return chart(T[lang]["here"], f'<g class="rl-here" transform="translate({x:.0f} {y:.0f})"><circle r="46"/><g>{SHAPES[state_of(n)[1]]}</g></g>', "is-small")

    @staticmethod
    def _week(kept, n, now, lang) -> str:
        """The seven days in one or two plain sentences."""
        t, up7, known = T[lang], kept.get("up7"), kept.get("known7_h", 168)
        if not n.get("measurable", True):
            return t["rare"]
        # a tenth of the week unmeasured is worth saying
        said = [t["avail" if known >= 151 else "partly"].format(percent(up7, lang), round(known))] if up7 is not None else []
        week = [i for i in kept.get("incidents") or [] if (i["end"] or now) > now - 7 * 86400 and (i["end"] is not None or declared(n))]
        lengths = [(i["end"] or now) - (i.get("last") or i["start"]) for i in week]
        if not week:
            said.append(t["w0"])
        else:
            longest = lasted(max(lengths), lang)
            said.append(t["w1"].format(longest) if len(week) == 1 else t["wn"].format(len(week), longest))
            if week[-1]["end"] is None:
                said.append(t["wopen" if len(week) == 1 else "wlast"])
        return " ".join(said)

    @staticmethod
    def _hours(hours, now, lang, tz) -> str:
        """Seven days hour by hour, a row a day as on the dashboard: the lower and the redder, the worse; a gap where nothing was measured."""
        t, names, rows = T[lang], {letter: status for status, letter in HI.CODES.items()}, {}
        first = int(now // 3600) - len(hours) + 1
        for k, letter in enumerate(hours):
            at = dt.datetime.fromtimestamp((first + k) * 3600, tz)
            # shortcut: on the night clocks go back two hours share a column and the later one covers the other
            rows.setdefault(at.date(), ["."] * 24)[at.hour] = letter
        out = []
        for day, cells in list(rows.items())[-7:]:
            bars, counts, start = [], {}, 0
            for hour in range(1, 25):
                if hour < 24 and cells[hour] == cells[start]:
                    continue
                if status := names.get(cells[start]):
                    counts[status] = counts.get(status, 0) + hour - start
                    height = {"up": 20, "uncertain": 15, "likely-down": 10, "down": 6}.get(status, 3)
                    bars.append(f'<path class="rl-{STATES[status][0]}" d="M{start} {20 - height}H{hour}V20H{start}Z"/>')
                start = hour
            name = f"{WEEKDAYS[lang].split()[day.weekday()]} {day.day}"
            label = t["bar"].format(name, ", ".join(f'{STATES[k][2][lang]} {t["hours"].format(v)}' for k, v in counts.items()) or t["unknown"])
            out.append(f'<li><span aria-hidden="true">{name}</span><svg viewBox="0 0 24 20" preserveAspectRatio="none" role="img" aria-label="{label}">'
                       f'<title>{label}</title>{"".join(bars)}</svg></li>')
        seen = [status for status, letter in HI.CODES.items() if letter in hours]
        legend = "".join(f'<li>{mark(status)}{STATES[status][2][lang]}</li>' for status in seen) + (f'<li><i class="rl-gap"></i>{t["unknown"]}</li>' if "." in hours else "")
        return (f'<ol class="rl-hours">{"".join(out)}</ol><p class="rl-clock" aria-hidden="true"><span>0 {t["hours"].format("").strip()}</span><span>6</span><span>12</span><span>18</span><span>24</span></p>'
                f'<ul class="rl-legend">{legend}</ul>')

    @staticmethod
    def _bars(days, now, lang, tz) -> str:
        t, today, out = T[lang], dt.datetime.fromtimestamp(now, tz).date(), []
        for k, share in enumerate(days):
            day = today - dt.timedelta(days=len(days) - 1 - k)
            label = t["bar"].format(f"{day.day} {MONTHS[lang].split()[day.month - 1]}", t["nodata"] if share is None else percent(share, lang))
            kind = "is-none" if share is None else "is-low" if share < 0.5 else "is-some" if share < 0.95 else "is-full"
            height = 6 if share is None else 6 + 34 * share
            out.append(f'<rect class="{kind}" x="{k * 10 + 1}" y="{40 - height:.0f}" width="8" height="{height:.0f}"><title>{label}</title></rect>')
        return f'<svg class="rl-bars" viewBox="0 0 {len(days) * 10} 40" preserveAspectRatio="none" role="img" aria-label="{t["history"]}">{"".join(out)}</svg>'

    def _outages(self, incidents, n, now, lang, tz) -> str:
        t, rows = T[lang], []
        for i in reversed(incidents[-OUTAGES:]):
            began = i.get("last") or i["start"]       # an older version's history has no last
            opened = i["end"] is None
            if opened and not declared(n):       # retired: gone, not failing
                continue
            rows.append(f'<tr><td>{self._time(began, lang, tz)}</td><td>{t["open"] if opened else self._time(i["end"], lang, tz)}</td>'
                        f'<td class="is-number">{lasted((now if opened else i["end"]) - began, lang)}</td></tr>')
        if not rows:
            return ""
        return (f'<div class="pg-scroll"><table class="pg-table"><thead><tr><th scope="col">{t["began"]}</th><th scope="col">{t["ended"]}</th>'
                f'<th scope="col" class="is-number">{t["length"]}</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')

    # --------------------------------------------------------------- the network
    def status(self, report, lang) -> bytes:
        t, tz, s = T[lang], self.tz(report), report["summary"]
        now = report["meta"]["generated"]
        level = LEVELS[verdict(report)]
        state, words, worst = level[0], level[1][lang], sorted(important_out(report), key=lambda n: -n["importance"])
        items = {x["pk"]: x for x in (report.get("incidents") or {"items": ()})["items"] if x["end"] is None}
        well, unsure, out = followed(report)
        # a report published by an older version stays up until the first analysis of this one
        up, all_ = (s["repeaters_followed_up"], s["repeaters_followed"]) if "repeaters_followed_up" in s else (s["repeaters_up"], s["repeaters_in_service"])
        ratio, doubt = f"{number(up, lang)} / {number(all_, lang)}", max(0, all_ - up - len(out))       # so that the three add up
        score, built = (((report.get("score") or {}).get(part) or {}).get("value") for part in ("now", "build"))
        score, built = (v if v is None else int(v + 0.5) for v in (score, built))       # 42.5 is 43, as the dashboard rounds it
        region = report["meta"]["region"]
        place_name = region.get("name_" + lang) or region["name"]
        dots = "".join("M{:.0f} {:.0f}h0".format(*place(n["lat"], n["lon"])) for n in located(well))
        marks = "".join(map(pin, [*located(unsure), *reversed(located(out))]))      # the latest outage on top
        lead = "" if not worst else "<p><b>" + (t["worst1"] if len(worst) == 1 else t["worst"].format(len(worst))) + "</b></p>"
        probable = sum(n["status"] != "down" for n in out)
        said = [*([t["likely1" if probable == 1 else "likely"].format(len(out), probable)] if probable and len(out) > 1 else []), *([t["unsure"]] if doubt else []), *([t["rarely"].format(number(rare, lang))] if (rare := s.get("repeaters_rarely_heard")) else []),
                *([t["scores"]] if score is not None and built is not None else [])]
        figure = lambda label, value, state="": f'<div><dt>{mark(state) if state else ""}{label}</dt><dd>{value}</dd></div>'
        body = [f'<div class="rl-net"><div><p class="rl-kind">{esc(place_name)}</p><h1 class="page-title">{t["network"]}</h1>'
                f'<section class="rl-now"><p class="rl-state">{mark(state)}{words}</p>{lead}<p>{t["asof"].format(self._time(now, lang, tz))}</p>'
                f'<p class="pg-actions"><a class="pg-btn is-primary" href="{HOME[lang]}">{t["map"]}</a></p></section>',
                f'<dl class="pg-figures">{figure(t["followed"], ratio, "up")}{figure(t["outs"], len(out), "down")}'
                f'{figure(t["doubt"], doubt, "uncertain")}{figure(t["now"], "—" if score is None else f"{score} / 100")}{figure(t["built"], f"{built} / 100") if built is not None else ""}</dl>'
                f'<p class="pg-help">{" ".join(said)}</p></div>',
                # names off the air stay out of the excerpts of search engines, here and in the list
                '<div data-nosnippet>' + chart(t["chart"].format(up, len(out), doubt), f'<path class="rl-dots" d="{dots}"/>{marks}') + "</div>",
                '</div><div class="rl-net">']
        body.append(f'<section data-nosnippet><h2>{t["openlist"]}</h2>')
        key = {n["pk"] for n in worst}      # what the first sentence counts comes first, all of it, and says so
        others = [n for n in out if n["pk"] not in key]
        rest = others[:max(0, LISTED - len(worst))]
        for title, group in (("key", worst), ("others", rest)):
            if group:
                body.append((f'<h3>{t[title]}</h3>' if worst else "") + '<ul class="rl-list">' + "".join(self._out(n, items.get(n["pk"]), now, lang, tz) for n in group) + "</ul>")
        if not out:
            body.append(f'<p>{t["opennone"]}</p>')
        if len(others) > len(rest):
            body.append(f'<p><a href="{HOME[lang]}#incidents">{t["more"].format(len(others) - len(rest))}</a></p>')
        body.append("</section>")
        rows, covered = [], {code: ((area.get("pillars") or {}).get("coverage") or {}).get("value") for code, area in (report.get("areas") or {}).items()}
        for code in [*leaves("be"), None]:         # None: so that the table adds up to the figures above
            up_, unsure_, out_ = (sum((n.get("area") or None) == code for n in group) for group in (well, unsure, out))
            if (total := up_ + unsure_ + out_) or covered.get(code) is not None:      # a province without a repeater says so
                rows.append(f'<tr><td>{esc(area_name(code, lang) or t["nowhere"])}</td><td class="is-number">{f"{up_} / {total}" if total else 0}</td><td class="is-number">{f"<b>{out_}</b>" if out_ else 0}</td><td class="is-number">{unsure_}</td>'
                            f'<td class="is-number">{percent(None if (people := covered.get(code)) is None else people / 100, lang)}</td></tr>')
        if rows:
            body.append(f'<section><h2>{t["provinces"]}</h2><div class="pg-scroll"><table class="pg-table"><thead><tr><th scope="col">{t["province"]}</th>'
                        f'<th scope="col" class="is-number">{t["up"]}</th><th scope="col" class="is-number">{t["outs"]}</th><th scope="col" class="is-number">{t["doubt"]}</th>'
                        f'<th scope="col" class="is-number">{t["people"]}</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div><p class="pg-help">{t["peoplenote"]}</p></section>')
        body.append("</div>")
        feed = self._feed_url(None, lang)
        body.append(f'<p class="rl-feed"><a href="{html.escape(feed)}">{t["feed"]}</a></p>'
                    f'<p class="pg-help">{t["note"].format(self._time(now, lang, tz))}</p>')
        described = t["excerpt"].format(words, number(up, lang), number(all_, lang), len(out))
        return self._shell(lang, f'{t["network"]} · {place_name}', described, "".join(body), STATUS, feed)

    def _out(self, n, item, now, lang, tz) -> str:
        """One line of the outages under way. An unknown cause is worth saying on the repeater's own page, not on every line."""
        t, began, where = T[lang], silent_from(n, now), area_name(n.get("area"), lang)
        said = "" if item is None else self._cut(item, lang) if item["cause"]["code"] == "unknown" else self._why(item, lang, False)
        return (f'<li>{mark(n["status"])}<div><a href="{RELAY[lang]}/{n["pk"]}">{esc(n["name"])}</a>{" · " + esc(where) if where else ""}</div><b>{lasted(now - began, lang)}</b>'
                f'<p>{t["silent"].format(self._time(began, lang, tz))}.{f"<br>{esc(said)}" if said else ""}</p></li>')

    # --------------------------------------------------------- the social preview
    @staticmethod
    def picture(report, n, lang) -> bytes:
        """The network, or one repeater on it: only what the page itself says."""
        t, s = T[lang], report["summary"]
        dots = [(x["lat"], x["lon"], *state_of(x)[:2], declared(x)) for x in located(sum(followed(report), []))]
        if n is None:
            state, words = LEVELS[verdict(report)]
            colour, shape, _words = STATES[state]
            up, all_ = s.get("repeaters_followed_up", s.get("repeaters_up")), s.get("repeaters_followed", s.get("repeaters_in_service"))
            return draw(dots, t["network"], (colour, shape), words[lang],
                        f'{number(up, lang)} / {number(all_, lang)} {t["followed"][0].lower()}{t["followed"][1:]}')
        colour, shape, words = state_of(n)
        up7 = n.get("up7") if n.get("measurable") else None
        return draw(dots, n["name"], (colour, shape), words[lang], t["avail"].format(percent(up7, lang)).rstrip(".") if up7 is not None else "",      # two lines at most
                    (n["lat"], n["lon"]) if n.get("lat") is not None and n.get("lon") is not None else None)

    # ----------------------------------------------------------------- the badge
    def badge(self, n, lang) -> bytes:
        colour, _shape, words = state_of(n)
        name, state = text(n["name"])[:32], words[lang]
        up7 = n.get("up7") if n.get("measurable") else None
        if n["status"] == "up" and up7 is not None:
            state += f" · {percent(up7, lang)}"
        # Verdana 11 px, as badges are: 6.6 px a character on average, forced to fit by textLength
        width = lambda s: round(6.6 * len(s))
        a, b = width(name) + 14, width(state) + 14
        label = esc(f"{name}: {state}")
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{a + b}" height="20" role="img" aria-label="{label}"><title>{label}</title>'
                f'<clipPath id="r"><rect width="{a + b}" height="20" rx="3"/></clipPath><g clip-path="url(#r)">'
                f'<rect width="{a}" height="20" fill="#000"/><rect x="{a}" width="{b}" height="20" fill="{BADGE_COLOURS[colour]}"/></g>'
                f'<g fill="#fff" font-family="Verdana,DejaVu Sans,sans-serif" font-size="11">'
                f'<text x="7" y="14" textLength="{a - 14}" lengthAdjust="spacingAndGlyphs">{esc(name)}</text>'
                f'<text x="{a + 7}" y="14" textLength="{b - 14}" lengthAdjust="spacingAndGlyphs">{esc(state)}</text></g></svg>').encode("utf-8")

    # ------------------------------------------------------------------ the feed
    def _feed_url(self, area, lang) -> str:
        return f"{self.origin}{FEED}?" + (f"area={area}&" if area else "") + f"lang={lang}"

    def feed(self, report, area, lang) -> bytes:
        """Atom: the outages of the week that matter (a quarter of the repeaters by importance, or one
        that cut others off), and the groups that fell together. An outage keeps its entry when it ends."""
        t, tz, nodes = T[lang], self.tz(report), {n["pk"]: n for n in report["nodes"]}
        weights = sorted(n["importance"] for n in nodes.values() if n["region"] and n["status"] != "retired")
        key = weights[(len(weights) - 1) * 3 // 4] if weights else 0.0
        inside = {area, *leaves(area)} if area else None
        section, now = report.get("incidents") or {}, report["meta"]["generated"]
        entries = []
        for x in section.get("items", ()):
            n = nodes.get(x["pk"])
            if n is None or not n.get("measurable") or inside and x["area"] not in inside:
                continue
            if x["importance"] < key and not x["impact"].get("n_cut"):
                continue
            began = x["last"] or x["start"]
            if x["end"] is None:
                title, body = t["e_open"].format(n["name"], when(began, lang, tz)), self._why(x, lang)
            else:
                length = lasted(x["end"] - began, lang)
                title = t["e_end"].format(n["name"], length)
                body = t["back"].format(when(x["end"], lang, tz), length) + " " + self._why(x, lang, False)
            # keyed on when it was declared: the last sign of life loses precision once a new one replaces it
            entries.append((x["end"] or x["start"], x["start"], f"outage:{x['pk']}:{x['start']}", f"{RELAY[lang]}/{x['pk']}", title, body, x["area"]))
        for g in section.get("groups", ()):
            if inside and g["area"] not in inside:
                continue
            names = ", ".join(nodes[pk]["name"] for pk in g["nodes"] if pk in nodes)
            entries.append((g["to"], g["from"], f"group:{g['area']}:{g['from']}", STATUS[lang], t["together"].format(len(g["nodes"]), area_name(g["area"], lang)),
                            t["togethertext"].format(names, when(g["from"], lang, tz), when(g["to"], lang, tz)), g["area"]))
        entries.sort(key=lambda e: (-e[0], e[2]))
        stamp = lambda ts: dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        ET.register_namespace("", ATOM)
        root = ET.Element(f"{{{ATOM}}}feed", {"{http://www.w3.org/XML/1998/namespace}lang": lang})

        def add(parent, name, value=None, **attributes):
            child = ET.SubElement(parent, f"{{{ATOM}}}{name}", attributes)
            child.text = None if value is None else text(value)
            return child
        tag = f"tag:{DOMAIN},2026:"
        add(root, "id", f"{tag}incidents:{area or 'be'}:{lang}")
        add(root, "title", t["feedtitle"].format(area_name(area or "be", lang)))
        add(root, "updated", stamp(entries[0][0] if entries else section.get("from", now)))
        add(add(root, "author"), "name", self.brand)
        add(root, "link", rel="self", type="application/atom+xml", href=self._feed_url(area, lang))
        add(root, "link", rel="alternate", type="text/html", href=self.origin + STATUS[lang])
        for updated, published, name, path, title, body, where in entries[:FEED_ENTRIES]:
            entry = add(root, "entry")
            add(entry, "id", tag + name)
            add(entry, "title", title)
            add(entry, "updated", stamp(updated))
            add(entry, "published", stamp(published))
            add(entry, "link", rel="alternate", type="text/html", href=self.origin + path)
            if where:
                add(entry, "category", term=where, label=area_name(where, lang))
            add(entry, "content", body, type="text")
        return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="utf-8")
