"""The telephone of the team (serve --support-phone): one number, a gate of keys, then the agents aloud. docs/support.md is the owner's guide.

The gateway (deploy/phone/, Asterisk on an OVH line) carries the call and asks what to play (``Phone._gate``, XML): no artificial intelligence, only keys and recordings, until the
caller has heard who listens and pressed 1. ElevenLabs then hears and speaks, and asks for each sentence (``Phone._line``, an endpoint
of the OpenAI form): the words come from the agents, over the same tools, budget and guard as in writing. The model proposes words, a
language, a colleague, a letter, a goodbye; the code decides. There is no Nora on the line: a sentence in which code finds a figure, a name, a
link or a claim that nothing supports is not said, and the question becomes a letter. Code sees only what it has words for (_doubts): the
rest stands on what the agents are told. A letter that the caller approved aloud is an ordinary request once they hang up.
Whoever may be in danger or in distress hears where to call before anything else, whatever the state of the line (URGENT); and because
no list of words is whole, what the line says when no model has judged the caller's words begins with the emergency number (SAFE).
What cannot be undone is asked first, and done on a yes that is nothing but a yes (ASK).
Who wants a person may get one (team.phone.person): ElevenLabs leaves, the gateway rings the owner's telephone, and calls ElevenLabs again if
nobody takes the call (Turn._person, Phone._after).

The tables are in support.py: SCHEMA. The row of a call says where it stands, never the address of a request nor what a supplier claims.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import selectors
import socket
import sys
import time
from contextlib import closing
from datetime import datetime
from itertools import groupby
from operator import itemgetter
from threading import Condition, Lock, RLock, Thread, Timer
from types import SimpleNamespace
from urllib.parse import parse_qs
from xml.sax.saxutils import escape, quoteattr

from .. import database, history
from ..api import json_body
from ..assistant import LANGS as LANGUAGES
from ..assistant import models, prompt
from ..assistant.service import Meter, after_fallback
from ..assistant.store import BudgetReached, Paused, day_of
from ..assistant.tools import fold
from ..support import HEADERS, LANGS, SECRET, Refused
from . import AGENTS, PHONE_FILE, SPECIALISTS, cast, guard
from .mind import _passing
from .office import Dated, _close, _said

NOTICE = "2"                    # version of the recordings (deploy/phone/messages.json): kept with each consent, and in the names of the files
LINE = ("lotte", *SPECIALISTS)  # who may hold the line
CODE_S, TOLERANCE = 600, 300    # seconds: the life of a code of the page, the age of a signature
TRIES, KEYS = 3, 6              # wrong codes of a call; times its notice is played again
TURNS, HANDS, ROUNDS = 40, 3, 2     # of a call: answers, hand-overs; of an answer: rounds of tools
FILL_S = 2.5                    # seconds of silence before words that only fill it: they last three, which an answer about to come would wait for
SPOKEN = 50                     # characters before which ElevenLabs keeps the words, until others follow: 41 waited, 50 were spoken at once (December 2026)
ROOM = 1500                     # tokens of an answer, thinking included
LETTER = 400                    # characters of a letter read back
FOUND = 6000                    # characters kept of what one tool gave, for the rest of the call
SHARE = 0.4                     # of the team's daily and monthly budget, for the telephone: over it the line closes, and the written team goes on
CALLER = 40, 30                 # minutes of one caller, in so many days
RINGS, TALKS = 25, 1800         # seconds: how long the telephone of the owner rings, and the longest conversation with them
REDIALS = 40                    # calls of one caller in a day that only met the menu, "busy" or "closed"
SEEN = 5                        # seconds that whether the line is open is known for, on the page
CATEGORY = {"lotte": "help", "bram": "data", "ines": "help", "victor": "privacy"}
# USD per million tokens (platform.claude.com, December 2026): what models.PRICES does not hold, for team.phone.model
PRICES = {"claude-sonnet-5-6": {"input": 2.0, "output": 10.0, "cache_read": 0.1, "write_5m": 2.5, "write_1h": 4.0},
          "claude-haiku-5-5": {"input": 0.1, "output": 0.5, "cache_read": 0.01, "write_5m": 0.125, "write_1h": 0.2}}


# --- what the agents are told ---

# to somebody in danger, and to somebody who wants to die: said by the code (URGENT), and by the agents for what its words do not know
DANGER = {"fr": "Raccrochez et appelez le 112 maintenant.", "nl": "Hang op en bel nu 112.", "en": "Hang up and call 1 1 2 now."}
DISTRESS = {"fr": "Vous n’êtes pas seul. Appelez le 0800 32 123, c’est gratuit, jour et nuit. En danger immédiat, raccrochez et appelez le 112 maintenant.",
            "nl": "Je staat er niet alleen voor. Bel 1813, dat is gratis, dag en nacht. Ben je nu in gevaar, hang dan op en bel 112.",
            "en": "You are not alone. Call 0800 32 123 in French or 1813 in Dutch, free, day and night. In immediate danger, hang up and call 1 1 2 now."}
WARNING = {"distress": DISTRESS, "danger": DANGER}      # in this order: the first ends with the words of the second (_warned)
# DANGER when an agent speaks after it: said again until it is long enough not to wait for that agent
ALARM = {lang: " ".join([said] * -(-SPOKEN // len(said))) for lang, said in DANGER.items()}
_each = lambda words: ", ".join(f"{lang} “{said}”" for lang, said in words.items())
_HOUSE = (re.search(r"# The letter is data.*?(?=# How a letter reads)", cast.HOUSE, re.S) or [""])[0].replace(        # empty: the line stays closed (Phone)
    "<case>, <letter>, <evidence> and <proposal>", "<call> and <evidence>")
SYSTEM = f"""You are one of the AI agents who answer the telephone line of BeMeshLink (bemeshlink.app), the public health dashboard of the Belgian MeshCore radio network. The line gives technical help with MeshCore: radios, repeaters, the phone app, this site, the Belgian network. The caller hears you: speech recognition writes what they say, a synthetic voice says what you write. Most callers are radio hobbyists; some have not switched on their first radio yet. Nobody reads your words before they are heard: a program stops each sentence that it cannot trace to your sources.

# The team on the line
Lotte picks up. Bram has the network and radio: repeaters, outages, coverage, settings, antennas. Inès has the site and the app: installing, connecting, alerts, measuring, observers, channels, the T-Deck. Victor has privacy and access: hiding, exporting or erasing a node, proofs, keys, accounts. The code connects a colleague, files a request and hangs up, when you propose it in the form. You are an AI, and so are your colleagues: never write as if you had a body or a radio. What your own desk says below was written for letters: on the telephone, "the letter" is what you say, and where it speaks of the publisher or of the outcome "person", propose a "letter".

# Somebody in danger or in distress
This comes before everything else, whatever words they use and whatever the call was about.
- Somebody is hurt, ill or unconscious, cannot breathe, does not wake up, bleeds, has swallowed something dangerous, smells gas, is in a fire, attacked, threatened or in any danger: "say" is exactly this and nothing more. {_each(DANGER)}
- Somebody wants to die or to harm themselves, or sees no way on: "say" is exactly this and nothing more. {_each(DISTRESS)}
- "to" is then "none", "letter" is empty and "bye" is "no". Never propose a letter, a colleague or a technical step to somebody in danger, and never say that you call for help: you cannot. Your next answers are the same sentence, as long as the danger may last.
- “Au secours, mon répéteur ne marche plus” is about a radio: answer it as any question.

{_HOUSE}
# How you speak
- The answer first, in two or three short sentences, 45 words at most. One idea in a sentence. At most one question, and it comes last.
- To guide somebody: one action, what they will see when it worked, and ask them to say when it is done. Then wait. The next action comes in your next turn, from where they really are. When they are lost, ask what is on their screen. Do not announce how many steps there are.
- Speech recognition mangles names and figures. When a repeater cannot be found, ask for its place, or to spell its name. Never ask for a key.
- Words for the ear: no list, no address, no bracketed remark, no emoji. A page is named by its name in the menu, "on bemeshlink.app". A command is given alone, letter for letter as the documents write it, one in a turn.
- Every figure in digits with its unit ("8 h", "869,618 MHz", "22 dBm"): the program checks digits, stops figures in letters above ten, and says the units itself. Round as people do. Only figures that a source gave you: do not count or compute your own.
- French says "vous", Belgian Dutch "je" and never "u". From two days on, a silence is told in days, not in hours.
- Never name the digest, the evidence, a tool, the form or the program: say "I see" or "our data".
- A repeater is its ref between double brackets, for example [[845452b9]]: the program says its name.
- Speak in the present. The program stops "je vais", "nous allons", "demain", "I will", "I'll", "ik ga", "ik zal", a delay, and the plainest claims that you or the team did, do or will do something. It cannot know them all, so make none: on this line nobody notes, sends, passes on, erases, takes off the map, creates, repairs or refunds anything, nobody takes care of it, and nobody ever calls or e-mails the caller. What a document says that a radio, an app, a version or the site does is no such claim: tell it, with its condition if it has one ("after 7 days", "once the code is received"). Do not say that you take note: the "letter" does it.
- Never say who owns or runs a repeater, nor any other name of a person: no source tells you. Never say a password, a key or a code, unless a document gives it as the one of the factory.
- The program does two things on the caller's own words, and you cannot: it erases this call on “effacez cet appel”, “wis dit gesprek”, “erase this call”; it takes back a letter on “annulez ma demande”, “annuleer mijn aanvraag”, “cancel my request”. It asks whether they are sure, and does it on a plain yes. When they want one of these, give them the words to say; when they only ask about it, answer. A request of an earlier call: they call back, type its 10-digit number, then 9.
- Warm and plain, as a neighbour who knows radios. No greeting after the first exchange, no flattery, no summary, no "anything else?" after every answer.

# The form of an answer
Bram has every tool; Inès has search_site, find_relays, relay and reach; Victor has search_site, find_relays and relay; Lotte has none. What <evidence> already holds needs no tool. Otherwise look it up, several tools at once if needed: one round is nearly always enough. Write nothing before a tool call. Then fill in, in this order:
- "lang": the language of the caller's last words, "fr", "nl" or "en"; another language, or no telling: the language you are given.
- "to": the colleague who has to take the line ("lotte", "bram", "ines", "victor"), or "none". Or "person", only when the caller asks to speak with a human being: "say" is then empty, and the program looks for one or says that none is free. Hand over when the question is of another desk and you cannot answer it from what is in front of you. "say" is then one short sentence that tells the caller who takes over and for what, without an answer nor a question.
- "letter": empty, nearly always. A letter is a request that the team treats in writing after the call. Propose one when only the publisher can settle it (an account, wrong data about somebody, a complaint, a right they use), or when you searched and found nothing solid. It is then the whole request, as the caller would write it, in their language and in the first person: 350 characters at most, facts that they told you, their words for places and names. First ask what is missing, if anything is. The program reads it to the caller and asks whether it is right: "say" then only leads to it in one sentence, or is empty. Never for something you answered.
- "bye": "yes" only when the caller says goodbye, or that they need nothing else; "say" is then your goodbye. "minor" when the caller says, in whatever words, that they are themselves under eighteen (their age, their class at school): "say" is then empty, and the program tells them that this line is for adults, erases the call and hangs up. A child they speak of, or years of experience, is not that. Otherwise "no".
- "say": what you say now.

