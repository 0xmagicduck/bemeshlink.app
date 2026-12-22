"""Pages to share, served by the API from the published snapshot: one per repeater, one for the whole
network, an SVG badge, and an Atom feed of the outages.

    /relais/<key>  /repeater/<key>  /relay/<key>     a repeater, in French, Dutch or English
    /statut        /toestand        /status          the network
    /badge/<key>.svg?lang=nl                         a badge for a README or a website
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
from threading import Lock

from . import history as HI
from .api import INCIDENTS_FEED as FEED
from .api import APIError
from .belgium import DOMAIN, REGIONS, leaves
from .render import CURRENT, WEB, icon_uri, legal_footer, theme_css

RELAY = {"fr": "/relais", "nl": "/repeater", "en": "/relay"}
STATUS = {"fr": "/statut", "nl": "/toestand", "en": "/status"}
HOME = {"fr": "/", "nl": "/nl", "en": "/en"}
BADGE = "/badge"
KEY = re.compile(r"[0-9a-f]{8,64}")
CONTROL = re.compile("[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]")
FEED_ENTRIES = 50
OUTAGES = 5              # on a repeater's page
LISTED = 10              # open outages on the network's page
CACHE = 512
FRESH = "public, max-age=60, must-revalidate"      # what the site's proxy sends too
ATOM = "http://www.w3.org/2005/Atom"

STATES = {        # status -> (colour, shape: the dashboard's own, frontend/src/lib/status.ts), then the words
    "up": ("good", "circle", {"fr": "En service", "nl": "In dienst", "en": "In service"}),
    "uncertain": ("warning", "diamond", {"fr": "Plus calme que d'habitude", "nl": "Stiller dan gewoonlijk", "en": "Quieter than usual"}),
    "likely-down": ("serious", "tri", {"fr": "Probablement en panne", "nl": "Waarschijnlijk uitgevallen", "en": "Probably down"}),
    "down": ("critical", "cross", {"fr": "En panne", "nl": "Uitgevallen", "en": "Down"}),
    "idle": ("idle", "ring", {"fr": "Annonces seules", "nl": "Alleen aankondigingen", "en": "Adverts only"}),
    "retired": ("retired", "small", {"fr": "Plus entendu", "nl": "Niet meer gehoord", "en": "No longer heard"}),
}
SHAPES = {"circle": '<circle cx="8" cy="8" r="5.2" fill="currentColor"/>',
          "diamond": '<path d="M8 2.6 13.4 8 8 13.4 2.6 8Z" fill="none" stroke="currentColor" stroke-width="1.9"/>',
          "tri": '<path d="M2 3.6h12L8 13.8Z" fill="currentColor"/>',
          "cross": '<path d="M3.8 3.8l8.4 8.4m0-8.4-8.4 8.4" stroke="currentColor" stroke-width="2.8" stroke-linecap="square"/>',
          "ring": '<circle cx="8" cy="8" r="4.4" fill="none" stroke="currentColor" stroke-width="1.6"/>',
          "small": '<circle cx="8" cy="8" r="2.6" fill="currentColor"/>'}
# theme.css in light; the amber is its ink, dark enough under white text
BADGE_COLOURS = {"good": "#006b4f", "warning": "#785600", "serious": "#ad4208", "critical": "#980020", "idle": "#3d464c", "retired": "#66717a"}
LEVELS = {"ok": ("up", {"fr": "Le réseau fonctionne bien", "nl": "Het netwerk werkt goed", "en": "The network is working well"}),
          "warn": ("uncertain", {"fr": "Le réseau fonctionne, avec quelques problèmes", "nl": "Het netwerk werkt, met enkele problemen",
                                 "en": "The network is working, with some problems"}),
          "bad": ("down", {"fr": "Le réseau est fortement perturbé", "nl": "Het netwerk is zwaar verstoord", "en": "The network is badly disrupted"})}

CAUSES = {      # what was seen, never more: {n}, {of}, {days} come from the evidence
    "observer": {"fr": "L'observateur qui l'entendait s'est tu au même moment : le répéteur fonctionne peut-être toujours.",
                 "nl": "De observer die hem hoorde, viel op hetzelfde moment stil: misschien werkt de repeater nog.",
                 "en": "The observer that heard it went silent at the same moment: the repeater may still be working."},
    "radio_settings": {"fr": "Il annonce un autre réglage radio que celui du réseau.", "nl": "Hij meldt een andere radio-instelling dan die van het netwerk.",
                       "en": "It reports another radio setting than the network's."},
    "restart": {"fr": "Il est revenu avec son horloge remise à zéro : il a redémarré.", "nl": "Hij kwam terug met een teruggezette klok: hij is herstart.",
                "en": "It came back with its clock reset: it restarted."},
    "neighbours": {"fr": "{n} de ses {of} voisins connus étaient muets au même moment : il est peut-être seulement hors de portée d'écoute.",
                   "nl": "{n} van zijn {of} bekende buren waren op hetzelfde moment stil: misschien wordt hij alleen niet meer gehoord.",
                   "en": "{n} of its {of} known neighbours were silent at the same moment: it may only be out of earshot."},
    "neighbour": {"fr": "Son seul voisin connu était muet au même moment : il est peut-être seulement hors de portée d'écoute.",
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
    "check_observer": {"fr": "Vérifiez d'abord l'alimentation et la connexion de l'observateur.", "nl": "Controleer eerst de voeding en de verbinding van de observer.",
                       "en": "Check the observer's power and connection first."},
    "check_radio": {"fr": "Comparez sa fréquence et son profil radio à ceux du réseau.", "nl": "Vergelijk zijn frequentie en radioprofiel met die van het netwerk.",
                    "en": "Compare its frequency and radio profile with the network's."},
    "check_power": {"fr": "Vérifiez l'alimentation, puis réglez l'horloge.", "nl": "Controleer de voeding en stel daarna de klok in.",
                    "en": "Check its power supply, then set its clock."},
    "check_neighbours": {"fr": "Regardez d'abord ses voisins.", "nl": "Bekijk eerst zijn buren.", "en": "Look at its neighbours first."},
    "check_battery": {"fr": "Vérifiez la batterie et le panneau solaire, s'il en a un.", "nl": "Controleer de batterij en het zonnepaneel, als hij er een heeft.",
                      "en": "Check the battery, and the solar panel if it has one."},
    "lower_traffic": {"fr": "Limitez les messages qu'il relaie : set flood.max.unscoped 4, et une portée régionale.",
                      "nl": "Beperk wat hij doorstuurt: set flood.max.unscoped 4, en een regionale scope.",
                      "en": "Limit what it relays: set flood.max.unscoped 4, and a region scope."},
    "check_power_antenna": {"fr": "Vérifiez l'alimentation et l'antenne, puis redémarrez-le.", "nl": "Controleer de voeding en de antenne en herstart hem.",
                            "en": "Check its power and antenna, then restart it."},
}
T = {
    "fr": {"relay": "Répéteur MeshCore", "network": "État du réseau", "silent": "Silencieux depuis {}", "heard": "Dernier signe de vie : {}",
           "days7": "Disponible sur 7 jours", "days30": "Disponible sur 30 jours", "relays": "Relais vus en 24 h", "rare": "Entendu trop rarement pour mesurer ses pannes.",
           "history": "Les 30 derniers jours", "ago30": "il y a 30 jours", "today": "aujourd'hui", "bar": "{} : {}", "nodata": "pas assez de mesures",
           "outages": "Dernières pannes", "none": "Aucune panne de plus de 30 minutes en 30 jours.", "began": "Silencieux depuis", "ended": "Entendu à nouveau", "length": "Durée", "open": "en cours",
           "why": "Que s'est-il passé ?", "cut": "Sans lui, {} répéteurs n'ont plus de chemin connu vers le réseau.", "cut1": "Sans lui, un répéteur n'a plus de chemin connu vers le réseau.",
           "sheet": "Ouvrir la fiche complète", "map": "Ouvrir la carte du réseau", "badge": "Afficher son état sur votre site", "feed": "Flux Atom des pannes",
           "note": "Calculé le {} à partir des paquets que les observateurs ont entendus. Un répéteur que personne n'écoute paraît silencieux.",
           "share7": "{} sur 7 jours", "followed": "Répéteurs suivis en service", "openn": "En panne ou silencieux", "now": "État du jour", "provinces": "Par province", "province": "Province", "up": "En service", "outs": "En panne",
           "openlist": "Pannes en cours", "opennone": "Aucun répéteur suivi n'est en panne.", "back": "Entendu à nouveau {}, après {} de silence.",
           "feedtitle": "Pannes du réseau MeshCore · {}", "e_open": "{} : silencieux depuis {}", "e_end": "{} : de retour après {} de silence", "together": "{} répéteurs se sont tus dans la même heure · {}",
           "togethertext": "{} se sont tus entre {} et {}. Un tel groupe arrive rarement par hasard : cherchez ce qu'ils ont en commun, comme l'alimentation ou un observateur.",
           "more": "Et {} de plus sur le tableau de bord."},
    "nl": {"relay": "MeshCore-repeater", "network": "Toestand van het netwerk", "silent": "Stil sinds {}", "heard": "Laatste teken van leven: {}",
           "days7": "Beschikbaar over 7 dagen", "days30": "Beschikbaar over 30 dagen", "relays": "Doorgestuurd in 24 u", "rare": "Te zelden gehoord om zijn storingen te meten.",
           "history": "De laatste 30 dagen", "ago30": "30 dagen geleden", "today": "vandaag", "bar": "{}: {}", "nodata": "te weinig metingen",
           "outages": "Laatste storingen", "none": "Geen storing van meer dan 30 minuten in 30 dagen.", "began": "Stil sinds", "ended": "Opnieuw gehoord", "length": "Duur", "open": "bezig",
           "why": "Wat is er gebeurd?", "cut": "Zonder hem hebben {} repeaters geen bekend pad naar het netwerk meer.", "cut1": "Zonder hem heeft één repeater geen bekend pad naar het netwerk meer.",
           "sheet": "De volledige fiche openen", "map": "De netwerkkaart openen", "badge": "Zijn toestand op je site tonen", "feed": "Atom-feed van de storingen",
           "note": "Berekend op {} uit de pakketten die de observers hoorden. Een repeater waar niemand naar luistert, lijkt stil.",
           "share7": "{} over 7 dagen", "followed": "Gevolgde repeaters in dienst", "openn": "Uitgevallen of stil", "now": "Toestand vandaag", "provinces": "Per provincie", "province": "Provincie", "up": "In dienst", "outs": "Uitgevallen",
           "openlist": "Lopende storingen", "opennone": "Geen enkele gevolgde repeater is uitgevallen.", "back": "Opnieuw gehoord {}, na {} stilte.",
           "feedtitle": "Storingen in het MeshCore-netwerk · {}", "e_open": "{}: stil sinds {}", "e_end": "{}: terug na {} stilte", "together": "{} repeaters vielen binnen hetzelfde uur stil · {}",
           "togethertext": "{} vielen stil tussen {} en {}. Zo'n groep is zelden toeval: zoek wat ze gemeen hebben, zoals de voeding of een observer.",
           "more": "En nog {} op het dashboard."},
    "en": {"relay": "MeshCore repeater", "network": "Network status", "silent": "Silent since {}", "heard": "Last sign of life: {}",
           "days7": "Available over 7 days", "days30": "Available over 30 days", "relays": "Relays seen in 24 h", "rare": "Heard too rarely to measure its outages.",
           "history": "The last 30 days", "ago30": "30 days ago", "today": "today", "bar": "{}: {}", "nodata": "not enough measurements",
           "outages": "Latest outages", "none": "No outage of more than 30 minutes in 30 days.", "began": "Silent since", "ended": "Heard again", "length": "Length", "open": "still out",
           "why": "What happened?", "cut": "Without it, {} repeaters have no known path to the network left.", "cut1": "Without it, one repeater has no known path to the network left.",
           "sheet": "Open the full sheet", "map": "Open the network map", "badge": "Show its state on your site", "feed": "Atom feed of outages",
           "note": "Computed on {} from the packets the observers heard. A repeater nobody listens to looks silent.",
           "share7": "{} over 7 days", "followed": "Followed repeaters in service", "openn": "Down or silent", "now": "State today", "provinces": "By province", "province": "Province", "up": "In service", "outs": "Down",
           "openlist": "Outages under way", "opennone": "No followed repeater is down.", "back": "Heard again {}, after {} of silence.",
           "feedtitle": "MeshCore network outages · {}", "e_open": "{}: silent since {}", "e_end": "{}: back after {} of silence", "together": "{} repeaters went silent within the same hour · {}",
           "togethertext": "{} went silent between {} and {}. Chance rarely makes such a group: look for what they share, such as a power supply or an observer.",
           "more": "And {} more on the dashboard."},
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


def mark(state) -> str:
    colour, shape, _words = STATES[state]
    return f'<svg class="rl-mark rl-{colour}" viewBox="0 0 16 16" aria-hidden="true">{SHAPES[shape]}</svg>'


def area_name(code, lang) -> str:
    return REGIONS[code][lang] if code in REGIONS else ""


def cause_text(cause, lang) -> str:
    e = cause.get("evidence") or {}
    n = round(e["duty_1h"] * 100) if "duty_1h" in e else e.get("nights", e.get("n"))
    code = "neighbour" if cause["code"] == "neighbours" and e["of"] == 1 else cause["code"]
    return CAUSES[code][lang].format(n=n, of=e.get("of"), days=e.get("days"))


class Pages:
    def __init__(self, snapshot, origin, brand="BeMeshLink"):
        self.snapshot, self.origin, self.brand = snapshot, (origin or "").rstrip("/"), brand
        self._lock, self._of, self._cache = Lock(), None, {}

    @staticmethod
    def is_route(path) -> bool:
        head = "/" + path.lstrip("/").split("/", 1)[0]
        return path == FEED or path in STATUS.values() or path != head and head in (*RELAY.values(), BADGE)

    def respond(self, path, params) -> tuple[bytes, str]:
        """(body, content type), or an APIError. Kept until the snapshot changes."""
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
            if "/" + head == BADGE and not name.endswith(".svg"):
                raise APIError(404, "Unknown endpoint")
            target = self.find(report, name.removesuffix(".svg") if "/" + head == BADGE else name)
        # one copy per repeater, whatever the length and case of the key asked for: nobody can fill the cache with aliases
        key = ("/" + head, target["pk"], params.get("lang", "fr")) if target else (path, *sorted(params.items()))
        with self._lock:
            if self._of is not report:
                self._of, self._cache = report, {}
            if key in self._cache:
                return self._cache[key]
        out = self._render(report, path, params, target)
        with self._lock:
            if self._of is report and len(self._cache) < CACHE:
                self._cache[key] = out
        return out

    def _render(self, report, path, params, target):
        page = "text/html; charset=utf-8"
        if path == FEED:
            return self.feed(report, params.get("area"), params.get("lang", "fr")), "application/atom+xml; charset=utf-8"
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

    def _shell(self, lang, title, description, body, routes, feed, extra=""):
        """The page, in the shell of the privacy page; ``routes``: {language: path of this page}."""
        address = self.origin + routes[lang]
        links = (f'<link rel="canonical" href="{address}">'
                 + "".join(f'<link rel="alternate" hreflang="{code}" href="{self.origin}{path}">' for code, path in routes.items())
                 + f'<link rel="alternate" type="application/atom+xml" title="{esc(T[lang]["feed"])}" href="{html.escape(feed)}">'
                 + f'<meta name="description" content="{esc(description)}">'
                 + "".join(f'<meta property="og:{key}" content="{esc(value)}">' for key, value in (
                     ("type", "website"), ("site_name", self.brand), ("title", title), ("description", description), ("url", address),
                     ("image", f"{self.origin}/app-512.png"), ("locale", {"fr": "fr_BE", "nl": "nl_BE", "en": "en_GB"}[lang])))
                 + '<meta name="twitter:card" content="summary">' + extra)
        assets = {
            "__LANG__": lang, "__TITLE__": esc(f"{title} · {self.brand}"), "__LINKS__": links, "__BRAND__": esc(self.brand),
            "__ICON__": icon_uri(), "__DASHBOARD__": HOME[lang],
            "__LANGUAGES__": "".join(f'<a href="{path}" hreflang="{code}" lang="{code}"{CURRENT if code == lang else ""}>{code.upper()}</a>'
                                     for code, path in routes.items()),
            "__THEME_CSS__": theme_css(font=False),       # 100 KB lighter: a page opened from a chat, often on a phone
            "__THEME_JS__": (WEB / "theme.js").read_text(encoding="utf-8"),
            "__CSS__": (WEB / "privacy.css").read_text(encoding="utf-8") + (WEB / "relay.css").read_text(encoding="utf-8"),
            "__CONTENT__": f'<div class="rl-main">{body}</div>',
            # the pages sit one level down: the shared footer's links are relative to the root
            "__LEGAL__": legal_footer(lang).replace('href="', 'href="/'),
        }
        template = (WEB / "privacy.html").read_text(encoding="utf-8")
        return re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), template).encode("utf-8")

    def _why(self, item, lang, opened=True) -> str:
        t, cut = T[lang], item["impact"].get("n_cut", 0)
        parts = [t["cut1"] if cut == 1 else t["cut"].format(cut)] if cut else []
        return " ".join([*parts, cause_text(item["cause"], lang), *([CHECKS[item["action"]][lang]] if opened else [])])

    def _time(self, ts, lang, tz) -> str:
        stamp = dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return f'<time datetime="{stamp}">{when(ts, lang, tz)}</time>'

    # ---------------------------------------------------------------- a repeater
    def relay(self, report, n, lang) -> bytes:
        t, tz, pk = T[lang], self.tz(report), n["pk"]
        kept, now = self.history(pk), report["meta"]["generated"]
        words = STATES[n["status"]][2][lang]
        up7, up30 = kept.get("up7"), kept.get("up30")
        failing, last = n["status"] in HI.UNAVAILABLE, n.get("silent_since")
        described = [words, *([t["silent"].format(when(last, lang, tz))] if failing and last else []),
                     *([t["share7"].format(percent(up7, lang))] if up7 is not None and n.get("measurable") else [])]
        area = area_name(n.get("area"), lang)
        body = [f'<h1 class="page-title">{esc(n["name"])}</h1><p class="pv-date">{t["relay"]}{" · " + esc(area) if area else ""}</p>'
                f'<p class="rl-state">{mark(n["status"])}{words}</p>']
        if last:
            body.append(f'<p>{t["silent" if failing else "heard"].format(self._time(last, lang, tz))}</p>')
        item = next((x for x in (report.get("incidents") or {}).get("items", ()) if x["pk"] == pk and x["end"] is None), None)
        if item:
            body.append(f'<h2>{t["why"]}</h2><p>{esc(self._why(item, lang))}</p>')
        body.append(f'<dl class="rl-figures"><div><dt>{t["days7"]}</dt><dd>{percent(up7, lang)}</dd></div>'
                    f'<div><dt>{t["days30"]}</dt><dd>{percent(up30, lang)}</dd></div>'
                    f'<div><dt>{t["relays"]}</dt><dd>{number(n.get("relays_24h") or 0, lang)}</dd></div></dl>')
        if not n.get("measurable", True):
            body.append(f'<p class="rl-note">{t["rare"]}</p>')
        if days := kept.get("days"):
            body.append(f'<h2>{t["history"]}</h2>{self._bars(days, now, lang, tz)}'
                        f'<p class="rl-scale"><span>{t["ago30"]}</span><span>{t["today"]}</span></p>')
        body.append(f'<h2>{t["outages"]}</h2>{self._outages(kept.get("incidents") or [], n, now, lang, tz)}')
        body.append(f'<p><a class="rl-go" href="{HOME[lang]}#node={pk}">{t["sheet"]}</a></p>')
        page, image = f"{self.origin}{RELAY[lang]}/{pk}", f"{self.origin}{BADGE}/{pk}.svg" + ("" if lang == "fr" else f"?lang={lang}")
        code = f'<a href="{page}"><img src="{image}" alt="{esc(n["name"])}"></a>'
        body.append(f'<details><summary>{t["badge"]}</summary><p><img src="{BADGE}/{pk}.svg?lang={lang}" alt="{esc(n["name"])}: {words}"></p>'
                    f'<pre>{html.escape(code)}</pre></details>')
        body.append(f'<p class="rl-note">{t["note"].format(self._time(now, lang, tz))}</p>')
        feed = self._feed_url(n.get("area"), lang)
        return self._shell(lang, text(n["name"]), " · ".join(described), "".join(body), {code: f"{RELAY[code]}/{pk}" for code in RELAY}, feed,
                           '<meta name="robots" content="noindex">')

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
            if opened and n.get("outage_start") is None:       # retired: gone, not failing
                continue
            rows.append(f'<tr><td>{self._time(began, lang, tz)}</td><td>{t["open"] if opened else self._time(i["end"], lang, tz)}</td>'
                        f'<td class="is-number">{lasted((now if opened else i["end"]) - began, lang)}</td></tr>')
        if not rows:
            return f'<p>{t["none"]}</p>'
        return (f'<div class="rl-scroll"><table class="rl-table"><thead><tr><th scope="col">{t["began"]}</th><th scope="col">{t["ended"]}</th>'
                f'<th scope="col" class="is-number">{t["length"]}</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')

    # --------------------------------------------------------------- the network
    def status(self, report, lang) -> bytes:
        t, tz, s = T[lang], self.tz(report), report["summary"]
        nodes, now = {n["pk"]: n for n in report["nodes"]}, report["meta"]["generated"]
        state, words = LEVELS[s["level"]][0], LEVELS[s["level"]][1][lang]
        sec = report.get("incidents")
        opened = [x for x in (sec or {"items": ()})["items"] if x["end"] is None and nodes.get(x["pk"], {}).get("measurable")]
        # a report published by an older version stays up until the first analysis of this one
        up, all_ = (s["repeaters_followed_up"], s["repeaters_followed"]) if "repeaters_followed_up" in s else (s["repeaters_up"], s["repeaters_in_service"])
        followed = f"{number(up, lang)} / {number(all_, lang)}"
        score = ((report.get("score") or {}).get("now") or {}).get("value")
        region = report["meta"]["region"]
        place = region.get("name_" + lang) or region["name"]
        rows = "".join(f'<tr><td>{esc(a["name" if lang == "en" else "name_" + lang])}</td><td class="is-number">{a["up"]} / {a["in_service"]}</td></tr>'
                       for code, a in (report.get("areas") or {}).items() if len(leaves(code)) == 1 and a["in_service"])
        body = [f'<h1 class="page-title">{t["network"]}</h1><p class="pv-date">MeshCore · {esc(place)}</p><p class="rl-state">{mark(state)}{words}</p>',
                f'<dl class="rl-figures"><div><dt>{t["followed"]}</dt><dd>{followed}</dd></div><div><dt>{t["openn"]}</dt><dd>{"—" if sec is None else len(opened)}</dd></div>'
                f'<div><dt>{t["now"]}</dt><dd>{"—" if score is None else f"{round(score)} / 100"}</dd></div></dl>',
                *([f'<h2>{t["openlist"]}</h2>'] if sec is not None else [])]
        if opened:
            body.append("<ul>" + "".join(
                f'<li><a href="{RELAY[lang]}/{x["pk"]}">{esc(nodes[x["pk"]]["name"])}</a>{" · " + esc(where) if (where := area_name(x["area"], lang)) else ""}<br>'
                f'{t["silent"].format(self._time(x["last"] or x["start"], lang, tz))}. {esc(self._why(x, lang, False))}</li>' for x in opened[:LISTED]) + "</ul>")
            if len(opened) > LISTED:
                body.append(f'<p>{t["more"].format(len(opened) - LISTED)}</p>')
        elif sec is not None:
            body.append(f'<p>{t["opennone"]}</p>')
        if rows:
            body.append(f'<h2>{t["provinces"]}</h2><table class="rl-table"><thead><tr><th scope="col">{t["province"]}</th>'
                        f'<th scope="col" class="is-number">{t["up"]}</th></tr></thead><tbody>{rows}</tbody></table>')
        feed = self._feed_url(None, lang)
        body.append(f'<p><a class="rl-go" href="{HOME[lang]}">{t["map"]}</a></p><p><a href="{html.escape(feed)}">{t["feed"]}</a></p>'
                    f'<p class="rl-note">{t["note"].format(self._time(now, lang, tz))}</p>')
        described = f'{words} · {t["followed"]} : {followed}' if lang == "fr" else f'{words} · {t["followed"]}: {followed}'
        return self._shell(lang, f'{t["network"]} · {place}', described, "".join(body), STATUS, feed)

    # ----------------------------------------------------------------- the badge
    def badge(self, n, lang) -> bytes:
        colour, _shape, words = STATES[n["status"]]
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
