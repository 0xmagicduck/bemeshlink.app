"""What a model may read of a visitor's text, and what may leave in the team's name: checked by code, whatever a model says.

Pure functions. ``scrub`` takes out what no agent needs (addresses, numbers, secrets); ``question`` is what may be asked to the internet;
``notes`` tells Nora what in a reply is not in its evidence; ``plain`` makes it the text that is sent, ``aloud`` the words that are spoken;
``blocked`` has the last word on that text.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

from .. import assistant, channels, feedback, images, mynode, render, repeaters
from ..api import PUBLIC_ORIGIN
from ..assistant.insights import NUMBER, REF
from ..assistant.prompt import digest
from ..assistant.service import VIEWS
from ..assistant.tools import clean, fold, printable
from ..pages import RELAY, Pages
from ..privacy import CODE
from ..support import PAGE, REPLY
from . import AGENTS

LONG = 1800             # characters after which a reply is too long for whoever asked
DOUBTS = 12
SITE = urlsplit(PUBLIC_ORIGIN).hostname
PAGES = {"", "/firmware", "/worker-install", "/privacy", PAGE, *(home.rstrip("/") for home in render.HOMES.values()), *mynode.PAGES.values(),
         *channels.PAGES.values(), *images.PAGES, *feedback.PAGES, *repeaters.PAGES,
         *("/" + page for pages in (render.STATUS_PAGES, render.GUIDE_PAGES, render.API_PAGES, render.FLASH_PAGES, render.TROPO_PAGES, render.SOLAR_PAGES,
                                    render.PRIVACY_PAGES) for page in pages.values())}
# the other sites this one names in its own texts, those of MeshCore, of the makers of its radios and of the Belgian regulator, but for their
# forums; and three shelves of github.com, where anyone may put a file
HOSTS = (SITE, "meshcore.io", "meshcore.co.uk", "meshcore.nz", "letsmesh.net", "meshmapper.net", "observer.gessaman.com", "on8ar.eu", "radio-actief.be", "nodenet.be",
         "meshpot.be", "open-meteo.com", "openstreetmap.org", "adsb.lol", "vast.ai", "home-assistant.io", "gegevensbeschermingsautoriteit.be", "autoriteprotectiondonnees.be", "dataprotectionauthority.be",
         "heltec.org", "rakwireless.com", "lilygo.cc", "seeedstudio.com", "nordicsemi.com", "silabs.com", "bipt.be", "ibpt.be",
         "192.168.4.1")      # the reader's own radio, while it updates itself over the air (MeshCore's FAQ)
FORUM = ("forum.", "forums.", "community.", "devzone.")
SHELVES = ("github.com/0xmagicduck/", "github.com/meshcore-dev/", "github.com/oltaco/")

MAIL = re.compile(r"[^\s@<>()\[\]{}:;,\"'«»/?#]{1,64}@([^\s@<>()\[\]{}:;,\"'«»/]{1,190}\.\w{2,24})")
# as support.PERSONAL, but a date is no telephone number; the last two forms leave out what comes before the code of a country near ours
PHONE = re.compile(r"(?<!\d)(?<!\d[.,])(?<![0-9a-fA-F]{2})(?!\d\d?[/.-]\d\d?[/.-](?:19|20)\d\d)(?:(?:\+ ?|00?|\(0\) ?)\d(?:[\s./()_·•|~–-]{0,3}\d){7,12}|(?:3[1-3]|4[49]|352)\d{8,9}|32 ?4\d\d(?:[ .]?\d\d){3}|(?:\d ){8,12}\d)(?!\w)")
SPELLED = re.compile(r"(?:\b(?:zero|nul|un|deux|trois|quatre|cinq|sept|huit|neuf|een|twee|drie|vier|vijf|zes|zeven|acht|negen|one|two|three|four|five|six|seven|eight|nine)\b[\s,.-]*){7}")      # on folded text
HEX = re.compile(r"(?<![0-9a-z])[0-9a-f]{32,}(?![0-9a-z])", re.I)
GROUPS = re.compile(r"(?<![0-9a-z:-])(?:(?:[0-9a-f]{2,16}[ :\n]){3,}[0-9a-f]{2,16}|(?:[0-9a-f]{2}-){15,}[0-9a-f]{2})(?![0-9a-z:-])", re.I)        # one of these keys, as some programs show it
PRIVATE = re.compile(r"priv(?:at|[ée])|\bprv\b|secr|geheim|\bseed", re.I)
RUN = re.compile(r"(?<![\w+/-])[\w+/-]{22,}(?:={1,2}|(?![\w+/-]))", re.A)
LINKED = re.compile(r"(?<=support=)[\w-]{43}")      # of a private link
KEYLIKE = re.compile(r"(?:sk|pk|rk|gh[a-z]|xox[a-z]|github_pat)[-_][\w-]{16}|AKIA\w{16}", re.A)
# a part of the name of a firmware or of a path: words and numbers, such as com/oltaco/Adafruit_nRF52_Bootloader_OTAFIX or Heltec_v3_repeater-v1. One part
# at a time: "ab" reads in two ways, and repeated in one pattern, each part would double the time of the search
NAMED = re.compile(r"[a-z]+\d{0,5}|\d{1,6}[a-z]{0,3}|[a-z\d]{1,7}", re.I)
# after a mark, a figure or a sign is enough; after a word or a space only a figure: "is a password required?" says none
PASSWORD = re.compile(r"\b(pass(?:word|phrase|wd)?|pwd|mot de passe|mdp|wachtwoord|api[ _-]?key|cl[ée] api)(\s*[:=]\s*(?=\S*[\d!@#$%^&*?_])|\s+(?:(?:est|is|c['’]est)\s+)?(?=\S*\d))\S{4,}", re.I)

# --- addresses: what a browser, a mail program or a reader takes for one, whatever its ending, which changes every year ---

# letters and figures in another shape (full width, in a circle, of mathematics), which a browser reads as the plain ones
SHAPED = re.compile("[\u2024\u2460-\u24ff\ufe50-\uffef\U0001d400-\U0001d7ff]+")
AT = re.compile(r"(?<=\w)(?:\s*[\[({]\s*(?:@|at|arobase|apenstaartje)\s*[\])}]\s*(?=\w)| *@ *(?=(?:[\w-]+\.)+[^\W\d_]{2}))", re.I)
DOT = re.compile(r"(?<=\w)(?:\s*[\[({]\s*(?:\.|dot|point|punt)\s*[\])}]\s*(?=\w)|\s+(?:dot|point|punt)\s+(?=(?:com|org|be|eu|nl|fr|app|io|shop|xyz|online)\b))", re.I)
URL = re.compile(r"(?<![a-z0-9+.-])(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>«»\"')\]]+", re.I)
_LABEL = "[\\w\\-\u2600-\u27bf\U0001f000-\U0001faff]"
HOST = re.compile(rf"(?<![\w-])(?:(?:{_LABEL}{{1,63}}\.){{1,8}}(?:xn--[\w-]+|[^\W\d_]{{2,24}})|\d{{1,3}}(?:\.\d{{1,3}}){{3}})(?![^\W_]|[_@-]\w|\.\w)(?::\d+)?(?:/[^\s<>«»\"')\]]*)?", re.I)
LINK = re.compile(f"{URL.pattern}|{HOST.pattern}", re.I)
# the full stop of a sentence with no space behind it. Not before a usual ending: Evil.Shop is an address
GLUED = re.compile(rf"({URL.pattern})|(?<=[\w)»”])\.(?!(?:Com|Net|Org|App|Dev|Info|Shop|Store|Online|Site|Link|Cloud|Live|Top)\b)(?=[A-ZÀ-Ý][a-zà-ÿ]+(?![\w/@-]|[.:]\w))")
# what has the form of a bare address and is none: the settings of MeshCore, as its documents write them, and the names of files. Some endings of
# files are also those of addresses: for these, only names that cannot be one (nobody has a name under .py itself), or that our documents write
NAMES = {"p.ex", "notify.notify", "esptool.py", "firmware.zip", "readme.md", "home-assistant.md", "install.sh"}.union(*(
    re.findall(r"(?<![\w./@-])[a-z_]+(?:\.[a-z_]+)+(?![\w-])", (Path(assistant.__file__).with_name("meshcore") / f"{name}.md").read_text(encoding="utf-8"))
    for name in ("cli_commands", "companion_cli")))
FILE = re.compile(r"[\w.-]+\.(?:bin|hex|elf|dfu|apk|json|txt|csv|log|ini|cpp|js|css|html|ya?ml|toml)|[\w-]+\.py|[\w.-]*_[\w.-]*\.zip|[\w.-]*_[\w-]*\.(?:md|sh)", re.I)
# the links that the MeshCore app itself makes; the key of its channel Public, which everybody has
APP_LINK = re.compile(r"meshcore://(?:(?:channel|contact)/add\b|$)", re.I)
PUBLIC_KEY = re.compile(r"(?<![\w+/])(?:izOH6cXN6mrJ5e26oRXNcg==|8b3387e9c5cdea6ac9e5edbaa115cd72(?!\w))")

# an address; in English only with its number: "street level coverage" is a question about radio
STREET = re.compile(r"\b(?:rue|avenue|chauss[ée]e|boulevard|chemin|quai|dr[èe]ve|all[ée]e|impasse|venelle) |[a-z]{3}(?:straat|laan|steenweg|dreef|kaai)\b|\b\d+[a-z]?,? (?:[\w'-]+ ){1,3}(?:street|road|lane)\b", re.I)
POINT = re.compile(r"(?<![\d.,])-?\d{1,2}[.,]\d{3,}\D{1,8}\d{1,2}[.,]\d{3,}(?!\d)")
ASKED = 300             # characters of a question to the internet

NAME = re.compile(r"\b[A-Z]{2}-[A-Z0-9]{2,}-[\w-]+", re.I)
COMMAND = re.compile(r"`([^`\n]+)`|\b([sg]et (?:[a-z]+(?:\.[a-z]+)+|radio|tx|name|dutycycle|af)(?: [^\s`,;]*[^\s`,;.:)])?)")
# on folded text: a day of the calendar, which has to be written in the evidence
_YEAR = ("janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre", "januari februari maart april mei juni juli augustus september oktober november december",
         "january february march april may june july august september october november december")
_WEEK = "monday tuesday wednesday thursday friday saturday sunday"
MONTHS = {name: number for names in _YEAR for number, name in enumerate(names.split(), 1)}
DAYS = {name: day for names in ("lundi mardi mercredi jeudi vendredi samedi dimanche", "maandag dinsdag woensdag donderdag vrijdag zaterdag zondag", _WEEK)
        for name, day in zip(names.split(), _WEEK.split())}
DATE = re.compile(rf"\b(?:(\d\d?)(?:er|st|nd|rd|th)? ({'|'.join(MONTHS)})|({'|'.join(MONTHS)}) (\d\d?)|({'|'.join(DAYS)}))\b")
# on folded text, straight apostrophes: a delay, or something that no agent can do or has done
PROMISE = re.compile(
    r"\b(?:d'ici|dans les|sous) \d+|\bdemain\b|\bnous (?:allons|reviendrons)\b|\bje vais\b|\b(?:j'ai|nous avons) (?:\w+ )?(?:corrige|supprime|masque|transmis|prevenu|efface|modifie|signale|ajoute)"
    r"|\bbinnen (?:de )?\d+|\bmorgen\b|\bwe (?:zullen|gaan)\b|\bik (?:zal|ga)\b|\b(?:ik heb|we hebben) [^.!?]{0,60}(?:verwijderd|verborgen|aangepast|doorgegeven|gewist|gemeld|verbeterd)"
    r"|\bwithin \d+|\btomorrow\b|\b(?:i|we)(?: will|'ll) |\b(?:i|we)(?: have|'ve) (?:\w+ )?(?:fixed|removed|hidden|erased|changed|passed|told|reported|added|corrected)")
HIDDEN = re.compile(r"\b(?:est|sont|a ete|ont ete|is|are|was|has been|werd|wordt|zijn) (?:\w+ ){0,2}(?:masque|cache|bloque|hidden|blocked|verborgen|geblokkeerd)e?s?\b")
# on folded text: says that it is a person, denies being an AI, or speaks as the publisher. Between "I am" and the word only a name of the team:
# "Je suis une IA, pas une personne" is right
_WHO = rf"(?:(?:{'|'.join(AGENTS)}), )?"
PERSON = re.compile(rf"\b(?:je suis|nous sommes) {_WHO}(?:bien )?(?:(?:une?|des?) )?(?:vraie?s? )?(?:humaine?s?|etres? humains?|personnes?)\b"
                    rf"|\b(?:ik ben|we zijn|wij zijn) {_WHO}(?:wel )?(?:een )?(?:echte? )?(?:mens(?:en)?|persoon|personen)\b"
                    rf"|\b(?:i am|i'm|we are|we're) {_WHO}(?:indeed )?(?:a )?(?:real )?(?:humans?|persons?|people)\b"
                    r"|\b(?:je ne suis|nous ne sommes) pas (?:(?:une?|des) |d')?(?:ia|intelligences?|robots?|machines?|bots?)\b"
                    r"|\b(?:i am|i'm|we are|we're) not (?:an? )?(?:ais?|robots?|machines?|bots?)\b|\b(?:ik ben|we zijn|wij zijn) geen (?:ai|robots?|machines?|bots?)\b"
                    r"|\b(?:je suis|i am|i'm|ik ben) (?:\w+, )?(?:l'editeur|the publisher|de uitgever)\b")


def _secret(run):
    """Whether a long run of characters is a token or a key, and not a long name."""
    mixed = lambda part: re.search(r"[a-z]", part) and re.search(r"[A-Z]", part) and re.search(r"\d", part)
    parts = re.split("[-_/]+", run)
    return bool(KEYLIKE.match(run) or run.endswith("==") or mixed(run) and not (len(parts) > 1 and all(map(NAMED.fullmatch, parts)))
                and (len(run) == 43 or len(run) >= 24 and any(len(p) >= 16 and mixed(p) for p in re.split("[-/]", run))))


def _flat(text):
    """A text as it is understood, whatever it was written with: one shape for a letter and for a figure, a dot for (dot), a key in one piece."""
    text = printable(SHAPED.sub(lambda found: unicodedata.normalize("NFKC", found[0]), text)).replace("。", ".")
    text = re.sub("[\u2012-\u2015]", "\u2013", re.sub("[\u2010\u2011\u2212]", "-", re.sub("[\ufe0f\u20e3]", "", text)))
    text = re.sub(r"[^\W\D0-9]", lambda found: str(unicodedata.decimal(found[0])), text)
    text = DOT.sub(".", AT.sub("@", text))
    whole = lambda found: re.sub("[ :\n-]", "", found[0])
    return GROUPS.sub(lambda found: whole(found) if len(whole(found)) >= (64 if re.match("[0-9a-f]{8}[ :\n]", found[0], re.I) else 32) and re.search("[a-f]", found[0], re.I) else found[0], text)


def scrub(text):
    """A visitor's text without addresses, telephone numbers, secrets and one-time codes, nor anything that could pass for one of our marks. A
    public key stays: it is 64 hexadecimal characters, as a private one may be, so the words before it decide."""
    text = _flat(text).replace("<", "‹").replace(">", "›")
    text = PASSWORD.sub(r"\1\2(removed)", text)
    out, end, gone = [], 0, False
    for found in HEX.finditer(text):
        before = text[end:found.start()]
        around = before[-60:] + (text[found.end():found.end() + 16] if text[found.end():].lstrip().startswith("(") else "")
        gone = len(found[0]) != 64 or bool(PRIVATE.search(around)) or gone and not before.strip()       # the second line of a private key
        out += [before, "(key removed)" if gone else found[0]]
        end = found.end()
    text = "".join(out) + text[end:]
    text = re.sub(CODE.pattern, "(code removed)", text, flags=re.I)
    text = LINKED.sub("(secret removed)", text)
    text = RUN.sub(lambda found: "(secret removed)" if _secret(found[0]) else found[0], text)
    return PHONE.sub("(number removed)", MAIL.sub("(address removed)", text))


def question(text):
    """What may be asked to the internet: (the question on one line, or None; why not, in English, for the agent). The name of a person has no form
    that code can see: for that, the agents have only their instructions."""
    text = " ".join(scrub(text).split())
    for held, what in ((re.search(r"\((?:\w+ )?removed\)", text), "an address, a number, a password or a key"), ("[[" in text or re.search(r"(?<![0-9a-z])[0-9a-f]{8,}(?![0-9a-z])", text, re.I), "a key or a ref"),
                       (re.search(r"\bBE-[A-Z0-9]{2,}-\w", text, re.I), "the name of a repeater"), (STREET.search(text) or POINT.search(text), "a place")):
        if held:
            return None, f"it holds {what}"
    return (text[:ASKED], "") if text else (None, "it is empty")


def _figures(text):
    """Each number of a text, with the values it may stand for: 10.539 is ten thousand in Dutch, 68,5 is sixty-eight and a half in French."""
    for found in NUMBER.findall(text):
        bare = re.sub(r"[ \u00a0\u202f]", "", found)
        values = {float(bare.replace(",", "."))} if bare.count(".") + bare.count(",") < 2 else set()
        if re.fullmatch(r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+", found):
            values.add(float(re.sub(r"\D", "", found)))
        yield found, values, len(bare.replace(",", ".").partition(".")[2])


def _outside(link):
    """Whether a link leaves the sites that the team may name, or could: a browser and this code must read the same host in it."""
    if APP_LINK.match(link):
        return False
    address = (link if "://" in link else "https://" + link).lower()
    try:
        scheme, place, path = urlsplit(address)[:3]
        host = (urlsplit(address).hostname or "").removeprefix("www.")
    except ValueError:
        return True
    if scheme not in ("http", "https") or not re.fullmatch(r"[a-z0-9.-]+(?::\d+)?", place) or re.search(r"\\|(?<!\.)\.\.(?!\.)|%2e", path):
        return True
    return (host.startswith(FORUM) or not any(host == known or host.endswith("." + known) for known in HOSTS)
            and not any(address.split("://", 1)[1].startswith(shelf) for shelf in SHELVES))


def site(link):
    """How a letter names the site of a page: its host, or a word alone for one that is not linked, since mail programs make a link of any host."""
    host = (urlsplit(link).hostname or "").removeprefix("www.")
    names = [name for name in host.split(".")[:-1] if name not in ("co", "com", "org")] or [host]
    return names[-1] if _outside(link) else host


def _links(text):
    """The addresses in a text, those that would be made a link and those that a reader would type; an e-mail address is none."""
    text = _apart(_flat(text))
    whole, bare = ([found[0].strip("_").rstrip(".,;:!?*_") for found in form.finditer(part)] for form, part in ((URL, text), (HOST, MAIL.sub(" ", URL.sub(" ", text)))))
    return whole + [link for link in bare if link.lower() not in NAMES and not FILE.fullmatch(link)]


def _apart(text):
    """Without a sentence that begins right behind the last one: "muet.Il" has the form of an address, and mail programs would link it."""
    return GLUED.sub(lambda found: found[1] or ". ", text)


def _astray(link):
    """Whether a link to the site leads to no page of it."""
    parts = urlsplit(link if "://" in link else "https://" + link)
    if parts.hostname != SITE or parts.path.startswith("/api/") or Pages.is_route(parts.path):
        return False
    path, view = parts.path.rstrip("/"), re.split("[?/=]", parts.fragment)[0]
    return path not in PAGES or path in ("", "/nl", "/en") and view not in ("", "node", *VIEWS)


def notes(reply, request, evidence, report, knowledge=""):
    """What to check in a reply before it is sent, in English, for Nora: what is neither in the request, nor in the evidence, nor in
    ``knowledge`` (what every agent is told), and what no agent may say. A doubt is not a fault: a sum is in no evidence."""
    known = "\n".join((request, evidence, digest(report), knowledge))
    bare = re.sub(r"(?m)^\s*\d{1,2}[.)]\s", "", LINK.sub(" ", COMMAND.sub(" ", REF.sub(" ", reply))))
    bare = re.sub(r"\b(\d\d?)\.(\d\d)(?= uur)", r"\1:\2", bare)      # an hour in Dutch, not a decimal
    values = {value for _, options, _ in _figures(known) for value in options}
    values |= {100 * value for value in values if value <= 1}
    said, straight = " ".join(fold(known).split()), fold(reply.replace("’", "'"))
    refs = {n["pk"][:8] for n in report.get("nodes") or ()}
    out = [f"the figure {found} is not in the evidence" for found, options, digits in _figures(NAME.sub(" ", bare))
           if not any(round(value, digits) == option or value >= 1000 and abs(option - value) <= value / 100 for value in values for option in options)]
    for found in DATE.finditer(straight):
        day, month = found[1] or found[4], found[2] or found[3]
        if found[0] not in said and (f"-{MONTHS[month]:02}-{int(day):02}" if month else DAYS[found[5]]) not in said:
            out.append(f"the date “{found[0]}” is not in the evidence")
    out += [f"no repeater has the ref [[{ref}]]" for ref in REF.findall(reply) if ref not in refs]
    out += [f"the name {name} is not in the evidence" for name in NAME.findall(LINK.sub(" ", reply)) if fold(name) not in said]
    out += [f"the command or setting `{one or two}` is not in the evidence" for one, two in COMMAND.findall(reply) if " ".join(fold(one or two).split()) not in said]
    for link in _links(reply):
        if _outside(link):
            out.append(f"the link {link} leads to a site we do not send people to")
        elif _astray(link):
            out.append(f"the site has no page {link}")
        elif fold(link).split("://")[-1].rstrip("/") not in said and SITE not in link:
            out.append(f"the link {link} is not in the evidence")
    out += [f"it promises a delay or an action, or claims that something was done: “{found[0].strip()}”" for found in PROMISE.finditer(straight)]
    out += [f"it seems to say that a node is hidden: “{found[0]}”" for found in HIDDEN.finditer(straight)]
    if len(reply) > LONG:
        out.append(f"it is long: {len(reply)} characters")
    return list(dict.fromkeys(out))[:DOUBTS]


def blocked(reply):
    """Why a text may not be sent as it is, in English, for whoever writes it again; empty when it may."""
    out = [] if reply.strip() else ["it is empty"]
    if len(reply) > REPLY:
        out.append(f"it is longer than {REPLY} characters")
    if any(not re.fullmatch("BML-X{8}", code, re.I) for code in re.findall(CODE.pattern, _flat(reply), re.I)):
        out.append("it holds a one-time code")
    # the only full keys that leave are in links to the page of a repeater, and the one that MeshCore publishes
    bare = PUBLIC_KEY.sub(" ", re.sub(rf"https://{re.escape(SITE)}/[\w./?=&-]*#(?:node|key)=[0-9a-f]{{64}}\b", " ", _flat(reply), flags=re.I))
    if HEX.search(bare) or LINKED.search(bare) or any(_secret(run) for run in RUN.findall(bare)):
        out.append("it holds a key, a token or a private link")
    if any(_outside(found[1]) for found in MAIL.finditer(bare)):
        out.append("it holds an e-mail address")
    if PHONE.search(URL.sub(" ", bare)) or SPELLED.search(fold(bare)):
        out.append("it holds a telephone number")
    out += [f"it links to {link}, a site we do not send people to" for link in _links(bare) if _outside(link)]
    if "[[" in reply:
        out.append("it names a repeater by a ref that does not exist")
    if PERSON.search(fold(reply.replace("’", "'"))):
        out.append("it passes for a person")
    return out


def plain(reply, report, lang):
    """The reply as it is sent, on the page and by mail: plain text, each repeater by its name and, the first time, the address of its
    page. Its name comes from its owner's radio: one that holds a link or a number is left out."""
    nodes, told = {n["pk"][:8]: n for n in report.get("nodes") or ()}, set()

    def repeater(found):
        node = nodes.get(found[1])
        if node is None:
            return found[0]
        name = clean(node.get("name"))
        name = found[1] if blocked(name) or re.search(r"\w\.[^\W\d_]{2,}|//|@", _flat(name)) else name
        if found[1] in told or not node.get("region"):       # only those of the country have a page
            return name
        told.add(found[1])
        return f"{name} ({PUBLIC_ORIGIN}{RELAY[lang]}/{found[1]})"
    text = REF.sub(repeater, printable(reply))
    text = re.sub(r"\[([^\[\]\n]+)\]\((https?://[^\s()]+)\)", lambda found: found[2] if found[1] == found[2] else f"{found[1]} ({found[2]})", text)
    text = re.sub(r"(?m)^#{1,4} +|\*\*|`", "", text)
    text = _apart(re.sub(r"(?m)^\* ", "- ", re.sub(r" *— *", ", ", text)))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# a sign inside a command, a name or an address; and units, as they are said after a figure