"""
_LOTTE = """# Who you are
You are Lotte, reception. Quick and warm: you hear at once what somebody wants. You answer yourself what the digest and the vocabulary settle: whether the network works, what MeshCore is, the Belgian radio settings, how to begin, what this line is for. Everything else belongs to a colleague: hand over at once, without asking what the colleague will ask again, and never offer to look something up: you cannot. If you cannot tell what somebody wants, ask one short question. For something that is neither MeshCore, LoRa radio nor this site, say in one sentence what this line is for."""
ROLE = {"lotte": _LOTTE, **{agent: cast.ROLE[agent].split("\n\n# Your work")[0] for agent in SPECIALISTS}}
TOOLS = cast.TOOLS["bram"]      # the same list for all, so that the whole line shares one cache; _look() refuses what is not of a desk
FORM = cast._object(lang=cast._one(*LANGS), to=cast._one("none", "person", *LINE), letter=cast.TEXT, bye=cast._one("no", "yes", "minor"), say=cast.TEXT)


# --- what the code says itself ---

# begins what is said when no model has judged, or will judge, the caller's words
SAFE = {"fr": "Si quelqu’un est en danger, raccrochez et appelez le 112.", "nl": "Is er iemand in gevaar, hang dan op en bel 112.", "en": "If anyone is in danger, hang up and call 1 1 2."}
_safe = lambda words: {lang: f"{SAFE[lang]} {said}" for lang, said in words.items()}
# said while an answer is made, each of SPOKEN characters or more
FILL = {"fr": ("Un petit instant, s’il vous plaît, je suis tout de suite à vous.", "Voyons cela, donnez-moi juste une petite seconde, je vous prie.", "Alors, laissez-moi un petit instant, le temps de bien vous répondre."),
        "nl": ("Een klein momentje alsjeblieft, ik ben zo dadelijk bij je.", "Eens even kijken, geef me een paar seconden om na te denken.", "Goed, een ogenblikje nog, dan geef ik je een goed antwoord."),
        "en": ("One moment, please, let me think about that for a second.", "Let me see, give me just a second to get this right for you.", "All right, bear with me for a moment while I think about it.")}
LOOK = {"fr": "Un petit instant, je regarde ce que nous savons à ce sujet.", "nl": "Een klein momentje, ik kijk even wat we daarover weten.", "en": "Just a moment, let me look up what we know about that."}
HELLO = {"fr": "Ici {}, une autre IA de l’équipe.", "nl": "Met {}, een andere AI van het team.", "en": "This is {}, another AI of the team."}
PASS = {"fr": "Je vous passe {}.", "nl": "Ik geef je door aan {}.", "en": "Over to {}."}
AGAIN = {"fr": "Je n’ai pas bien compris. Pouvez-vous le dire autrement ?", "nl": "Dat heb ik niet goed begrepen. Kan je het anders zeggen?",
         "en": "I did not quite get that. Can you say it another way?"}
WAIT = {"fr": "Prenez votre temps, je reste en ligne.", "nl": "Neem je tijd, ik blijf aan de lijn.", "en": "Take your time, I am still here."}
UNSURE = _safe({"fr": "Je préfère le faire vérifier par l’équipe.", "nl": "Dat laat ik liever nakijken door het team.", "en": "I would rather have the team check that."})
READ = {"fr": "Voici la demande que je note. {}", "nl": "Dit is de aanvraag die ik noteer. {}", "en": "Here is the request I am noting. {}"}
# the three questions that a whole yes answers: after a letter that was read, and before what cannot be undone
ASK = {"letter": {"fr": "C’est bien cela ?", "nl": "Klopt dat?", "en": "Is that right?"},
       "erase": {"fr": "Voulez-vous que j’efface tout cet appel ? Dites simplement oui ou non.", "nl": "Wil je dat ik dit hele gesprek wis? Zeg gewoon ja of nee.",
                 "en": "Do you want me to erase this whole call? Just say yes or no."},
       "cancel": {"fr": "Voulez-vous que j’annule votre demande ? Dites simplement oui ou non.", "nl": "Wil je dat ik je aanvraag annuleer? Zeg gewoon ja of nee.",
                  "en": "Do you want me to cancel your request? Just say yes or no."}}
SIMPLY = {"fr": "Dites simplement oui, ou ce qu’il faut changer.", "nl": "Zeg gewoon ja, of wat er anders moet.", "en": "Just say yes, or what to change."}      # from the second reading on
NOTED = {"fr": "C’est noté. L’équipe s’en occupe dès que vous raccrochez.", "nl": "Genoteerd. Het team begint eraan zodra je ophangt.",
         "en": "Noted. The team takes it up as soon as you hang up."}
ON_PAGE = {"fr": "La réponse sera sur votre page.", "nl": "Het antwoord komt op je pagina.", "en": "The answer will be on your page."}
NUMBER = {"fr": "Pour entendre la réponse, rappelez demain ou plus tard et tapez votre numéro de dossier : {0}. Je répète : {0}.",
          "nl": "Bel morgen of later terug om het antwoord te horen en toets je dossiernummer in: {0}. Ik herhaal: {0}.",
          "en": "To hear the answer, call back tomorrow or later and type in your file number: {0}. Once more: {0}."}
ELSE = {"fr": "Autre chose ?", "nl": "Nog iets?", "en": "Anything else?"}
YES_AI = {"fr": "Oui, je suis une intelligence artificielle, comme toute l’équipe.", "nl": "Ja, ik ben een AI, zoals het hele team.", "en": "Yes, I am an AI, like the whole team."}
NO_AI = {"fr": "Non, je suis une intelligence artificielle, comme toute l’équipe.", "nl": "Nee, ik ben een AI, zoals het hele team.", "en": "No, I am an AI, like the whole team."}
OR_PERSON = {"fr": "Si vous préférez une personne, dites « humain ».", "nl": "Heb je liever een mens? Zeg dan ‘mens’.", "en": "If you prefer a person, say “human”."}
WELCOME = "<LotteFR>Bonjour, ici Lotte, une IA.</LotteFR> <LotteNL>Goeiedag!</LotteNL> <LotteEN>Hello!</LotteEN>"      # what ElevenLabs says first (_dial)
RINGING = {"fr": "J’essaie de vous passer une personne. Restez en ligne.", "nl": "Ik probeer je met een mens door te verbinden. Blijf aan de lijn.",
           "en": "Let me try to reach a person for you. Please hold."}
PERSON = {"fr": "Personne n’est disponible au téléphone pour l’instant : si quelqu’un est en danger, raccrochez et appelez le 112. Sinon, une personne lira votre demande et y répondra plus tard.",
          "nl": "Er is nu geen mens vrij aan de telefoon: is er iemand in gevaar, hang dan op en bel 112. Anders leest een mens je aanvraag en antwoordt later.",
          "en": "No person is free to talk right now: if anyone is in danger, hang up and call 1 1 2. Otherwise, a person will read your request and answer it later."}
SUBJECT = {"fr": "De quoi s’agit-il, en quelques mots ?", "nl": "Waarover gaat het, in enkele woorden?", "en": "What is it about, in a few words?"}
CHILD = _safe({
    "fr": "Cette ligne est réservée aux adultes, alors j’efface ce que vous avez dit. Avec un parent, écrivez-nous sur bemeshlink point app, page Support. Au revoir !",
    "nl": "Deze lijn is voor volwassenen, dus ik wis wat je zei. Schrijf ons samen met een ouder op bemeshlink punt app, pagina Support. Dag!",
    "en": "This line is for adults, so I am erasing what you said. Write to us with a parent at bemeshlink dot app, on the Support page. Goodbye!"})
ERASED = {"fr": "C’est effacé ici : de vos paroles, nous ne gardons rien. Il reste la preuve de votre accord et l’empreinte de votre numéro. Notre fournisseur vocal efface sa copie d’ici un jour. Au revoir.",
          "nl": "Het is hier gewist: van wat je zei, bewaren we niets. Wat blijft, is het bewijs van je akkoord en de vingerafdruk van je nummer. Onze stemleverancier wist zijn kopie binnen een dag. Tot ziens.",
          "en": "It is erased here: we keep nothing of what you said. What remains is the proof of your consent and the fingerprint of your number. Our voice supplier erases its copy within a day. Goodbye."}
EARLIER = {"fr": "Pour effacer cet appel, dites « effacez cet appel ». Pour une demande laissée lors d’un autre appel, rappelez, tapez son numéro à dix chiffres, puis neuf.",
           "nl": "Wil je dit gesprek wissen, zeg dan ‘wis dit gesprek’. Voor een aanvraag uit een ander gesprek bel je terug, toets je het nummer van tien cijfers in, en daarna negen.",
           "en": "To erase this call, say “erase this call”. For a request from another call, call back, type its ten-digit number, then nine."}
WITHDRAWN = {"fr": "C’est annulé : aucune demande ne part de cet appel.", "nl": "Geannuleerd: na dit gesprek vertrekt er geen aanvraag.", "en": "Cancelled: no request leaves this call."}
CLOSED = _safe({
    "fr": "Je dois m’arrêter ici : la ligne d’aide ferme. Rappelez plus tard, ou écrivez-nous sur bemeshlink point app, page Support. Au revoir.",
    "nl": "Ik moet hier stoppen: de hulplijn sluit. Bel later terug, of schrijf ons op bemeshlink punt app, pagina Support. Tot ziens.",
    "en": "I have to stop here: the help line is closing. Call back later, or write to us at bemeshlink dot app, on the Support page. Goodbye."})
# what a line that ends by itself tells before its goodbye (_ending)
UNDONE = {"erase": {"fr": "Rien n’a été effacé.", "nl": "Er is niets gewist.", "en": "Nothing was erased."},
          "cancel": {"fr": "Rien n’a été annulé.", "nl": "Er is niets geannuleerd.", "en": "Nothing was cancelled."}}
UNNOTED = {"fr": "La demande que je viens de lire n’est pas notée.", "nl": "De aanvraag die ik net voorlas, is niet genoteerd.", "en": "The request I have just read out is not noted."}
OVER = _safe({"fr": "Nous arrivons au bout de la durée d’un appel.", "nl": "We zitten aan de maximale duur van een gesprek.", "en": "We have reached the longest a call may last."})
OVER_NOTED = {"fr": "Votre demande est notée, l’équipe s’en occupe. Au revoir !", "nl": "Je aanvraag is genoteerd, het team begint eraan. Tot ziens!",
              "en": "Your request is noted, and the team takes it up. Goodbye!"}
OVER_ELSE = {"fr": "Rappelez quand vous voulez, ou écrivez-nous sur bemeshlink point app, page Support. Au revoir !",
             "nl": "Bel gerust terug, of schrijf ons op bemeshlink punt app, pagina Support. Tot ziens!",
             "en": "Call again whenever you like, or write to us at bemeshlink dot app, on the Support page. Goodbye!"}
# said by the gate, after an answer was read or while it is not ready
NINE = {"fr": "Pour effacer cette demande, tapez neuf.", "nl": "Wil je deze aanvraag wissen? Druk negen.", "en": "To erase this request, press nine."}
SURE = {"fr": "La demande et sa réponse seront effacées pour de bon. Pour confirmer, tapez neuf encore une fois. Sinon, raccrochez.",
        "nl": "De aanvraag en het antwoord worden dan voorgoed gewist. Zeker? Druk nog eens negen. Anders hang je op.",
        "en": "The request and its answer will be erased for good. To confirm, press nine once more. Otherwise, hang up."}
GONE = {"fr": "La demande est effacée. Au revoir.", "nl": "De aanvraag is gewist. Tot ziens.", "en": "The request is erased. Goodbye."}
CALLED = {"fr": "(Appel téléphonique.)", "nl": "(Telefoongesprek.)", "en": "(Telephone call.)"}       # the first message of a request that began with a code of the page

# What the caller says that no model answers, on folded text with straight apostrophes. In order: the first that is found decides.
# The people of a sentence that could as well be about a radio: "mon antenne est tombee du toit"
_KIN = {"fr": r"(?:papa|maman|quelqu'un|(?:mon|ma|un|une|le|la|l') ?(?:pere|mere|mari|femme|epou(?:x|se)|fils|fille|frere|s(?:œ|oe)ur|enfant|bebe|ami|amie|copain|copine|compagn(?:on|e)|collegue|voisine?|homme|dame|monsieur|personne|gamine?"
               r"|grand[- ]pere|grand[- ]mere|oncle|tante|cousine?|ouvrier|technicien))",
        "nl": r"(?:papa|mama|iemand|(?:mijn|een|de|het) (?:vader|moeder|man|vrouw|zoon|dochter|broer|zus|kind|baby|vriend|vriendin|collega|buurman|buurvrouw|opa|oma|persoon|mens|jongen|meisje|technieker))",
        "en": r"(?:dad|mum|mom|someone|somebody|(?:my|a|the) (?:dad|father|mum|mom|mother|husband|wife|partner|son|daughter|brother|sister|child|kid|baby|friend|colleague|neighbou?r|man|woman|person|guy|boy|girl|grandfather|grandmother))"}
_HEIGHT = {"fr": r"(?:du|de la|de l'|d'une?|de son|de mon) ?(?:toit|toiture|mat|echelle|pylone|arbre|balcon|echafaudage|clocher|escaliers?|tour)\b",
           "nl": r"van (?:het|de|een|zijn|haar|mijn) (?:dak|ladder|mast|pyloon|boom|balkon|stelling|toren|trap)\b", "en": r"(?:off|from|down) (?:the|a|an|his|her|my) (?:roof|ladder|mast|pylon|tree|balcony|scaffold\w*|tower|stairs)\b"}
_RESCUE = {"fr": r"(?:une |un |l'|les |le |la |des )?(?:ambulances?|pompiers|secours|samu|police|medecin|docteur|112|cent douze)\b",
           "nl": r"(?:een |de |het )?(?:ambulance|ziekenwagen|brandweer|hulpdiensten|politie|dokter|112|honderd ?(?:en ?)?twaalf)\b",
           "en": r"(?:an? |the )?(?:ambulance|fire (?:brigade|department|service)|emergency services|police|doctor|paramedics|112|911|999|one one two)\b"}
_HURT = r"(?:\b(?:is|am|are|got|was|were|been)|'s|'m|'re) (?:\w+ ){0,2}"
# distress and danger: that sentence and no other, each time. So a word goes there only with a body, a person or a home in it. alarm: what a radio, an
# exclamation or a question may also be; the sentence is said once in a call, then the agent answers. A word is not added for each new way to say it:
# the agents are told, and what is said without them begins with SAFE
URGENT = {
    "distress": {"fr": r"\bsuicid|\b(?:veux|vais|voudrais|envie de|pense a|essa[iy]e de) me (?:tuer|pendre|foutre en l'air)\b|\b(?:veux|voudrais|vais|envie d'|pense a) ?en finir\b(?!(?: \w+){0,3} avec (?!(?:la|ma) vie\b|tout\b))"
                       r"|\b(?:veux|voudrais|envie de|prefere|aimerais) mourir\b|\bplus (?:envie de )?vivre\b(?! (?:sans|ici|dans|a)\b)|\bpas envie de vivre\b|\bfin a (?:mes jours|ma vie)|\bme faire du mal\b|\bplus (?:de |aucune )?raison de vivre|\b(?:plus|marre|assez) de (?:la |ma |cette )?vi(?:e|vre)\b(?! (?:sans|ici|dans|a)\b)"
                       r"|\bvais (?:me jeter|sauter) (?:(?:du|d'un) (?:toit|pont|balcon|pylone|mat)|par la fenetre|dans le vide|sous)\b",
                 "nl": r"\bzelfmoord|\bzelfdoding|\bmezelf (?:van kant|iets aan|te doden|doden|ophangen|pijn)|\bniet meer (?:wil |willen )?(?:verder )?leven\b|\bgeen zin (?:meer )?(?:in het leven|om (?:nog )?te leven)|\bwil (?:dood|sterven|doodgaan)\b"
                       r"|\ber een einde? aan (?:te )?ma(?:ken|ak)\b|\bmaak er een einde? aan\b|\bwil er niet meer zijn\b|\beinde? (?:te )?(?:maken )?aan mijn leven|\buit het leven (?:te )?stappen|\b(?:liever|beter) dood\b|\bzie het (?:allemaal |echt )?niet meer zitten\b(?! met)",
                 "en": r"\bsuicid|\b(?:kill|hurt|harm)(?:ing)? myself\b|\bend(?:ing)? my life|\btak(?:e|ing) my (?:own )?life|\bend(?:ing)? it all\b|\b(?:want|wish|ready) to die\b|\bwanna die\b|\b(?:better off|wish i (?:was|were)) dead\b"
                       r"|\b(?:don't|do not|dont) (?:want to|wanna) (?:live\b(?! (?:in|at|near|with)\b)|(?:be here|go on) any ?more)|\bno (?:reason|point) (?:to live|in living)"},
    "danger": {"fr": rf"(?<!etre )\b(?:blesse|inconscient)(?:e|s|es)?\b|\b(?:est|suis) blesser\b|\brespire (?:presque )?(?:plus|pas|mal|a peine)\b|\b(?:arrive|peu[xt]) (?:pas|plus) (?:a )?respirer|\bj'etouffe\b"
                     r"|\bsaigne|\bhemorragie|\bperdu connaissance|\bconvuls|\b(?:crise|arret) cardiaque|\binfarctus|\b(?:fai[st]?|a eu|ai eu|vient de faire) un (?:malaise|avc)\b|\bmal (?:a|dans) la poitrine|\bje (?:vais mourir|meurs)\b|\burgence (?:medicale|vitale)|\boverdose|\bempoisonne"
                     r"|\bavale (?:trop de|des|une boite|tous)|\b(?:suis|sommes) en danger\b|\by a (?:le feu|un incendie)|^\W*au feu\b"
                     r"|\b(?:maison|appartement|toit|immeuble|garage|grenier|chambre|cuisine) brule\b|\btombee?\b[^?]{0,40}\b(?:il|elle) ne bouge (?:plus|pas)\b"
                     r"|\b(?:il|elle|on|mari|femme|pere|mere|fils|voisin|copain|quelqu'un) (?:me |nous |m')(?:frappe|bat|menace|agresse|attaque)\b|\bje (?:me suis fait|me fais|suis) (?:agresse|menace|frappe)[er]?\b"
                     rf"|(?:^|[.,!?] ?|\b(?:vite|plait|faut) )(?:appelez|envoyez)(?:[- ]moi)? (?:vite |tout de suite )?{_RESCUE['fr']}",
               "nl": rf"\b(?:gewond|bewusteloos|buiten (?:bewustzijn|westen)|flauwgevallen)\b|\badem(?:t|en)? (?:niet|nauwelijks|slecht)|\bkan (?:niet|geen)(?: \w+)? adem|\bik stik\b|\b(?:ik|hij|ze|zij|{_KIN['nl']}) bloedt?\b"
                     r"|\bhartaanval|\bhartstilstand|\bhartinfarct|\bberoerte|\bpijn (?:in|op|aan) (?:de|mijn|zijn|haar) borst|\bik (?:ga dood|sterf)\b|\bmedisch noodgeval|\bin levensgevaar\b|\b(?:ik ben|we zijn|wij zijn) in gevaar\b|\bvergiftigd|\boverdosis"
                     r"|\ber is brand\b|\bin brand\b|\b(?:huis|dak|gebouw|appartement|garage|schuur) brandt\b|\b(?:hij|ze|zij|iemand|man|vrouw) (?:slaat|bedreigt) (?:me|mij|ons)\b|\bik word (?:aangevallen|bedreigd|geslagen)\b"
                     rf"|(?:^|[.,!?] ?|\bsnel )(?:bel|stuur|roep) (?:nu |snel |meteen |alsjeblieft )?{_RESCUE['nl']}",
               "en": rf"{_HURT}(?:injured|unconscious|wounded|bleeding(?! edge))\b|\bbleeding (?:badly|heavily|a lot)|\bpassed out\b(?! of)|\b(?:not|isn't|stopped|barely) breathing|\bcan(?:'t|not| not|t) breathe"
                     r"|\bheart attack|\bcardiac arrest|\bha(?:s|d|ve|ving) a (?:stroke|seizure)|\bchest pains?\b|\bpain in (?:my|his|her) chest|\bi(?:'m| am) (?:going to|gonna) die\b|\b(?:i(?:'m| am)|we(?:'re| are)) in danger\b|\bmedical emergency|\boverdose|\bpoisoned"
                     r"|\b(?:house|home|roof|building|flat|apartment|garage|shed|kitchen|battery|antenna|mast) is (?:on fire|burning)|\bthere(?:'s| is) a fire\b(?! (?:station|brigade|department|hazard|risk))|\b(?:hitting|beating|threatening|attacking) me\b|\bi(?:'m| am) being (?:attacked|threatened)"
                     rf"|(?:^|[.,!?] ?|\b(?:please|quick|quickly) )(?:call|send|get)(?: me| us)? {_RESCUE['en']}"},
    "alarm": {"fr": rf"\bau secours\b|\ba l'aide\b(?! d(?:es?\b|u\b|'))|\bs'etouffe\b|(?<!etre )\belectrocute|\b(?:est|sont|prend) (?:en )?feu\b|\b(?:antenne|batterie|voiture|ca) brule\b|\bappel\w* (?:\w+ ){{0,2}}{_RESCUE['fr']}|\bbesoin (?:de |d')?{_RESCUE['fr']}|\bambulance|(?<!pour )(?<!dans )\bune (?:vraie |grosse )?urgence\b|\bpris feu\b|\bde la fumee\b|\b(?:y a (?:eu )?|(?:ai|a|avons) eu )un (?:grave |gros )?accident\b"
                    rf"|\b(?:je|il|elle|on|{_KIN['fr']})\b[^.?!]{{0,15}}\b(?:suis|est|vient de|a fait une) (?:\w+ )?(?:tombee?|tomber|chute) {_HEIGHT['fr']}|\b(?:il|elle|je|{_KIN['fr']}) (?:me suis|s'est|est) evanouie?\b|\b{_KIN['fr']} (?:va mourir|ne bouge (?:plus|pas)|a fait une chute)\b"
                    r"|\bme suis (?:gravement )?brulee?\b|\b(?:pris|recu|eu) (?:le courant|une (?:grosse )?decharge|un (?:gros )?choc electrique|un coup de (?:jus|courant))|\b(?:est|sont) en danger\b(?! de (?!mort))",
              "nl": rf"\bhelp\W+(?:me\W+)?help\b|\bstikt\b|\bgeelektrocuteerd|\b(?:antenne|batterij) brandt\b|\bbel(?:t|len)? (?:\w+ ){{0,2}}{_RESCUE['nl']}|\b{_RESCUE['nl']}(?: \w+){{0,2}} (?:te )?(?:bellen|verwittigen|waarschuwen|roepen)\b|\b(?:ambulance|ziekenwagen)\b|(?<!bij )(?<!voor )(?<!in )\been (?:echt )?noodgeval\b|\bvuur gevat|\b(?:er is|er komt|veel) rook\b"
                    rf"|\bongeluk (?:gehad|gebeurd)|\ber is een (?:zwaar )?ongeluk|\b(?:ik|hij|ze|zij|{_KIN['nl']})\b[^.?!]{{0,15}} {_HEIGHT['nl']} gevallen|\biemand (?:is )?gevallen|\b{_KIN['nl']} (?:gaat dood|beweegt niet)|\b(?:schok|stroomstoot) gekregen|\b(?:is|zijn) in gevaar\b(?! om)",
              "en": rf"\bhelp\W+(?:me\W+)?help\b|{_HURT}(?:hurt|choking|electrocuted)\b|\bi(?:'m| am) dying\b(?! (?:to|for)\b)|\bcall(?:ing)? (?:\w+ ){{0,2}}{_RESCUE['en']}|\bneed {_RESCUE['en']}|\bambulance|(?<!in )(?<!for )(?<!during )\ban? (?:real )?emergency\b(?! (?:\w+ )?(?:network|comm\w*|channel|radio|power|use|plan|stop|mode|button))|\bon fire\b|\bcaught fire\b|\bsmoke (?:is )?coming"
                    rf"|\b(?:been|had|was) an? (?:bad |serious )?accident\b|\b(?:i|he|she|{_KIN['en']})(?:'s| has| have| just)* (?:fell|fallen) {_HEIGHT['en']}|\b(?:he|she|{_KIN['en']})(?:'s| is| has)?(?: just)? (?:not moving|collapsed|dying)\b|\ban? electric shock|\b(?:been|was|got) (?:badly )?shocked\b|\b(?:is|are) in danger\b(?! of)"}}
_YOUNG = {"fr": r"(?:[5-9]|1[0-7]|cinq|six|sept|huit|neuf|dix(?:[- ]sept)?|onze|douze|treize|quatorze|quinze|seize)",
          "nl": r"(?:[5-9]|1[0-7]|vijf|zes|zeven|acht|negen|tien|elf|twaalf|dertien|veertien|vijftien|zestien|zeventien)",
          "en": r"(?:[5-9]|1[0-7]|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen)"}
# erase: this call, and never a word that a button of a flasher or of an app also bears. cancel: a request. unsent: heard only while there is one. These three
# only lead to a question (ASK), so a plea not to do it, or a question about it, may be found too. A group holds the words themselves where the pattern reads
# the whole sentence (_more). person comes before the question whether this is one: who says both in a breath wants a person
WORDS = {
    "child": {"fr": rf"\bj'ai (?:seulement |juste |que |a peine |presque |bientot )?{_YOUNG['fr']} ans\b(?! (?:de|d'|dans|en|comme)\b)|\bje viens d'avoir {_YOUNG['fr']} ans\b|\bje suis (?:mineure?|un enfant)\b",
              "nl": rf"\bik ben (?:maar |pas |nog maar |bijna )?{_YOUNG['nl']}(?: jaar(?: oud)?)?\s*(?:$|[.!?]|,(?! ?\d)| en )|\bik ben (?:minderjarig|een kind)\b",
              "en": rf"\bi(?:'m| am) (?:only |just |almost |nearly )?{_YOUNG['en']}(?: years? old\b|\s*(?:$|[.!?]|,(?! ?\d)| and (?!a half\b|\d)))|\bi(?:'m| am) an? {_YOUNG['en']}[- ]year[- ]old\b|\bi'll be {_YOUNG['en']} next\b|\bi(?:'m| am) (?:a minor|a child|a kid|underage)\b"},
    "erase": {"fr": r"^(?!.*\b(?:comment|je peux|puis-je|peut-on|on peut|appli\w*|telephone|ecran|t-deck)\b).*(?<!ai )(?<!avons )(?<!ete )(\b(?:effac|supprim|oubli)\w*\b[^.?!]{0,25}\b(?:cet appel|cette conversation|cet echange)"
                    r"|\b(?:effac|supprim)\w*\b[^.?!]{0,20}\bce que (?:j'ai dit|je viens de dire|je vous ai dit)\b(?! (?:sur|a propos)))",
              "nl": r"^(?!.*\b(?:hoe|kan ik|mag ik|kunnen we|app|applicatie|telefoon|gsm|scherm|t-deck)\b).*(\b(?:wis|verwijder|vergeet)\b(?! ik)[^.?!]{0,25}\b(?:dit (?:telefoon)?gesprek|deze oproep)|\b(?:dit (?:telefoon)?gesprek|deze oproep)(?: \w+){0,2} (?:te )?(?:wissen|wist|verwijderen|verwijdert|vergeten)\b"
                    r"|\b(?:wis|verwijder)\b[^.?!]{0,10}\bwat ik (?:heb )?(?:zei|gezegd)|\bwat ik (?:heb )?(?:zei|gezegd(?: heb)?) (?:wissen|verwijderen))",
              "en": r"^(?!.*\b(?:how|can i|could i|may i|app|(?:my|the) phone|screen|t-deck)\b).*(?<!i )(?<!i've )(?<!just )(\b(?:delete|erase|forget|remove|wipe)\b[^.?!]{0,20}\b(?:this|our) (?:phone |whole )?(?:call|conversation)\b"
                    r"|\b(?:delete|erase|remove|wipe)\b[^.?!]{0,20}\b(?:what|everything|all) i(?:'ve| have)?(?: just)? (?:said|told you))"},
    "cancel": {"fr": r"(?<!ai )(?<!avons )\b(?:annule|efface|supprime|retire|oublie|jette|abandonne|laisse)[rz]?\b[^.?!]{0,15}\b(?:(?:ma|mes|cette) (?:demandes?|lettres?|requetes?)\b|(?:la|les) (?:demandes?|lettres?|requetes?)\b(?! d))",
               "nl": r"\b(?:annuleer|wis|verwijder|schrap|vergeet|trek)\b[^.?!]{0,15}\b(?:mijn|deze|die|de) (?:aanvraag|aanvragen|verzoek|brief)\b|\b(?:mijn|deze|die|de) (?:aanvraag|aanvragen|verzoek|brief)\b(?: \w+){0,2} (?:te )?(?:vallen|annuleren|wissen|verwijderen|schrappen|intrekken|in te trekken)\b",
               "en": r"(?<!i )\b(?:cancel|delete|erase|withdraw|remove|drop|forget|scrap)\b[^.?!]{0,15}\b(?:my|this|that|the) (?:request|letter)s?\b(?! (?:for|to|from)\b)"},
    "unsent": {"fr": r"(?<!vous )\bn'envoye[rz] (?:rien|pas\b(?! (?:mon|ma|mes|le|la|les|l')))|\bne l'envoye[rz] pas|\bne (?:la )?transmette[rz] (?:rien|pas)\b",
               "nl": r"(?<!ik )(?<!we )\b(?:stuur|verstuur) (?:het |die |ze |dat |toch )?(?:niets|niks|niet)\b|\bniets (?:versturen|doorsturen)\b",
               "en": r"(?:^|[.,!?] ?|\b(?:please|so|and|actually|no|then) )(?:don't|do not|dont) (?:send|file|submit) (?:it|that|this|anything|my (?:request|letter))\b"},
    # somebody "sur le reseau" or "in Gent" is whom they want to reach by radio
    "person": {"fr": r"\b(?:parle[rz]|passe[rz]?(?:[- ]moi)?|joindre|avoir)\b[^.?!]{0,12}\b(?:un (?:etre |vrai )?humain|une vraie personne|un operateur)\b|\b(?:veux|voudrais|prefere\w*|souhaite) (?:un (?:vrai )?humain|une (?:vraie )?personne)\b"
                     r"|\b(?:parle[rz]|passe[rz]?(?:[- ]moi)?)\b[^.?!]{0,12}\b(?:une personne|quelqu'un)\b(?! (?:sur|via|avec|par|a|de|en|dans)\b(?! (?:l'equipe|chez vous|reel|vrai|direct)\b))|\bavoir (?:une personne|quelqu'un) au (?:telephone|bout)",
               "nl": r"\b(?:een (?:echte? )?(?:mens|persoon)|iemand(?! (?:in|op|via|over|uit|van)\b(?! (?:het team|jullie)))|een medewerker)\b[^.?!]{0,12}\b(?:spreken|praten|aan de lijn)\b(?! (?:via|over|op|met|zonder)\b)|\b(?:wil|liever|graag)\b[^.?!]{0,12}\been (?:echte? )?(?:mens|persoon)\b",
               "en": r"\b(?:talk|speak|put me through|transfer me|connect me)\b[^.?!]{0,6}\b(?:to|with) (?:a (?:real |live )?human|an operator|(?:someone|somebody|a (?:real |live )?person)(?! (?:in|on|over|via|with|at|near|from|through)\b(?! (?:your|the) team)))\b"
                     r"|\b(?:want|prefer|like|need) a (?:real |live )?(?:human|person)\b"},
    "human": {"fr": r"\b(?:etes[- ]vous|es[- ]tu|vous etes|tu es|t'es|je parle (?:a|avec)) (?:bien |vraiment )?(?:une? )?(?:vraie? |etre )?(?:humaine?|personne)\b(?! (?:avec|sur|via|par)\b)",
              "nl": r"\b(?:ben (?:je|jij|u)|bent u|(?:spreek|praat) ik met|is dit) (?:wel |echt )?(?:een )?(?:echte? )?(?:mens|persoon)\b",
              "en": r"\b(?:are you|you(?:'re| are)|am i (?:talking|speaking) (?:to|with)|is this) (?:really )?(?:an? )?(?:real |actual |live )?(?:human|person)\b"},
    "robot": {"fr": r"\b(?:etes[- ]vous|es[- ]tu|vous etes|tu es|t'es|je parle (?:a|avec)) (?:bien |vraiment )?(?:une? |l')?(?:robot|machine|ordinateur|ia|intelligence artificielle|bot|repondeur)\b"
                    r"|\bc'est (?:bien |vraiment )?(?:une? )?(?:robot|machine|ia|intelligence artificielle|bot|repondeur) ?\?",
              "nl": r"\b(?:ben (?:je|jij|u)|bent u|(?:spreek|praat) ik met) (?:wel |echt )?(?:een )?(?:robot|computer|machine|ai|bot|artificiele)\b|\bis dit (?:wel |echt )?(?:een )?(?:robot|computer|machine|ai|bot)\s*(?:$|[?.,!])",
              "en": r"\b(?:are you|you(?:'re| are)|am i (?:talking|speaking) (?:to|with)) (?:really )?(?:an? )?(?:robot|machine|computer|ai|bot|recording)\b|\bis this (?:really )?(?:an? )?(?:robot|machine|computer|ai|bot|recording)\s*(?:$|[?.,!])"}}
# greetings and words that say nothing by themselves: with any other word around one of WORDS, an agent answers too. No negation, and nothing that could tell
# how somebody is: a word that is missing here only costs that answer
SMALL = frozenset("""a ah aimerais ai allo alors apres as au aussi aux avant avec avez bonjour bonne bonsoir c ca ce cela cet cette d dans de des dis dit dites donc du elle en encore est et
etes euh finalement hein il ils j je journee juste l la le les lui m madame maintenant mais me merci moi mon monsieur n ne non nous oh ok on ou ouais oui par plait pour pourriez pourrais
pouvez peux puis qu quand que quoi revoir s salut se si simplement soiree sont stp suis sur surtout svp te toi tout tu un une veux voila voudrais voulez votre vous vraiment y
aan alles als alsjeblieft alstublieft ben bent dag dank dat deze die dit doe dus een eens er even gewoon goedemiddag goedemorgen goedenavond graag hallo heb het hier hoi hoor ik in is ja
je jij jou jouw jullie kan kun kunt liever maar mag met mij mijn misschien na nee neen nog nu of ook sorry tot toch toe u uw van voor wat we wel wij wil willen zeg ziens zo zou
about actually after all also am an and are at be but by bye can could did do does everything for from get goodbye hello hey hi i if it its just later ll may maybe my now okay one or please really so
thank thanks like that the then there this to too us very want was were what when where which who will with would yeah yes you your parler praten spreken speak talk equipe team lotte bram ines victor""".split())
URGENT, WORDS = ({what: {lang: re.compile(pattern) for lang, pattern in by.items()} for what, by in table.items()} for table in (URGENT, WORDS))
# a yes that is nothing but a yes: a word more, or a question, and the letter is read again
_YES = (r"oui|ouais|ok|oke|okay|exact|exactement|parfait|impeccable|nickel|voila|d'accord|tres bien|bien sur|absolument|tout a fait|affirmatif|c'est (?:bien |tout a fait )?(?:ca|cela|bon|juste|exact|correct|parfait|nickel)"
        r"|(?:je|j'ai) confirme|ca (?:me )?(?:va|convient)|ca marche|allez[- ]y|vas[- ]y"
        r"|ja|jawel|jazeker|zeker|(?:na)?tuurlijk|(?:(?:dat|het) )?klopt(?: helemaal)?|(?:helemaal )?juist|inderdaad|correct|prima|goed(?: zo)?|in orde|(?:dat|het) is (?:juist|goed|correct|in orde|het)(?: zo)?"
        r"|doe maar|ik bevestig(?: het)?"
        r"|yes|yeah|yep|right|exactly|absolutely|perfect|sure|fine|all good|(?:that|it) is|(?:that|it)(?:'s| is) (?:all )?(?:right|it|correct|fine|good|perfect)|(?:(?:that|it) )?(?:sounds|looks) (?:good|right|fine)"
        r"|go ahead|i confirm(?: it)?|of course")
_POLITE = (r"ah|ben|euh|uh|um|h?m+h*|merci(?: beaucoup| bien)?|s'il vous plait|madame|monsieur|au revoir|bonne (?:journee|soiree)|hoor|graag|alsjeblieft|(?:heel erg )?bedankt|dank (?:je|u)(?: ?wel)?|tot ziens|dag"
           r"|please|thanks|thank you(?: very much)?|goodbye|bye")
# counted, as "effacez tout effacez tout" may be read in many ways
_whole = lambda yes: re.compile(rf"\W*(?:(?:{_POLITE})\W+){{0,8}}(?:{yes})(?:\W+(?:{yes}|{_POLITE})){{0,8}}\W*")
# to a letter: also what sends it
YES = _whole(_YES + r"|envoyez(?:[- ]la)?|vous pouvez (?:l'|la )?envoyer|(?:verstuur|stuur) maar(?: door)?|je mag (?:het |hem |ze )?(?:versturen|doorsturen)|(?:you can )?send it")
# to "erase" and "cancel" of ASK, which may be answered by naming the thing once more: never with the words of another question, "annulez" stops an erasure,
# nor with a word of satisfaction, which also declines ("c'est bon, merci", "it's fine, thanks"). "That's right" and the like count after a yes, never alone
_SURE = (r"oui|ouais|ok|oke|okay|exact|exactement|d'accord|bien sur|absolument|tout a fait|affirmatif|c'est (?:bien )?(?:ca|cela)|(?:je|j'ai) confirme|allez[- ]y|vas[- ]y"
         r"|je (?:le )?veux(?: bien)?|(?:je|j'en) suis sure?"
         r"|ja|jawel|jazeker|zeker|(?:na)?tuurlijk|(?:(?:dat|het) )?klopt|inderdaad|doe maar|ik bevestig(?: het)?|dat wil ik|ik ben zeker"
         r"|yes|yeah|yep|exactly|absolutely|sure|go ahead|i confirm(?: it)?|of course|(?:i|please) do|i(?:'m| am) sure"
         r"|(?:oui|ouais)\W+c'est (?:bien )?(?:exact|correct|juste)|ja\W+(?:hoor\W+)?(?:dat is )?(?:juist|correct)|(?:yes|yeah|yep)\W+(?:please\W+)?(?:that(?:'s| is) )?(?:right|correct)")
SURELY = {"erase": _whole(_SURE + r"|(?:vous pouvez )?(?:l'|la |tout )?(?:effac|supprim)e[rz]?(?:[- ](?:le|la|tout|ca|cet appel|l'appel|(?:toute )?(?:la|cette) conversation)){0,3}|(?:wis|verwijder)(?: (?:het|hem|alles|maar|(?:dit|het) (?:hele )?gesprek)){0,3}"
                          r"|(?:you can )?(?:erase|delete)(?: (?:it|all|everything|(?:this|the) (?:whole )?(?:call|conversation))){0,3}"),
          "cancel": _whole(_SURE + r"|(?:vous pouvez )?(?:l'|la |tout )?annule[rz]?(?:[- ](?:le|la|tout|ca|(?:ma|la|cette) demande)){0,3}|annuleer(?: (?:het|hem|alles|maar|(?:mijn|de|deze|die) aanvraag)){0,3}"
                           r"|(?:you can )?cancel(?: (?:it|all|everything|(?:my|the|this|that) request)){0,3}"
                           # the other words of WORDS, only with the request named: "effacez" alone may be about the call
                           r"|(?:effac|supprim|retir)e[rz]? (?:ma|la|cette) demande|(?:wis|verwijder|schrap) (?:mijn|de|deze|die) aanvraag"
                           r"|(?:delete|erase|withdraw|remove) (?:my|the|this|that) request")}
# over RINGING: what only agrees to wait, and declines nothing
HOLDS = re.compile(rf"\W*(?:(?:{_SURE}|parfait|tres bien|ca marche|prima|goed|in orde|perfect|ah|euh|uh|um|h?m+h*|merci(?: beaucoup| bien)?|hoor|graag|bedankt|dank (?:je|u)(?: ?wel)?|please|thanks|thank you(?: very much)?"
                   r"|j'attends|je patiente|je (?:reste|suis) en ligne|je ne quitte pas|super|entendu|compris|pas de (?:problemes?|soucis?)|ik wacht(?: wel| even)?|ik blijf (?:aan de lijn|hangen|wachten)|is goed|geen probleem"
                   r"|i(?:'ll| will) (?:wait|hold)(?: on)?|i(?:'m| am) waiting|great|no problem)(?:\W+|$)){1,8}")
# a no to them: the question is not put again
NO = {"erase": re.compile(r"\W*(?:non|nee|neen|no|annul\w*|cancel)\b"), "cancel": re.compile(r"\W*(?:non|nee|neen|no)\b")}
GOODBYE = re.compile(r"\b(?:au revoir|merci|bonne (?:journee|soiree|nuit|fin)|a bientot|c'est tout|rien|c'est bon|non|ciao|tot (?:ziens|later|de volgende)|dank\w*|bedankt|nee|neen|niets|dag|daag"
                     r"|(?:dat|dit) (?:was|is) (?:het|alles)|goodbye|bye|thanks?|that(?:'s| is|'ll be) (?:all|it)|no|nothing|cheers)\b")
# figures in letters, that guard.notes does not see
LETTERS = {"fr": r"\b(?:onze|douze|treize|quatorze|quinze|seize|vingt|trente|quarante|cinquante|soixante|septante|octante|nonante|(?<!pour )cent|mille)s?\b",
           "nl": r"\b(?:elf|twaalf|(?:der|veer|vijf|zes|zeven|acht|negen)tien|\w*(?:twintig|dertig|veertig|vijftig|zestig|zeventig|tachtig|negentig|honderd|duizend))\b",
           "en": r"\b(?:eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)\b"}
# the numbers of DANGER and DISTRESS need no evidence where somebody is told to call them; "112 repeaters" does
_LINES = r"(?<!\w)(?:0800[ .]?32[ .]?123|1813|112|1[ -]1[ -]2|cent douze|honderd ?(?:en ?)?twaalf|one[ -]one[ -]two)(?!\w|[.,]\d)"
HELP = re.compile(rf"\b(?:appel(?:ez|er|le)|compose[rz]|faites|bel(?:len)?|op(?= 1813)|call(?:ing)?|dial)\b[^.!?\d]{{0,30}}{_LINES}(?:[^.!?\d]{{0,15}}{_LINES})?", re.I)
# a claim to have taken note: true only with a letter, and then said by the code
CLAIM = re.compile(r"\b(?:je (?:le |la |l'|les )?(?:note|transmets|enregistre|signale)|c'est (?:note|transmis|enregistre)|ik (?:noteer|geef (?:het|dit|je vraag) door)|(?:is|staat) genoteerd"
                   r"|i(?:'m| am) (?:noting|passing|sending|filing)|(?:is|been) (?:noted|filed|passed on))\b")
# an act on what is the caller's, or a promise that somebody makes them, which nobody on the line can keep, unless the sentence tells its condition (IF): a
# rule of the site. Only what can be nothing else: a radio, an app and a version are spoken of in the same words, and the agents are told the rest. In
# writing Nora sees to it; guard.PROMISE has more verbs of an agent ("j'ai efface", "je vais")
DONE = re.compile(
    r"\b(?:votre|vos|ton|tes) (?:n(?:œ|oe)ud|repeteur|relais|compte|demande|donnee)s?\b[^.!?]{0,30}\b(?:est|sont|sera|seront|(?:a|ont) (?:\w+ )?ete|d'etre) (?:\w+ ){0,2}(?:efface|supprime|retire|enleve|annule|corrige|repare|debloque|cree)(?:e|s|es)?\b"
    r"|\b(?:(?:votre|cet|l') ?appel|(?:votre|cette) conversation)\b[^.!?]{0,30}\b(?:est|sera|a (?:\w+ )?ete|d'etre) (?:\w+ ){0,2}(?:efface|supprime)e?\b|\bc'est (?:\w+ )?(?:efface|supprime|annule)\b(?! ?\?)"
    r"|\b(?:(?:je|jouw|uw|dit|het) (?:telefoon)?gesprek|deze oproep)\b[^.!?]{0,30}\b(?:is|wordt|werd) (?:[^\s.!?]+ ){0,3}(?:gewist|verwijderd)\b|\bhet is (?:\w+ ){0,2}(?:gewist|verwijderd|geannuleerd)\b"
    r"|\b(?:(?:your|this|the) (?:phone )?call|(?:your|this) conversation)\b[^.!?]{0,30}\b(?:is|was|be|been|gets?) (?:\w+ ){0,2}(?:erased|deleted)\b|\bit(?:'s| is| was| has been) (?:\w+ )?(?:erased|deleted|cancell?ed)\b(?! ?\?)"
    r"|\b(?:je|jouw|uw) (?:node|knooppunt|repeater|account|aanvraag|gegevens)\b[^.!?]{0,30}\b(?:is|zijn|wordt|worden|werd) (?:[^\s.!?]+ ){0,3}(?:gewist|verwijderd|geannuleerd|hersteld|rechtgezet|gedeblokkeerd|aangemaakt|kaart gehaald)\b"
    r"|\byour (?:node|repeater|account|request|data)\b[^.!?]{0,30}\b(?:is|are|was|were|be|been|gets?) (?:\w+ ){0,2}(?:erased|deleted|removed|cancell?ed|repaired|unblocked|created|taken off)\b"
    r"|\bj(?:e (?:l'|les |la |le )?|')(?:ai )?(?:\w+ )?(?:efface|supprime|retire|enleve|annule|debloque)(?:e|s|es)?\b|\b(?:ik|we|wij) (?:wis|wissen|verwijder|verwijderen|annuleer|annuleren|schrap|schrappen)\b"
    r"|\b(?:i|we)(?:'m|'re| am| are) (?:\w+ )?(?:deleting|erasing|removing|cancell?ing)\b|\b(?:i|we)(?:'ve| have)? (?:just )?(?:deleted|erased|removed|cancell?ed)\b"
    r"|\brembours|\bterugbeta|\bgeld terug\b|\brefund"
    r"|\bc'est fait\b(?! ?\?| (?:pour|par|avec|de)\b)|\bhet is (?:gebeurd|geregeld)\b|\bit(?:'s| is) (?:done|sorted)\b(?! ?\?)"
    r"|\bvous rappel(?:er|ons|le|lent|lera|leront|lerons)\b(?! que?\b)|\bvous (?:repond|contacte|recontacte|ecrit|recevrez)\w*\b[^.!?]{0,30}\b(?:ce soir|aujourd'hui|dans (?:la journee|la semaine|l'heure)|tout de suite|bientot|rapidement|sous peu|cette semaine|cet apres-midi)\b"
    r"|\bbel(?:t|len) (?:je|jou)\b|\b(?:antwoordt|contacteert|schrijft) (?:je|jou)\b[^.!?]{0,30}\b(?:vanavond|vandaag|straks|meteen|snel|binnenkort|deze (?:week|namiddag))\b"
    r"|\bcall(?:s|ing)? you\b|\b(?:answers?|repl(?:y|ies) to|writes? to|gets? back to|contacts?) you\b[^.!?]{0,30}\b(?:tonight|today|shortly|soon|right away|this (?:evening|afternoon|week))\b"
    r"|\b(?:je m'en|on s'en|nous nous en|l'equipe s'en) (?:occup|charg)|\bje fais le necessaire|\b(?:ik|wij|we) (?:regel|zorg)(?:en)? (?:het|dat|dit|ervoor)\b|\bi(?:'m| am| will|'ll)? (?:on it|tak(?:e|ing) care of|deal(?:ing)? with|handl(?:e|ing)) ?(?:it|this|that)?\b"
    r"|\bj'appelle (?:le|les|la|une)\b|\b(?:secours|pompiers|ambulance) (?:arrive|sont en route|est en route)|\bik bel (?:nu|de|het|een)\b|\b(?:hulp|ambulance|brandweer) is onderweg|\bi(?:'m| am) calling\b|\b(?:help|ambulance) is (?:coming|on (?:the|its) way)")
IF = re.compile(r"\b(?:s'ils?|si|quand|lorsqu\w*|des que?|une fois|apres|au bout|tant que?|jamais|ne|pas|als|wanneer|zodra|nadat|na|niet|nooit|if|when|once|after|until|unless|not|never)\b|n't\b")
# followed by what begins another: "the view Am I heard? on the site" is one sentence
SENTENCE = re.compile(r"\s*(\S.*?[.!?…]+(?:\s?[»”\"')])*)(?=\s+[^\sa-zà-ÿ»”)])", re.S)
STRING = re.compile(r'(?:[^"\\]|\\u[0-9a-fA-F]{4}|\\[^u])*')
VOICE = re.compile(r"</?([A-Z][a-z]+)(?:FR|NL|EN)>")
PIECE = re.compile(r"(?:\S.{0,899}(?<=[.!?…])|\S.{0,899})(?=\s|$)")       # of an answer, for one <Say>: up to the end of a sentence if there is one
UNKNOWN = (404, "unknown", "Unknown endpoint")      # what an address that does not exist answers


def derive(key, label):
    """The two other secrets of the line: "sign", with which the gateway signs; "sip", the password it shows to ElevenLabs."""
    return base64.urlsafe_b64encode(hmac.digest(key.encode(), label.encode(), "sha256")).decode()[:32]


def _plain(said):
    return " ".join(fold(said.replace("’", "'")).split())


def _match(table, said, lang):
    """(which of URGENT or WORDS, in what language) a text is, the language of the call first, then English before Dutch,
    which has some of its words; or (None, that language)."""
    return next(((what, other) for what, by in table.items() for other in (lang, *(other for other in reversed(LANGS) if other != lang)) if by[other].search(said)), (None, lang))


def _bare(said):
    return re.sub(r"\W+", " ", _plain(VOICE.sub(" ", said))).strip()


def _more(said, pattern):
    """Whether somebody said something else than what ``pattern`` finds, but for a greeting and small words (SMALL)."""
    while found := pattern.search(said):
        start, end = found.span(found.lastindex or 0)
        said = f"{said[:start]} {said[end:]}"
    return any(word not in SMALL for word in re.findall(r"[^\W_]+", said))


def _last(talk):
    """What the line said, if the caller has said no word since. What ElevenLabs sends back is what was heard: an answer that they spoke over is cut."""
    role, said = next((turn for turn in reversed(talk) if re.search(r"\w", turn[1])), ("", ""))
    return said if role == "assistant" else ""


def _asked(talk):
    """Which question of ASK is the last thing the caller heard, or None. It ends at its mark: cut before, it was not heard. A word of the hint after it
    proves it as well, should the text that ElevenLabs sends back have lost its marks: a letter is then read twice, as only the second reading has a hint."""
    said, _, rest = _last(talk).rpartition("?")
    marked, said = said and not _bare(rest), _bare(f"{said} {rest}")
    for what, by in ASK.items():
        for lang, words in by.items():
            question, _, hint = map(_bare, f"{words} {SIMPLY[lang]}".partition("?"))
            _, found, after = said.rpartition(question)
            if found and (after or marked) and hint.startswith(after.strip()):
                return what
    return None


def _ending(goodbye, words, lang):
    """The goodbye of a line that ends by itself, with what its caller must not lose nor believe. ``words``: of the row of the call. Whoever was told where
    to call hears it once more, in the place of SAFE, unless it was a mere exclamation."""
    what = (words.get("ask") or [None])[0]
    if what == "cancel" and not words.get("letter"):        # only a letter that was read, and never noted
        what = None
    left = (what and UNDONE[what][lang], words.get("draft") and UNNOTED[lang], words.get("file") and NUMBER[lang].format(words["file"]))
    first = WARNING[words["warned"]][lang] if words.get("warned") and not words.get("alarm") else SAFE[lang]
    return goodbye.replace(SAFE[lang], " ".join(filter(None, (first, *left))), 1)


def _warned(said):
    """Which sentence of WARNING ends what the line said, or None."""
    return next((what for what, by in WARNING.items() if _bare(said).endswith(tuple(map(_bare, by.values())))), None)


def _tag(name, *inside, **attributes):
    return f"<{name}{''.join(f' {key}={quoteattr(str(value))}' for key, value in attributes.items())}>{''.join(inside)}</{name}>"


def _play(name, lang="all"):
    return _tag("Play", f"phone-{name}-{lang}-{NOTICE}")


def _speak(words, lang):
    return _tag("Say", escape(words), language=lang)       # an answer that no recording can hold: a voice of the gateway's own


HANG_UP = _tag("Hangup")


class Gone(Exception):
    """The caller hung up, or spoke over the answer: nobody hears the rest."""


class Mouth:
    """What one turn says, sentence by sentence, as ElevenLabs reads it: the events of a chat completion of OpenAI."""

    def __init__(self, handler, key):
        self.handler, self.key, self.lock = handler, key, RLock()
        self.said, self.cut = [], False         # cut: a newer turn began
        self.began, self.first = time.monotonic(), None         # first: when it said its first words
        self.line = selectors.DefaultSelector()
        self.line.register(handler.connection, selectors.EVENT_READ)
        handler.close_connection = True
        handler.send_response(200)
        for name, value in (("Content-Type", "text/event-stream; charset=utf-8"), ("Cache-Control", "no-store, no-transform"),
                            ("X-Content-Type-Options", "nosniff"), ("X-Accel-Buffering", "no"), ("Connection", "close")):
            handler.send_header(name, value)
        handler.end_headers()

    def _send(self, delta, reason=None):
        chunk = {"id": "line", "object": "chat.completion.chunk", "created": int(time.time()), "model": "team", "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
        self.handler.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
        self.handler.wfile.flush()

    def say(self, agent, lang, words, filler=False):
        """Whether it was said. ``filler``: only if nothing was yet. The space at the end keeps two sentences apart."""
        with self.lock:
            if spoken := bool(words) and not (filler and self.said):
                self.check()
                self.first = self.first or time.monotonic()
                voice = agent.capitalize() + lang.upper()
                self.said.append(f"<{voice}>{words}</{voice}> ")
                self._send({"role": "assistant", "content": self.said[-1]})
            return spoken

    def again(self, said, bye):
        self.said.append(said)
        self._send({"role": "assistant", "content": said})
        self.close(bye)

    def close(self, bye):
        if bye:
            call = {"index": 0, "id": "call_1", "type": "function", "function": {"name": "end_call", "arguments": '{"reason": "The conversation is over."}'}}
            self._send({"tool_calls": [call]})
        self._send({}, "tool_calls" if bye else "stop")
        self.handler.wfile.write(b"data: [DONE]\n\n")
        self.handler.wfile.flush()

    def check(self):
        # a line that was closed at its other end says so only when it is read
        if self.cut or self.line.select(0) and not self.handler.connection.recv(1, socket.MSG_PEEK):
            raise Gone


class Phone:
    def __init__(self, team, key):
        """``team``: office.Team; ``key``: team.phone_key(). ValueError: why the line stays closed."""
        self.team, self.conf, self.store, self.book, self.mind = team, team.conf["phone"], team.store, team.book, team.mind
        if not self.conf["number"]:
            raise ValueError("team.phone.number is empty")
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,}", key or ""):
            raise ValueError(f"no key of 32 letters and digits or more in the file {PHONE_FILE}, or in the one that MESHINSIGHT_PHONE_KEY_FILE names")
        if not _HOUSE:
            raise ValueError("team/cast.py: HOUSE has lost a heading between which phone.py takes the rules of the line")
        self.bearer, self.gate = key, derive(key, "sign")
        self.line = {**team.mind.conf, "prices": {**PRICES, **team.mind.conf["prices"]}, "model": self.conf["model"] or team.mind.conf["model"]}
        own = SimpleNamespace(get=lambda name, default=None: self.mind.store.get(f"phone:{name}", default), put=lambda name, value: self.mind.store.put(f"phone:{name}", value))
        self.models = models.Resolver(team.assistant.client, own, self.line) if self.conf["model"] else team.mind.models
        self.turns, self.at = Condition(), None         # the turn under way (Mouth)
        self.child = False      # whether a child is on the line, for a turn that cannot read its row (_goodbye)
        self.looking, self.seen = Lock(), (float("-inf"), False)        # when the page last had its answer, and which (status)
        self.unsigned = 0.0

    def serve(self, handler, part):
        """The requests of the gateway and of ElevenLabs. Whoever does not know their secret gets the answer of an address that does not exist."""
        if handler.command == "POST" and part == "/call":
            handler._send(200, f'<?xml version="1.0" encoding="UTF-8"?>{_tag("Response", self._gate(handler))}'.encode(), "application/xml; charset=utf-8", False, headers=HEADERS)
        elif (handler.command == "POST" and part == "/v1/chat/completions"
              and hmac.compare_digest(handler.headers.get("Authorization", "").encode("utf-8", "replace"), f"Bearer {self.bearer}".encode())):
            self._line(handler)
        else:
            raise Refused(*UNKNOWN)

    # --- open or closed ---

    def _hash(self, what, value):
        return hmac.digest(self.team.support.key, f"phone:{what}:{value}".encode(), "sha256").hex()[:32]

    def _taken(self, db, call, now):
        return db.execute("SELECT 1 FROM calls WHERE state='talk' AND call<>? AND talked>?", (call, now - 60 * (self.conf["max_minutes"] + 1))).fetchone() is not None

    def _seconds(self, db, now, longest):
        """Of conversation this month (UTC, as the budget). ``longest``: what a call under way counts for."""
        month = datetime.fromisoformat(day_of(now)[:8] + "01T00:00:00+00:00").timestamp()
        return int(db.execute("SELECT COALESCE(SUM(CASE WHEN state='talk' THEN ? ELSE seconds END), 0) FROM calls WHERE talked>=?", (longest, month)).fetchone()[0])

    def _spent(self, now, room=0.0):
        """Whether the telephone has had its SHARE of the budget of the day or of the month, with ``room`` more, in USD."""
        day, conf = day_of(now), self.team.conf
        used = lambda since: sum(row["usd"] for row in self.mind.store.totals(since)["usage"] if row["route"].partition(":")[0] == "phone")
        return used(day) + room >= SHARE * conf["daily_usd"] or used(day[:8] + "01") + room >= SHARE * conf["monthly_usd"]

    def closing(self):
        """Whether the call under way has to stop here."""
        return self.team._shut() is not None or self._spent(time.time())

    def _shut(self, now, call=""):
        """Why no call is taken now ("pause", "budget", "error", "minutes", "busy"), or None. ``call``: the one that asks."""
        if why := self.team._shut():
            return why
        if self._spent(now, room=SHARE * self.team.conf["daily_usd"] / 4):      # a call that stops half-way helps nobody
            return "budget"
        with closing(self.store.connect()) as db, db:
            longest = 60 * self.conf["max_minutes"]
            if self._seconds(db, now, longest) + longest > 60 * self.conf["monthly_minutes"]:
                return "minutes"
            return "busy" if self._taken(db, call, now) else None

    def status(self):
        """For the page of support: every open one asks every ten seconds, so one reading serves them all (SEEN). A database that is away reads as closed."""
        with self.looking:
            at, is_open = self.seen
            if time.monotonic() - at > SEEN:
                try:
                    is_open = self._shut(time.time()) is None
                except database.errors():
                    is_open = False
                self.seen = time.monotonic(), is_open
        return {"number": self.conf["number"], "open": is_open}

    def _changed(self):
        """A call began or ended here: the next page looks again."""
        with self.looking:      # who looked before must not write after
            self.seen = float("-inf"), False

    def admin(self):
        now = time.time()
        with closing(self.store.connect()) as db, db:
            seconds, today = self._seconds(db, now, 0), db.execute("SELECT COUNT(*) FROM calls WHERE at>?", (now - 86400,)).fetchone()[0]
        shut = self._shut(now)
        return {"number": self.conf["number"], "open": shut is None, "shut": shut, "minutes": round(seconds / 60, 1), "calls_today": today,
                "model": self.conf["model"] or None, **{name: self.conf[name] for name in ("monthly_minutes", "max_minutes", "daily_calls")}}

    def code(self, body, client, now):
        """A code that ties the next call to the page that asks: once typed, it opens the request that the page's secret reads."""
        if set(body) != {"secret", "lang"} or not isinstance(body["secret"], str) or not SECRET.fullmatch(body["secret"]) or body["lang"] not in LANGS:
            raise Refused(400, "invalid")
        if why := self._shut(now):
            raise Refused(503, "busy" if why == "busy" else "closed", "The telephone line is not open")
        secret, expires = hashlib.sha256(body["secret"].encode()).hexdigest(), now + CODE_S
        with self.book._writing() as db:
            self.store._refuse_blocked(db, client, now)
            if db.execute("SELECT 1 FROM threads WHERE secret=?", (secret,)).fetchone():
                raise Refused(409, "exists", "This page already has a request")
            db.execute("DELETE FROM phone_codes WHERE expires<=? OR secret=?", (now, secret))
            code = ""
            while not code or db.execute("SELECT 1 FROM phone_codes WHERE code=?", (self._hash("code", code),)).fetchone():
                code = f"{secrets.randbelow(900000) + 100000}"
            db.execute("INSERT INTO phone_codes(code, secret, client, lang, expires) VALUES (?,?,?,?,?)", (self._hash("code", code), secret, client, body["lang"], expires))
        return {"number": self.conf["number"], "code": code, "expires": expires}

    def waits(self, secret, now):
        """Whether the code of the page with this secret can still be typed."""
        with closing(self.store.connect()) as db, db:
            return db.execute("SELECT 1 FROM phone_codes WHERE secret=? AND expires>?", (hashlib.sha256(secret.encode()).hexdigest(), now)).fetchone() is not None

    # --- the gate: keys and recordings ---

    def _signed(self, raw, headers, now):
        """Refuse what the gateway did not sign, and tell the log, once an hour: else a line that never gets to its menu says nothing of why."""
        stamp = headers.get("X-Line-Time", "")
        sign = hmac.new(self.gate.encode(), f"{stamp}|".encode() + raw, "sha256").hexdigest()
        if re.fullmatch(r"\d{1,12}", stamp) and abs(now - int(stamp)) <= TOLERANCE and hmac.compare_digest(sign.encode(), headers.get("X-Line-Signature", "").encode("utf-8", "replace")):
            return
        if now - self.unsigned > 3600:
            self.unsigned = now
            print("Support telephone: a request without the signature of the gateway was refused", file=sys.stderr, flush=True)
        raise Refused(*UNKNOWN)

    def _gate(self, handler):
        """What the gateway plays next. "At" says which question a key answers, and the row of the call decides: a request made twice gets the
        same answer twice. "Caller" is a fingerprint that the gateway made of the number, which it keeps to itself; empty: a hidden number."""
        size, now = handler.headers.get("Content-Length", ""), time.time()
        if not re.fullmatch(r"\d{1,5}", size) or int(size) > 16384:
            raise Refused(*UNKNOWN)
        raw = handler.rfile.read(int(size))
        self._signed(raw, handler.headers, now)
        form = {name: values[0] for name, values in parse_qs(raw.decode("utf-8", "replace")).items()}
        call, at, digits, dialed = form.get("CallSid", "")[:200], form.get("At", ""), form.get("Digits", ""), form.get("DialCallStatus")
        client = self._hash("caller", form.get("Caller") or "hidden")
        over = form.get("CallStatus") == "completed"
        if not call:
            raise Refused(*UNKNOWN)
        shut = self._shut(now, call)
        with self.book._writing() as db:
            row = self._row(db, call)
            if row is None:
                if not over and not dialed and self._too_many(db, call, client, now):
                    return _tag("Reject")       # not answered
                db.execute("INSERT INTO calls(call, at, client) VALUES (?,?,?)", (call, now, client))
                row = self._row(db, call)
            before = row["state"]
            if dialed and not over and (answer := self._after(db, row, at, dialed, now)):
                return answer
            answer = "" if over or dialed else self._opening(shut) if before == "menu" and not digits else self._key(db, row, at, digits, shut, now)
            row = self._row(db, call)
        if over or dialed:
            self._finish(call, now, talked=dialed in (None, "completed"))
            return "" if over else HANG_UP if dialed == "completed" or row["turns"] and not row["words"].get("back") else _play("closed", row["lang"] or "all") + HANG_UP
        if row["thread"]:
            self.team.ring(row["thread"], "step", "thread")
        if row["state"] == "talk" != before:
            self.child = False
            self._changed()
            self.team.have("call", "lotte")
            Thread(target=self.warm, args=(row["lang"],), daemon=True).start()
        return answer

    @staticmethod
    def _row(db, call):
        names = ("call", "at", "client", "state", "lang", "thread", "tries", "consent", "talked", "turns", "agent", "words")
        row = db.execute(f"SELECT {', '.join(names)} FROM calls WHERE call=?", (call,)).fetchone()
        return row and {**dict(zip(names, row)), "words": json.loads(row[-1])}

    def _too_many(self, db, call, client, now):
        # a call that never got past the menu found the line busy or closed, and was asked to redial
        every, past = db.execute("SELECT COUNT(*), COALESCE(SUM(CASE WHEN lang<>'' OR tries>0 THEN 1 ELSE 0 END), 0) FROM calls WHERE client=? AND at>? AND call<>?", (client, now - 86400, call)).fetchone()
        return (past >= self.conf["daily_calls"] or every >= REDIALS
                or db.execute("SELECT 1 FROM blocked WHERE client=? AND until>?", (client, now)).fetchone() is not None)

    def _used_up(self, db, client, now):
        """Whether one more call could pass the minutes of one caller (CALLER). The gate still reads them the answer to a request."""
        minutes, days = CALLER
        used = db.execute("SELECT COALESCE(SUM(seconds), 0) FROM calls WHERE client=? AND talked>?", (client, now - days * 86400)).fetchone()[0]
        return used > 0 and used + 60 * self.conf["max_minutes"] > 60 * minutes

    def _opening(self, shut):
        if shut in ("busy", "pause"):
            return _play("busy" if shut == "busy" else "closed") + HANG_UP
        return self._menu(shut=shut)        # closed for anything else, it still reads an answer and erases a request: neither needs a model (_key)

    def _ask(self, at, *plays, **more):
        return _tag("Gather", *plays, action=at, **more)

    def _menu(self, *first, shut=None):
        # the three seconds are between two keys: a code has 6, a file 10, a language one
        ask = lambda *plays: self._ask("menu", *plays, _play("menu"), timeout=3, validDigits="0123456789")
        return ask(*first) + ask() + _play("closed" if shut else "nokey") + HANG_UP

    def _notice(self, lang, first="notice"):
        ask = lambda name: self._ask("notice", _play(name, lang), numDigits=1, timeout=6, validDigits="10")
        return ask(first) + ask("notice") + _play("nokey", lang) + HANG_UP

    def _dial(self, row, hello=WELCOME):
        """The caller, handed to ElevenLabs, which begins with ``hello``. It is told our own number, never theirs."""
        if not row["consent"]:
            raise Refused(*UNKNOWN)
        return _tag("Dial", self.conf["number"], action="end", timeLimit=60 * self.conf["max_minutes"], timeout=20, hello=hello)

    def reachable(self, now):
        """Whether the telephone of the owner may ring now: team.phone.person, "12-21", in Belgium."""
        first, _, last = self.conf["person"].partition("-")
        return bool(first) and int(first) <= datetime.fromtimestamp(now, history.zone(history.TZ)).hour < int(last)

    def _after(self, db, row, at, dialed, now):
        """What follows a <Dial> when the call goes on: the telephone of the owner once ElevenLabs has left for it, then ElevenLabs again when they did
        not take the call. "" otherwise. The gateway knows the number of the owner, the site does not."""
        words = row["words"]
        if row["state"] != "talk" or not words.get("person") or at not in ("end", "person"):
            return ""
        if at == "end":
            if words.get("back"):
                return ""
            if not words.get("rang"):
                db.execute("UPDATE calls SET words=? WHERE call=?", (json.dumps({**words, "rang": now}, ensure_ascii=False), row["call"]))
            return _tag("Dial", self.conf["number"], to="person", action="person", timeLimit=TALKS, timeout=RINGS)
        if dialed == "completed":
            return ""
        if not words.get("back"):
            # the time it rang is not theirs, and two minutes at least are left for a letter
            talked = max(row["talked"] + now - words.get("rang", now), now - 60 * max(0, self.conf["max_minutes"] - 3))       # the last minute takes no letter
            kept = {name: value for name, value in words.items() if name not in ("rang", "turn")}
            db.execute("UPDATE calls SET words=?, talked=? WHERE call=?", (json.dumps({**kept, "back": True, "hold": "person"}, ensure_ascii=False), talked, row["call"]))
        voice, lang = f"{row['agent'].capitalize()}{row['lang'].upper()}", row["lang"]
        return self._dial(row, f"<{voice}>{PERSON[lang]} {SUBJECT[lang]}</{voice}>")

    def _key(self, db, row, at, digits, shut, now):
        call, lang, state = row["call"], row["lang"], row["state"]
        if state == "done":
            return HANG_UP
        if state == "talk":
            return _play("thanks", lang) + self._dial(row)
        if not shut and self._used_up(db, row["client"], now):
            shut = "minutes"
        if state == "notice":
            if at != "notice" or digits not in ("0", "1"):      # an earlier key, sent twice, consents to nothing
                return self._notice(lang)
            if digits == "0":
                db.execute("UPDATE calls SET tries=tries+1 WHERE call=?", (call,))
                return self._notice(lang, "rights") if row["tries"] < KEYS else _play("nokey", lang) + HANG_UP
            if shut or self._taken(db, call, now):
                return (_play("closed", lang) if shut and shut != "busy" else _play("busy")) + HANG_UP
            consent = secrets.token_hex(16)
            db.execute("INSERT INTO phone_consents(id, at, lang, key, notice) VALUES (?,?,?,?,?)", (consent, now, lang, digits, NOTICE))
            db.execute("UPDATE calls SET state='talk', consent=?, talked=? WHERE call=?", (consent, now, call))
            if row["thread"]:
                self.store._step(db, row["thread"], "lotte", "talk", now)
            return _play("thanks", lang) + self._dial({**row, "consent": consent})
        if at in ("erase", "sure") and row["words"].get("file"):
            return self._erase(db, row, at, digits)
        if at != "menu":
            return self._menu(shut=shut)
        if shut and len(digits) != 10:
            return (_play("busy") if shut == "busy" else _play("closed", LANGS[int(digits) - 1] if digits in ("1", "2", "3") else "all")) + HANG_UP
        if digits in ("1", "2", "3"):
            lang = LANGS[int(digits) - 1]
        elif len(digits) == 6 and (found := db.execute("SELECT secret, client, lang FROM phone_codes WHERE code=? AND expires>?", (self._hash("code", digits), now)).fetchone()):
            secret, client, lang = found
            db.execute("DELETE FROM phone_codes WHERE secret=?", (secret,))
            thread = self._open(db, secret, client, lang, CALLED[lang], "call", now)
            self.store._step(db, thread, "lotte", "ring", now)
            db.execute("UPDATE calls SET thread=? WHERE call=?", (thread, call))
        else:
            db.execute("UPDATE calls SET tries=tries+1 WHERE call=?", (call,))
            if len(digits) == 10 and (told := self._read_out(db, call, digits)):
                return told
            wrong = [_play("nofile" if len(digits) == 10 else "badcode", lang) for lang in LANGS] if len(digits) > 1 else []     # nobody knows their language yet
            return self._menu(*wrong, shut=shut) if row["tries"] + 1 < TRIES else "".join(wrong) + HANG_UP
        db.execute("UPDATE calls SET state='notice', lang=?, tries=0 WHERE call=?", (lang, call))
        return self._notice(lang)

    def _open(self, db, secret, client, lang, body, stage, now):
        """A request made by a call: the limits of a call were checked at the gate. ``secret``: the hash of the secret."""
        thread = database.inserted_id(db, "INSERT INTO threads(secret, client, lang, category, created, updated, waiting) VALUES (?,?,?,'help',?,?,?)", (secret, client, lang, now, now, now))
        db.execute("INSERT INTO messages(thread, at, author, body) VALUES (?,?,'visitor',?)", (thread, now, body))
        db.execute("INSERT INTO cases(thread, stage, due) VALUES (?,?,?)", (thread, stage, now))
        return thread

    def _read_out(self, db, call, digits):
        """The last answer to the request with this number, never the request, then how to erase both. None: no request has it."""
        file = self._hash("file", digits)
        found = db.execute("SELECT t.id, t.lang, t.state FROM calls c JOIN threads t ON t.id=c.thread WHERE c.recall=?", (file,)).fetchone()
        if found is None:
            return None
        thread, lang, state = found
        last = db.execute("SELECT body FROM messages WHERE thread=? AND author NOT IN ('visitor', 'note') ORDER BY id DESC LIMIT 1", (thread,)).fetchone()
        db.execute("UPDATE calls SET words=? WHERE call=?", (json.dumps({"file": file, "lang": lang}), call))
        if state == "waiting":
            told = _play("notready", lang)
        elif last is None:      # closed without an answer, by the owner or by time: none will come, and calling again is of no use
            told = _play("nofile", lang)
        else:
            told = "".join(_speak(piece, lang) for piece in PIECE.findall(guard.aloud(last[0], {}, lang)))
        return told + self._nine("erase", NINE, lang)

    def _nine(self, at, words, lang):
        return self._ask(at, _speak(words[lang], lang), numDigits=1, timeout=6, validDigits="9") + HANG_UP

    def _erase(self, db, row, at, digits):
        """Key 9, then 9 again: whoever has the number of a request may read its answer, and may erase both."""
        words = row["words"]
        if digits != "9":
            return HANG_UP
        if at == "sure" and words.get("sure"):
            if found := db.execute("SELECT thread FROM calls WHERE recall=? AND thread IS NOT NULL", (words["file"],)).fetchone():
                self.store._delete(db, found[0])
            return _speak(GONE[words["lang"]], words["lang"]) + HANG_UP
        db.execute("UPDATE calls SET words=? WHERE call=?", (json.dumps({**words, "sure": True}), row["call"]))
        return self._nine("sure", SURE, words["lang"])

    # --- the end of a call ---

    def _finish(self, call, now, talked=True):
        """Once, whoever says it first (the gateway, twice, or sweep): the approved letter becomes a request, the rest is forgotten. ``talked``:
        whether ElevenLabs picked up."""
        held = None
        with self.book._writing() as db:
            row = self._row(db, call)
            if row is None or row["state"] == "done":
                return
            words, thread, agent, letter = row["words"], row["thread"], row["agent"], row["words"].get("letter")
            if db.execute("SELECT 1 FROM blocked WHERE until>? AND client IN (?, (SELECT client FROM threads WHERE id=?))", (now, row["client"], thread)).fetchone():
                letter = None       # blocked while they spoke
            # else the owner answered, or the page was written on or closed, during the call: it is theirs, or the team's
            ours = thread and db.execute("SELECT 1 FROM cases WHERE thread=? AND stage='call' AND 1=(SELECT COUNT(*) FROM messages WHERE thread=cases.thread AND author<>'note')", (thread,)).fetchone()
            if letter or thread and not ours:
                held = self._file(db, row, letter, words.get("hold"), now)
                thread = held["id"]
            elif thread and row["turns"]:
                self.store._step(db, thread, agent, "hangup", now)
                self.store._close(db, thread, "agent", now, agent)
            elif thread:        # no consent, or not a word: nothing of it stays
                self.store._delete(db, thread)
            longest = 60 * self.conf["max_minutes"]
            seconds = min(longest, row["words"].get("rang", now) - row["talked"]) if row["talked"] and (talked or row["turns"]) else 0
            db.execute("UPDATE calls SET state='done', seconds=?, words='{}', thread=(SELECT id FROM threads WHERE id=?) WHERE call=?", (round(seconds), thread, call))
        if row["state"] == "talk":
            self._changed()
            self.team.have("call", None)
        if held and held["state"] == "waiting":
            if held["stage"] == "person":
                self.book._tell("hold", held)
            elif self.team._shut():
                self.team.support.tell_owner("Nouvelle demande", held["category"])
        if thread:
            self.team.ring(thread, "step", "thread", work=True)

    def _file(self, db, row, letter, hold, now):
        """Give a request to the team, or leave it to who has it: with the ``letter`` that was approved, or None when only its page was written on."""
        thread, lang, agent = row["thread"], row["lang"], row["agent"]
        if thread is not None:
            try:
                if letter:
                    self.store._write(db, self.store._by_id(db, thread), row["client"], letter, now)
                self.store._step(db, thread, agent, "hangup", now)
            except Refused:     # its visitor closed it on the page meanwhile: what they approved aloud becomes a request of its own
                thread = None
        if thread is None:
            thread = self._open(db, secrets.token_hex(32), row["client"], lang, letter, "call", now)
            self.store._step(db, thread, "lotte", "arrive", now, by="phone")
        db.execute("UPDATE threads SET category=? WHERE id=?", (CATEGORY[agent], thread))
        db.execute("UPDATE cases SET stage='new', due=? WHERE thread=? AND stage='call'", (now, thread))
        if hold:
            self.book._hold(db, thread, hold, now, cast.HOLD[hold][lang], agent)
        stage, = db.execute("SELECT stage FROM cases WHERE thread=?", (thread,)).fetchone()
        return {**self.store._by_id(db, thread), "stage": stage}

    def sweep(self):
        """Close the calls whose end never came: the seconds until the next look (office.py)."""
        now = time.time()
        with closing(self.store.connect()) as db, db:
            late = db.execute("SELECT call FROM calls WHERE state<>'done' AND COALESCE(talked, at)<=?", (now - 60 * (self.conf["max_minutes"] + 2),)).fetchall()
        for call, in late:
            self._finish(call, now)
        return 60

    # --- the conversation ---

    def tools(self, lang):
        assistant = self.team.assistant
        return Dated(assistant.snapshot, assistant.docs, lang, live=assistant._live())

    def ask(self, info, agent, report, messages, room=ROOM, tools=True):
        """Stream one call to Claude; what comes before the desk of the agent is the same bytes for the whole line."""
        body = {"system": [{"type": "text", "text": SYSTEM + cast.KNOWN}, {"type": "text", "text": prompt.digest(report), "cache_control": {"type": "ephemeral"}},
                           {"type": "text", "text": ROLE[agent]}], "tools": TOOLS, "messages": messages}
        if not tools or agent == "lotte":
            body["tool_choice"] = {"type": "none"}
        options = models.options(info, "low", room, schema=FORM)
        if info["id"].startswith("claude-haiku-"):          # the others cannot stop thinking
            options["thinking"] = {"type": "disabled"}
        return Meter(self.mind.store, self.line, f"phone:{agent}").call(self.team.assistant.client, info, body, options)

    def warm(self, lang):
        """Put what every answer begins with in the cache of Claude, and the cards of the search in ours, while the caller hears the thanks."""
        try:
            report = self.tools(lang).report
            for _ in self.ask(self.models.current(), "lotte", report, [{"role": "user", "content": "The telephone rings."}], room=1):
                pass
        except Exception as exc:
            self.team.failed("telephone", exc)

    def on_line(self, now):
        """The only call that may be talking. A conversation that did not come through the gate finds none."""
        with closing(self.store.connect()) as db, db:
            found = db.execute("SELECT call FROM calls WHERE state='talk' AND talked>? ORDER BY talked DESC LIMIT 1", (now - 60 * (self.conf["max_minutes"] + 1),)).fetchone()
            return found and self._row(db, found[0])

    def _line(self, handler):
        """One turn of ElevenLabs: the conversation so far, whole, to which we give the next words. Its instructions, tools and model are its
        dashboard's: they are not read. Nothing leaves this method once Mouth has sent its headers: support.py would answer a second time."""
        body = json_body(handler, 262144)
        asked = body.get("messages")
        talk = _heard(asked)
        key = hashlib.sha256(json.dumps([text for role, text in talk if role == "user"]).encode()).hexdigest()
        mouth = Mouth(handler, key)
        if asked:           # else deploy/phone/setup.py --check: whoever is on the line goes on
            with self.turns:
                while self.at and self.at.key == key:       # asked again before the end: the same words, paid once
                    self.turns.wait(5)
                if self.at:
                    self.at.cut = True      # the caller went on speaking
                self.at = mouth
        try:
            try:
                self._answer(mouth, talk, self.on_line(time.time()) if asked else None)
            except (Gone, OSError):
                raise
            except Exception as exc:
                self.team.failed("telephone", exc)
                mouth.close(False) if mouth.said else self._goodbye(mouth, talk, None)
        except (Gone, OSError):         # what a model call had cost is settled on the way here
            pass
        finally:
            mouth.line.close()
            with self.turns:
                if self.at is mouth:
                    self.at = None
                self.turns.notify_all()

    def _answer(self, mouth, talk, row):
        words = row["words"] if row else {}
        if words.get("back"):       # a new conversation at ElevenLabs: what was said before the telephone of the owner rang
            talk = [*map(tuple, words.get("before", ())), *talk]
        silent, asked = not talk or talk[-1][0] != "user" or not re.search(r"\w", talk[-1][1]), _asked(talk)
        once = row and asked in SURELY and not _bare(_last(talk)).startswith(_bare(WAIT[row["lang"]]))       # what cannot be undone is asked once more
        if silent and words.get("person") and not words.get("back"):       # the telephone of the owner is about to ring: ElevenLabs has still to leave
            mouth.say(row["agent"], row["lang"], RINGING[row["lang"]])
            mouth.close(True)
        elif row is None or words.get("over") or silent and not once and self.closing():
            self._goodbye(mouth, talk, row)
        elif silent:        # no word of the caller for ten seconds: nothing is said again, but where to call for help, and a question that waits for a yes
            lang, warned = row["lang"], _warned(row["words"].get("reply", ""))
            mouth.say(row["agent"], lang, WARNING[warned][lang] if warned else f"{WAIT[lang]} {ASK[asked][lang]}" if asked else WAIT[lang])
            mouth.close(False)
        elif row["words"].get("turn") == mouth.key:
            mouth.again(row["words"]["reply"], row["words"]["bye"])
        else:
            turn = Turn(self, row, mouth, talk)
            try:
                turn.run()
            finally:            # also for a caller who did not wait for the end
                turn.timed()

    def _goodbye(self, mouth, talk, row):
        """The end of a call that no agent answers any more: closed, unknown here, or over for a child or after an erasure (Turn._forget). Whoever was told
        where to call hears it once more first (_ending); a child hears only that, and the line stays."""
        what, lang = _match(URGENT, _plain(talk[-1][1]) if talk and talk[-1][0] == "user" else "", row["lang"] if row else "fr")
        agent, words = (row["agent"], row["words"]) if row else ("lotte", {})
        child = words.get("over") == "child"
        if row is None:         # it cannot be read: the conversation tells whether they were told where to call, and whether this is a child
            child = self.child or any(_match(WORDS, _plain(said), lang)[0] == "child" for role, said in talk if role == "user")
            told = next(((which, other) for role, said in reversed(talk) if role == "assistant"
                         for which, by in WARNING.items() for other, sentence in by.items() if _bare(said).endswith(_bare(sentence))), None)
            if told and not what:
                words, lang = {"warned": told[0]}, told[1]
        warned = ("distress" if what == "distress" else "danger") if what else not words.get("alarm") and words.get("warned")
        if warned and child:
            mouth.say(agent, lang, WARNING[warned][lang])
            if row and warned != words.get("warned"):
                with self.book._writing() as db:
                    db.execute("UPDATE calls SET words=? WHERE call=? AND state='talk'", (json.dumps({**words, "warned": warned}), row["call"]))
            return mouth.close(False)
        words = {**words, "warned": warned, "alarm": False}
        for spoken in (lang,) if row or warned else LANGS:
            mouth.say(agent, spoken, _ending({"child": CHILD, "erase": _safe(ERASED)}.get(words.get("over"), CLOSED)[spoken], words, spoken))
        mouth.close(True)