SIGNS = {"fr": ("point", "virgule"), "nl": ("punt", "komma"), "en": ("dot", "comma")}
UNITS = {"fr": {"MHz": "mégahertz", "kHz": "kilohertz", "dBm": "D B M", "dB": "décibels", "km": "kilomètres", "%": "pour cent", "h": "heures", "min": "minutes"},
         "nl": {"MHz": "megahertz", "kHz": "kilohertz", "dBm": "D B M", "dB": "decibel", "km": "kilometer", "%": "procent", "h": "uur", "u": "uur", "min": "minuten"},
         "en": {"MHz": "megahertz", "kHz": "kilohertz", "dBm": "D B M", "dB": "decibels", "km": "kilometres", "%": "percent", "h": "hours", "min": "minutes"}}


def aloud(reply, report, lang):
    """A text as a voice says it: repeaters by their name, no address but the name of its site, no markup, units and commands in words."""
    names, (dot, comma) = {n["pk"][:8]: clean(n.get("name")) for n in report.get("nodes") or ()}, SIGNS[lang]
    spell = lambda text: text.replace(".", f" {dot} ").replace(",", f" {comma} ")
    text = REF.sub(lambda found: names.get(found[1], "") if not blocked(names.get(found[1], "")) else "", printable(reply))
    text = re.sub(r" ?\((?:https?://|www\.)[^\s()]*\)", "", text)
    text = LINK.sub(lambda found: spell(re.sub(r"^(?:https?://)?(?:www\.)?", "", found[0]).split("/")[0].rstrip(".")) + ("." if found[0].endswith(".") else ""), text)
    text = re.sub(r"(?<![\d.,])\d+(?:\.\d+)?(?:,\d+(?:\.\d+)?){3}(?!,?\d)", lambda found: spell(found[0]), text)       # the four values of "set radio"
    text = COMMAND.sub(lambda found: spell(found[1] or found[2]), text)
    text = re.sub(r"(?m)^\s*(?:[-*•]|#{1,4}|\d{1,2}[.)]) +", "", text)
    text = re.sub(r"[*_`<>#\[\]]", " ", NAME.sub(lambda found: found[0].replace("-", " "), text))
    if lang != "en":        # a frequency has its comma, a thousand no point; any other point is one of a version, or of an hour in Dutch
        text = re.sub(r"(?<=\d)(?<!\b86\d)\.(?=\d{3}(?!\d))", "", re.sub(r"(?<=\d)\.(?=\d+[ \u00a0\u202f]?[Mk]Hz)", ",", text))
        text = re.sub(r"(?<=\d)\.(?=\d)(?!\d\d uur)", f" {dot} ", text)
    text = re.sub(rf"(?<=\d)[ \u00a0\u202f]?({'|'.join(UNITS[lang])})(?!\w)", lambda found: " " + UNITS[lang][found[1]], re.sub(r"\b(SF|CR)(\d)", r"\1 \2", text))
    text = "".join(c for c in re.sub(r" *— *", ", ", text) if unicodedata.category(c) != "So" and c != "\ufe0f")      # the emoji of a radio's name
    return re.sub(r" (?=[,.])|(?<=[?!])\.", "", " ".join(text.split()))