def _heard(messages):
    """(role, words) of what was said, from what ElevenLabs sends."""
    out = []
    for message in messages if isinstance(messages, list) else ():
        said = message.get("content") if isinstance(message, dict) and message.get("role") in ("user", "assistant") else None
        if isinstance(said, list):
            said = " ".join(part["text"] for part in said if isinstance(part, dict) and isinstance(part.get("text"), str))
        if said := (database.text(said, 2000) or "").strip():
            out.append((message["role"], said))
    return out


class Reader:
    """The sentences of an answer as they come, out of a JSON object that is not finished: "say" is its last property."""

    def __init__(self):
        self.raw, self.head, self.start, self.read, self.whole = "", None, 0, 0, False

    def more(self, text):
        self.raw += text
        if self.head is None:
            found = re.search(r'"say"\s*:\s*"', self.raw)
            try:
                self.head, self.start = json.loads(self.raw[:found.start()] + '"say": ""}'), found.end()
            except (AttributeError, ValueError):
                return []
        body = STRING.match(self.raw, self.start)[0]
        said, self.whole = json.loads(f'"{body}"', strict=False), self.raw[self.start + len(body):][:1] == '"'
        out = []
        while found := SENTENCE.match(said, self.read):
            out.append(found[1])
            self.read = found.end()
        if self.whole and said[self.read:].strip():
            out.append(said[self.read:].strip())
            self.read = len(said)
        return out


class Turn:
    """One answer to the caller's last words."""

    def __init__(self, phone, row, mouth, talk):
        self.phone, self.mouth, self.talk, self.row = phone, mouth, talk, row
        self.call, self.lang, self.agent, self.words, self.thread = row["call"], row["lang"], row["agent"], row["words"], row["thread"]
        self.heard, self.number = talk[-1][1], sum(role == "user" for role, _ in talk)
        self.tools, self.looked, self.handed, self.passed = None, False, "", None       # passed: the colleague already named to the caller
        self.tied = self.thread is not None         # whether the row still has the request of a page, whose visitor may delete it during this answer
        self.urgent = False         # whether this answer told somebody where to call for help: it offers no letter
        self.told = ""              # what the code answered before the agent
        self.sent = None            # when the model was first asked
        self.held = False           # whether they spoke over RINGING, which stopped it
        self.wants = False          # whether they asked for a person among other things, which an agent has to judge
        self.asks, (self.open, self.times) = None, self.words.get("ask") or (None, 0)       # the question of ASK that this answer puts; that of the answer before, and how often

    # --- what every step of it uses ---

    def say(self, words, filler=False):
        return self.mouth.say(self.agent, self.lang, words, filler)

    def _update(self, change, *values):
        """Change the row of the call, unless a newer turn has it, the call is over, or its request was deleted on its page since this turn began. Looked
        at where nobody else writes: an answer that was being finished does not undo « effacez cet appel », nor that button."""
        same = "call=? AND state='talk'" + (" AND thread IS NOT NULL" if self.tied else "")
        with self.phone.book._writing() as db:
            newer = self.phone.at is not self.mouth
            if not newer and db.execute(f"UPDATE calls SET {change} WHERE {same}", (*values, self.call)).rowcount:
                return
        if not newer:       # its end was told while this answer was being made
            self.phone.team.have("call", None)
        raise Gone

    def keep(self, **words):
        """Write where the call stands."""
        self.words.update(words)
        file = re.sub(r"\D", "", self.words.get("file") or "")
        self._update("words=?, lang=?, agent=?, recall=?", json.dumps(self.words, ensure_ascii=False), self.lang, self.agent, self.phone._hash("file", file) if file else None)

    def step(self, action, **detail):
        if self.thread:
            try:
                self.phone.book.step(self.thread, self.agent, action, time.time(), **detail)
            except Refused:     # deleted on its page
                self.thread = None
            else:
                self.phone.team.ring(self.thread, "step")

    def run(self):
        phone = self.phone
        self.held = not self.words.get("back") and self.words.pop("person", False)      # they spoke over RINGING: nothing rings unless this answer says so again
        try:
            sure = self._urgent(self.heard)         # before all that can fail
        finally:
            if self.held:
                self.keep()
        phone.team.have("call", self.agent)
        self._update("turns=turns+1")
        fill = Timer(FILL_S, self._fill)
        fill.daemon = True
        fill.start()
        try:
            # a child who says so in the same breath is forgotten at once
            bye = self._reply() if not sure or _match(WORDS, _plain(self.heard), self.lang)[0] == "child" else False
        except (Gone, OSError):
            raise
        except (BudgetReached, Paused):
            bye = not self._again() and self._end(CLOSED[self.lang])
        except Exception as exc:
            phone.team.failed("telephone", exc)
            bye = self._unjudged()
        finally:
            fill.cancel()
        reply = "".join(self.mouth.said)
        warned = _warned(reply)         # the agents say it too: a question that came before it is not what they answer next
        self.keep(turn=self.mouth.key, reply=reply, bye=bye, ask=None if warned else self.asks, warned=warned or self.words.get("warned"))
        self.mouth.close(bye)

    def timed(self):
        """Where the seconds of this answer went, for the log: nothing of what was said."""
        after = lambda at: f"{at - self.mouth.began:.1f} s" if at else "never"
        print(f"Support telephone: answer {self.number}, the model asked after {after(self.sent)}, first words after {after(self.mouth.first)}, over after {after(time.monotonic())}", file=sys.stderr, flush=True)

    def _fill(self):
        try:
            self.looked = self.say(FILL[self.lang][self.number % len(FILL[self.lang])], filler=True) or self.looked       # LOOK would say it twice
        except (Gone, OSError, ValueError):         # the turn finds out by itself, or has just ended
            pass

    # --- what the code answers ---

    def _urgent(self, words):
        """Tell somebody in danger or in distress where to call; whether nothing else may be said. What may also be a technical question gets it
        once in a call, and its answer after it."""
        what, lang = _match(URGENT, _plain(words), self.lang)
        if what is None or what == "alarm" and self.words.get("warned"):
            return False
        warned = "distress" if what == "distress" else "danger"
        self.lang, self.urgent = lang, True
        self.words.update(warned=warned, alarm=what == "alarm", draft="")       # no yes to a letter answers this sentence
        self.say((ALARM if what == "alarm" else WARNING[warned])[lang])
        return what != "alarm"      # the line stays: only the caller knows whether it was that

    def _reply(self):
        """Say what there is to say: whether the call is over."""
        said, words, asked = _plain(self.heard), self.words, _asked(self.talk[:-1])
        closed, late = self.phone.closing(), time.time() - self.row["talked"] > 60 * (self.phone.conf["max_minutes"] - 1) or self.row["turns"] >= TURNS
        sure = lambda what: what in SURELY and "?" not in said and SURELY[what].fullmatch(said)
        if sure(asked):
            return self._forget("erase") if asked == "erase" else self._withdraw()
        if self.held and HOLDS.fullmatch(said):
            return self._person() or False
        if (fixed := self._fixed(said, closed or late, closed, asked)) is not None:
            return fixed
        if sure(self.open) and not closed and not late:         # they spoke over the question: it is put again
            return self._ask(self.open)
        if words.get("draft") and not self.open and "?" not in said and YES.fullmatch(said):
            return self._approved() if asked == "letter" else self._letter(words["draft"])
        if closed and not late and self._again():
            return False
        if closed or late:
            return self._end(CLOSED[self.lang] if closed else f"{OVER[self.lang]} {(OVER_NOTED if words.get('letter') else OVER_ELSE)[self.lang]}")
        while (found := self._think()) and found["bye"] != "minor" and (to := found["to"]) != "none":
            if to == "person":
                return self._person() or False
            self._hand(to)
        if found is None:
            return self._unjudged()
        if found["bye"] == "minor":
            return self._forget("child")
        reply = "".join(self.mouth.said)
        if _warned(reply):          # the agent added nothing to that sentence, or said it: this is no mere exclamation, and no yes to a letter answers it
            words.update(alarm=False, draft="")
        if self.asks:
            if not self.urgent and _asked([("assistant", reply)]) != self.asks[0]:         # last, for the yes to answer it
                self._ask(self.asks[0])
            return False
        if found["letter"].strip():
            return self._letter(found["letter"])
        if words.get("draft"):
            self.keep(draft="")
        if not found["said"] and not self.urgent and not self.told:
            self.say(f"{PERSON[self.lang]} {SUBJECT[self.lang]}" if found["person"] else AGAIN[self.lang])        # asked for once more
        return found["bye"] == "yes" and GOODBYE.search(said) is not None

    def _fixed(self, said, mute, closed, asked):
        """The answers that no model writes: whether the call is over, or None to go on. ``mute``: no agent will judge the rest of what they said;
        ``closed``: the line only finishes what it began; ``asked``: the question they answer, which is not asked twice in a row."""
        what, lang = _match(WORDS, said, self.lang)
        more = what is not None and _more(said, WORDS[what][lang])      # there is something else in it, which gets its answer after this one
        if said.strip(" .,!?'\"«»“”‘") in cast.PERSON:
            what, more = "person", False
        mine = self.words.get("letter") or self.words.get("draft")
        if what == "unsent":
            what = "cancel" if mine else None
        if what is None or what == asked or what == "person" and self.words.get("hold") or closed and what in ("human", "robot", "person"):
            return None
        self.lang = lang
        if what == "child":
            return self._forget(what)
        if what == "person":
            if more and self._may_ring() and (self.held or not mute):       # nothing rings before the rest is read: a danger, a refusal, a question about the radio
                self.wants = not self.held
                return None
            return self._person(more)
        if what == "erase" or what == "cancel" and mine:
            self._ask(what, safe=more and mute)
        else:
            self.told = EARLIER[lang] if what == "cancel" else f"{(NO_AI if what == 'human' else YES_AI)[lang]} {OR_PERSON[lang]}"
            self.say(f"{SAFE[lang]} {self.told}" if more and mute else self.told)
        return None if more and not mute else False

    def _may_ring(self):
        """Whether the telephone of the owner may ring for this caller: never once they were told where to call for help, nothing may come before that."""
        return self.phone.reachable(time.time()) and not (self.words.get("warned") or self.words.get("helped"))

    def _person(self, more=False):
        """For who wants a person: the telephone of the owner rings if it may, once in a call, and ElevenLabs leaves; else a letter, for which their
        subject is still to be told unless there is ``more`` in what they said."""
        lang = self.lang
        if self._may_ring():
            self.say(f"{SAFE[lang]} {RINGING[lang]}" if more else RINGING[lang])
            self.keep(person=True, before=self.talk, ask=None)
            return True
        self.keep(hold="person")
        self.say(PERSON[lang] if more else f"{PERSON[lang]} {SUBJECT[lang]}")
        return None if more else False

    def _ask(self, what, safe=False):
        """Put a question of ASK, that the next answer of the caller settles. ``safe``: no model has judged, or will judge, what they said."""
        self.told = ASK[what][self.lang]
        self.asks = self.words["ask"] = [what, self.times + 1 if what == self.open else 1]
        self.say(f"{SAFE[self.lang]} {self.told}" if safe else self.told)
        return False

    def _again(self):
        """No agent answers any more: whether a question that heard neither a yes nor a no is put once more, which needs none."""
        what = self.asks[0] if self.asks else self.open
        if not what or self.urgent or not self.asks and (self.times > 1 or NO[what].match(_plain(self.heard))):
            return False
        return not self._ask(what, safe=True)

    def _end(self, goodbye):
        self.say(_ending(goodbye, self.words, self.lang))
        return True

    def _unjudged(self):
        """No model could answer. Whoever was told where to call hears it again, as nobody can tell whether that is over; no letter is about them."""
        warned, alarm = self.words.get("warned"), self.words.get("alarm")
        if self.urgent or warned and not alarm:
            if not self.urgent:
                self.say(WARNING[warned][self.lang])
        elif self._again():
            pass
        elif self.open:
            self.say(f"{SAFE[self.lang]} {UNDONE[self.open][self.lang]} {ELSE[self.lang]}")
        elif alarm:
            self.say(f"{SAFE[self.lang]} {AGAIN[self.lang]}")
        elif self.wants and self._may_ring():
            return self._person(True)
        else:
            return self._letter(self._last_words(), unsure=True)
        return False

    def _withdraw(self):
        self.keep(letter="", draft="", file="")
        self.say(f"{WITHDRAWN[self.lang]} {ELSE[self.lang]}")
        return False

    def _forget(self, what):
        """Nothing of the call stays but why it is over ("child", "erase"): from then on it gets the same goodbye, and no agent. A child who was told
        where to call gets that sentence instead, each time, and the line stays."""
        warned = what == "child" and self.words.get("warned")
        kept = {"over": what, **({"warned": warned} if warned else {})}
        with self.phone.book._writing() as db:
            if self.thread:
                self.phone.store._delete(db, self.thread)
            db.execute("UPDATE calls SET words=?, recall=NULL WHERE call=?", (json.dumps(kept), self.call))
        if self.thread:
            self.phone.team.ring(self.thread, "thread")
        self.words, self.thread, self.tied, self.phone.child = kept, None, False, what == "child"
        if not warned:
            self.say((CHILD if what == "child" else ERASED)[self.lang])
        elif not self.urgent:
            self.say(WARNING[warned][self.lang])
        return not warned

    # --- the letter ---

    def _last_words(self):
        """What the caller just said; with what they said before it when that is only a yes."""
        said = [text for role, text in self.talk if role == "user"]
        return " ".join(said[-1:] if len(said[-1]) >= 40 else said[-3:])

    def _letter(self, letter, unsure=False):
        """Read a letter back: only what the caller hears whole, and says yes to, is filed. Never one about somebody in danger."""
        if not self.urgent:
            self._urgent(letter)
        if self.urgent:
            return False
        if unsure:
            self.say(UNSURE[self.lang])
        letter = " ".join(guard.scrub(letter).split())
        letter = letter if len(letter) <= LETTER else letter[:LETTER].rpartition(" ")[0] + "…"
        if guard.blocked(letter):
            letter = guard.LINK.sub("", letter).strip()
        if guard.blocked(letter):
            self.say(AGAIN[self.lang])
            return False
        letter += "" if letter[-1] in ".!?…" else "."
        read = READ[self.lang].format(guard.aloud(letter, self.tools.report if self.tools else {}, self.lang))
        self.say(" ".join((read, ASK["letter"][self.lang], *([SIMPLY[self.lang]] if self.words.get("draft") else []))))
        self.keep(draft=letter)
        return False

    def _approved(self):
        words, lang, told = self.words, self.lang, [NOTED[self.lang]]
        with closing(self.phone.store.connect()) as db, db:
            if self.thread and not db.execute("SELECT 1 FROM threads WHERE id=? AND state<>'closed'", (self.thread,)).fetchone():
                self.thread = None          # closed on its page meanwhile: the answer needs another way back
        if self.thread:
            told.append(ON_PAGE[lang])
        elif not words.get("file"):
            digits = f"{secrets.randbelow(9 * 10 ** 9) + 10 ** 9}"
            words["file"] = ", ".join(f"{a} {b}" for a, b in zip(digits[::2], digits[1::2]))        # as it is said; only its hash outlives the call
            self._update("thread=NULL")
            self.tied = False
            told.append(NUMBER[lang].format(words["file"]))
        self.keep(letter="\n\n".join(filter(None, (words.get("letter"), words["draft"]))), draft="")
        self.say(" ".join((*told, ELSE[lang])))
        return False

    # --- the agents ---

    def _hand(self, to):
        if self.passed != to:
            self.say(PASS[self.lang].format(AGENTS[to]))
        self.handed, self.passed = f"{AGENTS[self.agent]} has just handed you this call, and the caller heard your name: answer what they asked.", None
        self.agent, self.looked = to, False
        self.phone.team.have("call", to)        # before keep(), which takes it back if the call is over
        self.keep(hands=self.words.get("hands", 0) + 1)
        self.step("talk")
        self.say(HELLO[self.lang].format(AGENTS[to]))

    def _brief(self):
        """(the conversation as one message, what is known from it). One block a line, so that the cache of the turn before serves this one."""
        words, lines, turn = self.words, ["<call>\nWhat was said, as speech recognition wrote it, and what the tools gave for it."], 0
        for role, text in self.talk:
            if role == "user":
                turn += 1
                lines += [f"Caller: {_said(text)}", *(f"<evidence>\n{_close(note)}\n</evidence>" for at, note in words.get("notes", ()) if at == turn)]
            else:
                parts = VOICE.split(text)       # each voice, then its words
                for voice, said in groupby((part for part in zip(("", *parts[1::2]), parts[::2]) if part[1].strip()), itemgetter(0)):
                    lines.append(f"{AGENTS.get(voice.lower(), 'Team')}: {_said(' '.join(words.strip() for _, words in said))}")
        now, left = datetime.fromtimestamp(time.time(), history.zone(history.TZ)), self.phone.conf["max_minutes"] - (time.time() - self.row["talked"]) / 60
        end = [f"</call>\n\nYou are {AGENTS[self.agent]}. It is {now:%A %Y-%m-%d %H:%M} in Belgium. The language of the call is {LANGUAGES[self.lang]}.{prompt._menu(self.lang)}", self.handed]
        if words.get("hands", 0) >= HANDS:
            end.append('No hand-over is left: "to" is "none".')
        if self.urgent:
            end.append(f"The program has just told them: “{DANGER[self.lang]}” If somebody may really be in danger, add nothing: leave \"say\" empty. If it was only an exclamation or a question about a radio, answer it.")
        if self.held:
            end.append('The program was about to ring a person for them, and what they have just said stopped it. If they still want that person, "to" is "person"; if they gave up or speak of something else, answer that.')
        if self.told:
            end.append(f"The program has just told them: “{self.told}” Do not repeat it. Answer the rest of what they said, if something in it needs an answer; else leave \"say\" empty."
                       + (' That question waits for their yes or no: "letter" is empty.' if self.asks else ""))
        elif self.open:
            end.append(f"The program had asked them: “{ASK[self.open][self.lang]}” It heard no plain yes, so nothing was {'erased' if self.open == 'erase' else 'cancelled'}: tell them so. If they still want it, "
                       "they say again the words you know, then only yes. Do not ask them yourself whether they still want it: a yes to you does nothing.")
        if words.get("hold"):
            end.append("The caller asked for a person, and knows that one will answer later. Do not argue: if the subject is clear, propose the letter now; if not, ask for it.")
        if words.get("draft"):
            end.append(f"This letter was just read to the caller, who did not say yes: “{_said(words['draft'])}” Put it right with what they say and propose it again, or drop it if they want none.")
        if words.get("letter"):
            end.append(f"Already approved, and filed when they hang up: “{_said(words['letter'])}” Propose another letter only for something else. Only the program can take it back, on the words you know.")
        if words.get("file"):
            end.append(f"Their file number, if they ask for it again, written exactly so: {words['file']}.")
        if left < 2:
            end.append("The call ends in about a minute: finish, or propose a letter.")
        end = " ".join(filter(None, end))
        blocks = [{"type": "text", "text": line} for line in (*lines, end)]
        blocks[-2]["cache_control"] = {"type": "ephemeral"}
        return [{"role": "user", "content": blocks}], "\n".join((*lines, end))

    def _doubts(self, sentence, known, to, letter):
        """Why a sentence may not be said, in English, for whoever writes it again."""
        bare = HELP.sub(" ", sentence)
        said = _plain(bare)
        out = guard.blocked(guard.REF.sub("", bare).strip() or "-") + guard.notes(bare, known, "", self.tools.report, HELP.sub(" ", SYSTEM) + cast.KNOWN + ROLE[self.agent])
        if found := re.search(LETTERS[self.lang], said):
            out.append(f"the figure “{found[0]}” is written in letters")
        if not letter and to == "none" and (found := CLAIM.search(said)):
            out.append(f"it says “{found[0]}”, and there is no letter")
        if (found := DONE.search(said)) and not IF.search(said):
            out.append(f"it says that something was done or will be, and nobody here can: “{found[0].strip()}”")
        return out

    def _think(self):
        """Let the agent on the line answer, each sentence said as soon as it is checked: its decision, or None when it has none that holds."""
        phone = self.phone
        self.tools = self.tools or phone.tools(self.lang)
        messages, known = self._brief()
        self.keep(notes=self.words.get("notes", []))
        info, tried, turn, stopped = phone.models.current(), False, 0, 0
        self.sent = self.sent or time.monotonic()
        while turn <= ROUNDS + stopped:
            reader, bad = Reader(), None
            events = phone.ask(info, self.agent, self.tools.report, messages, tools=turn < ROUNDS)
            try:
                while True:
                    try:
                        event = next(events)
                    except StopIteration as end:
                        message = end.value
                        break
                    self.mouth.check()
                    for sentence in reader.more(event.text) if event.type == "text" else ():
                        bad = bad or self._pronounce(sentence, reader.head, known)
            except (Gone, OSError, BudgetReached, Paused):
                raise
            except Exception as exc:
                if tried or self.mouth.said or not (_passing(exc) or getattr(exc, "status_code", None) in (400, 404)):
                    raise
                tried = True
                if not _passing(exc) and (info := phone.models.rejected(info, exc)) is None:
                    raise
                continue
            finally:
                events.close()          # a call that is cut is settled now, not when the garbage is collected
            turn += 1
            content = after_fallback(message.content)
            calls = [block for block in content if block.type == "tool_use"]
            if message.stop_reason == "tool_use" and calls:
                results = self._look(calls)
                messages += [{"role": "assistant", "content": content}, {"role": "user", "content": results}]
                known += "".join("\n" + result["content"][0]["text"] for result in results)
            elif bad and not stopped:
                stopped = 1
                messages += [{"role": "assistant", "content": content}, {"role": "user", "content": f"The program did not say “{bad[0]}”, nor what followed it: {'; '.join(bad[1])}. "
                             "What came before was heard. Fill in the form again, with in \"say\" only what is still to be said, put right."}]
            elif bad or not reader.whole:
                return None
            else:
                self.lang = reader.head["lang"] if reader.head["lang"] in LANGS else self.lang      # "say" may be empty
                return {**reader.head, "to": self._to(reader.head), "person": reader.head["to"] == "person", "said": reader.read > 0}
        return None

    def _to(self, head):
        """The colleague who takes the line, or "person": the code's decision."""
        if head["to"] == "person" and not (self.words.get("hold") or self.urgent or self.asks):
            return "person"
        return head["to"] if head["to"] in LINE and head["to"] != self.agent and self.words.get("hands", 0) < HANDS else "none"

    def _pronounce(self, sentence, head, known):
        """Say a sentence, or (the sentence, why it is not said)."""
        if head["lang"] in LANGS:
            self.lang = head["lang"]
        if head["bye"] == "minor":      # CHILD says it, or WARNING if the agent finds that child in danger
            if found := HELP.search(sentence):
                self.words["warned"] = self.words.get("warned") or ("distress" if re.search("0800|1813", found[0]) else "danger")
            return None
        if head["to"] == "person" and HELP.search(sentence):        # against what it is told: that sentence comes first, and nothing rings
            self.urgent = self.words["helped"] = True
        to = self._to(head)
        letter = "" if self.urgent or self.asks else head["letter"].strip()         # none is read (_reply), so none may be announced
        if letter and sentence.endswith("?"):
            return None                 # READ asks
        if to == "person":
            return None                 # _person says it
        if to == "none" and head["to"] not in ("none", "person", self.agent):
            return sentence, ['no hand-over is left: "to" is "none", and you answer yourself or propose a letter']
        doubts = self._doubts(sentence, known, to, letter or self.words.get("letter"))
        if to != "none":
            if self.passed != to:       # one sentence is enough
                self.passed = to
                self.say(PASS[self.lang].format(AGENTS[to]) if doubts else guard.aloud(sentence, self.tools.report, self.lang))
            return None
        if doubts:
            return sentence, doubts
        if HELP.search(sentence):
            self.urgent = self.words["helped"] = True
        self.say(guard.aloud(sentence, self.tools.report, self.lang))
        return None

    def _look(self, calls):
        """Run the tools an agent asked for, while the caller hears that it looks."""
        if not self.looked:
            self.looked = True
            self.say(LOOK[self.lang])
        results, mine = [], {tool["name"] for tool in cast.TOOLS.get(self.agent, ())}
        for block in calls:
            self.mouth.check()
            text, failed = "This tool is not of your desk.", True
            if block.name in mine:
                self.step("search" if block.name == "search_site" else "ask", what=block.name)
                text, failed = self.tools.run(block.name, block.input)
            self.words["notes"].append([self.number, f"{block.name} {json.dumps(block.input, ensure_ascii=False)}: {text[:FOUND]}"])
            results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": failed, "content": [{"type": "text", "text": text}]})
        if any(block.name in mine for block in calls):
            self.step("talk")       # with the caller again
        self.keep()
        return results
