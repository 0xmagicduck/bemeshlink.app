"""Set the telephone line at its two suppliers, Telnyx (the number, the keypad gate) and ElevenLabs (hearing and speaking).

Run by the owner on their own computer, never on the server (README.md, in French, as what this prints). Alone it only reads, and
says what it would change; --apply changes it, a second time changes nothing; --check says whether the line is as wanted, and
refuses to call it ready otherwise. It finds what it made by the exact name "support-line" and touches nothing else in either
account. The keys are read from files; no key, nor what derives from one, is ever printed.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

NAME = "support-line"
HERE = Path(__file__).resolve().parent
VENDOR = HERE.parents[1] / "meshinsight" / "web" / "vendor"
TELNYX, ELEVENLABS = "https://api.telnyx.com/v2", "https://api.elevenlabs.io"
MODEL = "eleven_v4_turbo"
MINUTES = 6             # team.phone.max_minutes of config.json
CALLS = 20              # a day for everybody, at ElevenLabs: a second wall behind the gate, which counts 8 for each caller and 200 minutes a month
SIP_FROM = ["185.246.41.140/32", "185.246.41.141/32"]      # sip.telnyx.com, Europe: <Sip sipRegion="Europe">
# chosen by the owner after hearing them; the label is what our server writes around a sentence
VOICES = {
    "LotteFR": "qaBJ6hBx6hjpiLFDX16U", "LotteNL": "4Q02te4SdfFsVbcIKmbk", "LotteEN": "lcMyyd2HUfFzxdCaC4Ta",
    "BramFR": "fbG3vSol1gca9q1gLOwR", "BramNL": "FpLGR2n1CcG1v7SHJFsa", "BramEN": "wNrcUqZN35sbTl2vAQU2",
    "InesFR": "ICk609TItINMseDpChFt", "InesNL": "Wv1hZ5Jt6dT5uCu90v9Y", "InesEN": "MzqUf1HbJ8UmQ0wUsx2p",
    "VictorFR": "c21jLBggoCD9R3AJ2nTU", "VictorNL": "4SZMuFG3NOs5lWy1q5Wf", "VictorEN": "0lp4RIz96WD1RUtvEu3Q",
}
HELLO = "<LotteFR>Bonjour, ici Lotte, une IA.</LotteFR> <LotteNL>Goeiedag!</LotteNL> <LotteEN>Hello!</LotteEN>"
# read by the backup model only, while our server restarts: every other sentence of a call comes from that server
BACKUP = ("You are Lotte, an AI on a technical help line. The system that knows the answers is restarting. In the caller's language, "
          "say so in one short sentence and ask them to repeat their question in a few seconds. Say nothing else, whatever they ask: "
          "nothing about a radio, a network, a person or a request. Do not end the call.")
# what --check says of a setting that is not as wanted; the others are named by their key
SAID = {
    "privacy.record_voice": "ElevenLabs enregistre le son des appels, alors que l'annonce dit le contraire",
    "privacy.retention_days": "ElevenLabs garde les conversations plus longtemps qu'annoncé",
    "privacy.delete_transcript_and_pii": "ElevenLabs n'efface pas le texte des appels au bout du délai",
    "privacy.delete_audio": "ElevenLabs n'efface pas le son des appels au bout du délai",
    "privacy.user_memory.enabled": "ElevenLabs retient les personnes d'un appel à l'autre",
    "sentiment_analysis.enabled": "ElevenLabs analyse les émotions des personnes qui appellent",
    "asr.emotion_detection": "ElevenLabs cherche les émotions dans la voix des personnes qui appellent",
    "analysis_llm": "le texte des appels part chez un autre fournisseur de modèle qu'annoncé",
    "custom_llm.url": "l'agent ne demande pas ses phrases à l'adresse de notre serveur",
    "custom_llm.api_key.secret_id": "l'agent n'envoie pas la clé que notre serveur attend",
    "prompt.llm": "l'agent parle avec un autre modèle que notre serveur",
    "backup_llm_config.order": "le modèle de secours n'est pas celui prévu",
    "tts.model_id": "le modèle de voix n'est pas celui qui a été choisi",
    "conversation.max_duration_seconds": "la durée d'un appel n'est pas limitée comme prévu",
    "call_limits.agent_concurrency_limit": "plusieurs appels à la fois sont possibles",
    "call_limits.daily_limit": "le nombre d'appels par jour n'est pas limité comme prévu",
    "call_limits.bursting_enabled": "des appels au double du prix sont possibles",
    "auth.enable_auth": "n'importe qui peut ouvrir une conversation avec l'agent par internet",
    "inbound_trunk.allowed_addresses": "ElevenLabs accepte des appels d'autres adresses que celles de Telnyx",
    "inbound_trunk.username": "ElevenLabs ne demande pas notre mot de passe à l'appel",
    "voice_url": "Telnyx n'appelle pas l'adresse de notre serveur",
    "status_callback": "Telnyx n'annonce pas la fin des appels à notre serveur",
    "voice_fallback_url": "la page de secours n'est pas branchée",
    "outbound.outbound_voice_profile_id": "l'application n'a pas le profil d'appel limité",
    "call_recording.inbound_call_recording_enabled": "Telnyx enregistre le son des appels",
    "deletion_lock_enabled": "le numéro n'est pas protégé contre une suppression",
}


def derive(bearer, label):
    """The two secrets that are never stored: "gate" ends the TeXML address, "sip" is the password of the SIP leg. The server does the same."""
    return base64.urlsafe_b64encode(hmac.new(bearer.encode(), label.encode(), hashlib.sha256).digest()).decode()[:32]


def differences(want, got, path=""):
    """[(key, got, want)] for every setting of ``want`` that is not so in ``got``, which may hold more."""
    if isinstance(want, dict):
        got = got if isinstance(got, dict) else {}
        return [row for key, value in want.items() for row in differences(value, got.get(key), f"{path}.{key}".strip("."))]
    if isinstance(want, list) and want and isinstance(want[0], dict) and isinstance(got, list) and len(got) == len(want):
        return [row for n, value in enumerate(want) for row in differences(value, got[n], f"{path}.{n}")]
    if isinstance(want, str) and re.fullmatch(r"\d+\.\d+", want) and re.fullmatch(r"\d+(\.\d+)?", str(got)):      # Telnyx writes an amount as text
        want, got = float(want), float(got)
    return [] if want == got else [(path, got, want)]


class Line:
    def __init__(self, args, bearer):
        self.args, self.bearer = args, bearer
        self.site = args.site.rstrip("/")
        self.gate, self.password = derive(bearer, "gate"), derive(bearer, "sip")
        # follows the bearer without giving it: neither supplier shows a stored secret, so its name tells whether it is the present one
        self.named = f"{NAME} {hashlib.sha256(bearer.encode()).hexdigest()[:8]}"
        self.keys = {TELNYX: key(args.telnyx_key), ELEVENLABS: key(args.elevenlabs_key)}
        self.problems = 0

    # --- talking

    def masked(self, text):
        for secret in (self.gate, self.password, self.bearer, *self.keys.values()):
            text = text.replace(secret, "•••")
        return text

    def say(self, text):
        print(self.masked(text))

    def problem(self, text):
        self.problems += 1
        self.say(f"  ✗ {text}")

    def stop(self, text):
        self.say(f"  ✗ {text}")
        raise SystemExit(2)

    def fetch(self, request):
        """(status, body)"""
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except OSError as exc:
            return 0, str(exc).encode()

    def call(self, method, base, path, body=None, content="application/json", missing=False, **query):
        """The JSON answer of a supplier; None when ``missing`` is allowed and it has no such thing."""
        if method != "GET" and not self.args.apply:
            raise AssertionError("only --apply writes")
        headers = {"Authorization": f"Bearer {self.keys[base]}"} if base == TELNYX else {"xi-api-key": self.keys[base]}
        if body is not None:
            headers["Content-Type"] = content
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
        where = f"{base}{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
        status, raw = self.fetch(urllib.request.Request(where, body, {**headers, "User-Agent": "support-setup/1"}, method=method))
        if missing and status == 404:
            return None
        if not 200 <= status < 300:
            self.stop(f"{method} {path} : {status or 'pas de réponse'} {self.masked(raw.decode('utf-8', 'replace'))[:600]}")      # masked first: half a key is not found any more
        return json.loads(raw or b"{}")

    def ours(self, rows, key, what):
        """The one row that bears our name exactly, or None."""
        found = [row for row in rows if row.get(key) == NAME]
        if len(found) > 1:
            self.stop(f"{len(found)} {what} s'appellent « {NAME} » : gardez celui de la ligne, supprimez ou renommez les autres")
        return found[0] if found else None

    def settle(self, what, want, got, write):
        """Make (``got`` is None) or mend one thing: ``write()`` does it, with --apply only. Its answer, or None."""
        wrong = differences(want, got) if got is not None else []
        if got is not None and not wrong:
            return self.say(f"  ✓ {what}")
        if self.args.apply:
            done = write()
            self.say(f"  ✓ {what} : {'réglage corrigé' if wrong else 'fait'}")
            return done
        if got is None:
            return self.problem(f"{what} : à créer")
        for key, had, wanted in wrong:
            told = next((text for end, text in SAID.items() if key.endswith(end)), "réglage différent de ce qui est prévu")
            self.problem(f"{what} : {told} ({key} : {json.dumps(had, ensure_ascii=False)}, il faut {json.dumps(wanted, ensure_ascii=False)})")

    # --- Telnyx

    def telnyx(self):
        self.say("Telnyx")
        if self.call("GET", TELNYX, "/payment/auto_recharge_prefs")["data"].get("enabled") is not False:
            self.problem("la recharge automatique est active : coupez-la dans le portail (Billing), le solde est votre dernier garde-fou")
        money = self.call("GET", TELNYX, "/balance")["data"]
        self.say(f"  solde : {money['available_credit']} {money['currency']}")
        if float(money["available_credit"]) < 5:
            self.problem("le solde est sous 5 dollars : un mois sous zéro et le numéro est perdu")
        self.public = self.call("GET", TELNYX, "/public_key")["data"]["public"]
        self.say(f"  clé publique, à mettre dans config.json, team.phone.telnyx_key : {self.public}")

        # what a caller hears while our server restarts: at Telnyx, since our own files are away too
        version = json.loads((HERE / "messages.json").read_text(encoding="utf-8"))["version"]
        sound = f"{NAME}-closed-{version}"
        self.settle("message de secours", {"media_name": sound}, (self.call("GET", TELNYX, f"/media/{sound}", missing=True) or {}).get("data"),
                    lambda: self.upload(sound, VENDOR / f"phone-closed-all-{version}.mp3"))
        if not self.args.fallback:
            self.problem("page de secours : créez dans le portail (Programmable Voice, TeXML Bin) une page avec ce texte, puis donnez son adresse par --fallback\n"
                         f'      <Response><Play mediaStorage="true">{sound}</Play><Hangup/></Response>')
        elif self.args.check:
            status, page = self.fetch(urllib.request.Request(self.args.fallback, b"CallSid=check", {"Content-Type": "application/x-www-form-urlencoded"}))
            page = page.decode("utf-8", "replace")
            if status != 200 or sound not in page or re.search(r"<(Dial|Gather|Record|Redirect)", page):
                self.problem(f"la page de secours ne rend pas le message prévu à une requête POST, celle de Telnyx (réponse {status})")

        profile = {"name": NAME, "enabled": True, "concurrent_call_limit": 1, "whitelisted_destinations": ["BE"], "max_destination_rate": 0.01,
                   "daily_spend_limit": "1.00", "daily_spend_limit_enabled": True, "call_recording": {"call_recording_type": "none"}}
        had = self.ours(self.call("GET", TELNYX, "/outbound_voice_profiles", **{"page[size]": 250, "filter[name][contains]": NAME})["data"], "name", "profils d'appel")
        made = self.settle("profil d'appel limité", profile, had, lambda: self.write(TELNYX, "/outbound_voice_profiles", had, profile))
        profile_id = (had or (made or {}).get("data") or {}).get("id")

        address = f"{self.site}/api/v1/support/phone/call/{self.gate}"
        application = {"friendly_name": NAME, "active": True, "anchorsite_override": "Frankfurt, Germany", "dtmf_type": "RFC 2833",
                       "voice_url": address, "voice_method": "post", "status_callback": address, "status_callback_method": "post",
                       "first_command_timeout": True, "first_command_timeout_secs": 15,
                       # two in, one out: the second caller must reach the gate to hear that the line is busy, and goes no further
                       "inbound": {"channel_limit": 2, "sip_subdomain_receive_settings": "only_my_connections"},
                       "outbound": {"channel_limit": 1, "outbound_voice_profile_id": profile_id}}
        if self.args.fallback:
            application["voice_fallback_url"] = self.args.fallback
        had = self.ours(self.call("GET", TELNYX, "/texml_applications", **{"page[size]": 250, "filter[friendly_name]": NAME})["data"], "friendly_name", "applications")
        made = self.settle("application du standard", application, had, lambda: self.write(TELNYX, "/texml_applications", had, application))
        self.number((had or (made or {}).get("data") or {}).get("id"))

    def write(self, base, path, had, body):
        return self.call("PATCH", base, f"{path}/{had['id']}", body) if had else self.call("POST", base, path, body)

    def upload(self, name, file):
        edge = secrets.token_hex(16)
        fields = "".join(f'--{edge}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n' for key, value in
                         (("media_name", name), ("ttl_secs", 630720000)))      # twenty years, the most: two days unless said
        head = f'--{edge}\r\nContent-Disposition: form-data; name="media"; filename="{file.name}"\r\nContent-Type: audio/mpeg\r\n\r\n'
        return self.call("POST", TELNYX, "/media", (fields + head).encode() + file.read_bytes() + f"\r\n--{edge}--\r\n".encode(),
                         content=f"multipart/form-data; boundary={edge}")

    def number(self, application):
        """The number's order, then the number itself: given to our application only once it is active, and never taken from another."""
        number = self.args.number
        if not number:
            return self.problem("numéro : donnez-le par --number")
        for order in self.call("GET", TELNYX, "/number_order_phone_numbers", **{"page[size]": 250})["data"]:
            if order["phone_number"] == number and order["status"] not in ("success", "deleted"):
                self.say(f"  commande du {number} : {order['status']}, {order['requirements_status']}, échéance {str(order.get('deadline'))[:16].replace('T', ' ')} UTC")
                for need in order["regulatory_requirements"]:
                    if need["status"] != "approved":
                        name = self.call("GET", TELNYX, f"/requirement_types/{need['requirement_id']}")["data"]["name"]
                        self.say(f"    {'à fournir' if need['status'] == 'awaiting-value' else need['status']} : {name}")
        rows = [row for row in self.call("GET", TELNYX, "/phone_numbers", **{"filter[phone_number]": number})["data"] if row["phone_number"] == number]
        if not rows:
            return self.problem(f"le compte Telnyx n'a pas le numéro {number}")
        had = rows[0]
        if had["status"] != "active":
            return self.problem(f"le numéro n'est pas encore actif ({had['status']}) : rien n'y est changé, relancez plus tard")
        if had.get("connection_id") and str(had["connection_id"]) != str(application):
            return self.stop(f"le numéro {number} sert déjà à « {had.get('connection_name')} » : détachez-le d'abord dans le portail")
        want = {"connection_id": application, "deletion_lock_enabled": True}
        self.settle(f"numéro {number}", want, had, lambda: self.call("PATCH", TELNYX, f"/phone_numbers/{had['id']}", want))
        voice = {"call_recording": {"inbound_call_recording_enabled": False}, "usage_payment_method": "pay-per-minute"}
        self.settle("son du numéro", voice, self.call("GET", TELNYX, f"/phone_numbers/{had['id']}/voice")["data"],
                    lambda: self.call("PATCH", TELNYX, f"/phone_numbers/{had['id']}/voice", voice))

    # --- ElevenLabs

    def agent(self, secret):
        """The settings of our one agent. ElevenLabs hears and speaks; the words come from our server (custom LLM)."""
        voice = {lang: {"tts": {"voice_id": VOICES[f"Lotte{lang.upper()}"]}} for lang in ("nl", "en")}
        return {
            "name": NAME,
            "conversation_config": {
                "asr": {"provider": "scribe_v3_live", "keywords": ["BeMeshLink", "MeshCore", "LoRa", "Heltec", "T-Deck", "RAK", "repeater", "répéteur"]},
                "agent": {"language": "fr", "first_message": HELLO, "disable_first_message_interruptions": True, "prompt": {
                    "prompt": BACKUP, "llm": "custom-llm", "tool_ids": [], "knowledge_base": [], "mcp_server_ids": [],
                    "custom_llm": {"url": f"{self.site}/api/v1/support/phone/v1", "model_id": "team", "api_type": "chat_completions", "api_key": {"secret_id": secret}},
                    # with "default" or "disabled", a server that restarts ends the call; 15 s: with the default 4, a slow answer is asked for again
                    "backup_llm_config": {"preference": "override", "order": ["claude-haiku-5-5"]}, "cascade_timeout_seconds": 15,
                    "built_in_tools": {"end_call": {"type": "system", "name": "end_call", "params": {"system_tool_type": "end_call"}}}}},
                "tts": {"model_id": MODEL, "voice_id": VOICES["LotteFR"], "expressive_mode": False, "supported_voices": [
                    {"label": label, "voice_id": voice_id, "language": label[-2:].lower(), "model_family": "v4_turbo"} for label, voice_id in VOICES.items()]},
                # no filler of theirs (ours has the caller's language), no guess before the end of a sentence (each is a paid answer); time
                # enough to plug a cable in: the silence is counted since the caller last spoke, a long answer of ours included
                "turn": {"turn_timeout": 10, "silence_end_call_timeout": 60, "speculative_turn": False, "soft_timeout_config": {"timeout_seconds": -1}},
                "conversation": {"text_only": False, "max_duration_seconds": MINUTES * 60, "monitoring_enabled": False},
                "language_presets": {lang: {"overrides": more} for lang, more in voice.items()},      # without them, hearing may stay on the first language
            },
            "platform_settings": {
                "privacy": {"record_voice": False, "retention_days": 1, "delete_transcript_and_pii": True, "delete_audio": True, "user_memory": {"enabled": False}},
                "call_limits": {"agent_concurrency_limit": 1, "daily_limit": CALLS, "bursting_enabled": False},
                "queueing_config": {"enabled": False},
                "auth": {"enable_auth": True},
                # both are on for a real agent although the public description does not list them; a model of Anthropic, as the privacy page says
                "sentiment_analysis": {"enabled": False}, "topic_discovery": {"enabled": False}, "analysis_llm": "claude-haiku-5-5",
                "trust_context": "low",
            }}

    def elevenlabs(self):
        self.say("ElevenLabs")
        had = [row for row in self.call("GET", ELEVENLABS, "/v1/convai/secrets", search=NAME)["secrets"] if row["name"] == self.named]
        made = self.settle("clé que l'agent envoie à notre serveur", {"name": self.named}, had[0] if had else None,
                           lambda: self.call("POST", ELEVENLABS, "/v1/convai/secrets", {"type": "new", "name": self.named, "value": self.bearer}))
        want = self.agent((had[0] if had else made or {}).get("secret_id"))
        found = self.ours(self.call("GET", ELEVENLABS, "/v1/convai/agents", search=NAME, page_size=100)["agents"], "name", "agents")
        had = self.call("GET", ELEVENLABS, f"/v1/convai/agents/{found['agent_id']}") if found else None
        made = self.settle("agent", want, had, lambda: self.call("PATCH", ELEVENLABS, f"/v1/convai/agents/{found['agent_id']}", want) if found
                           else self.call("POST", ELEVENLABS, "/v1/convai/agents/create", want))
        if had and (had["conversation_config"].get("asr") or {}).get("emotion_detection"):      # not in the public description: read only
            self.problem(SAID["asr.emotion_detection"])
        if self.args.number:
            self.trunk((found or made or {}).get("agent_id"))
        if self.args.check:
            for label, voice in VOICES.items():
                if self.call("GET", ELEVENLABS, f"/v1/voices/{voice}", missing=True) is None:
                    self.problem(f"la voix {label} n'existe plus")

    def trunk(self, agent):
        """The number as ElevenLabs knows it: whom it answers (Telnyx, with our password), and with which agent."""
        number, trunk = self.args.number, {"allowed_addresses": SIP_FROM, "media_encryption": "allowed"}
        rows = [row for row in self.call("GET", ELEVENLABS, "/v1/convai/phone-numbers") if row["phone_number"] == number]
        if rows and not rows[0]["label"].startswith(NAME):
            self.stop(f"ElevenLabs a déjà le numéro {number}, sous le nom « {rows[0]['label']} » : ce n'est pas ce script qui l'a mis, retirez-le d'abord")
        want = {"label": self.named, "assigned_agent": {"agent_id": agent}, "inbound_trunk": {**trunk, "username": "gate", "has_auth_credentials": True},
                "outbound_trunk": None, "store_sip_messages": False}
        body = {"label": self.named, "agent_id": agent, "inbound_trunk_config": {**trunk, "credentials": {"username": "gate", "password": self.password}}}

        def write():
            made = rows[0] if rows else self.call("POST", ELEVENLABS, "/v1/convai/phone-numbers", {"provider": "sip_trunk", "phone_number": number, **body})
            return self.call("PATCH", ELEVENLABS, f"/v1/convai/phone-numbers/{made['phone_number_id']}", {**body, "store_sip_messages": False})
        self.settle("numéro chez ElevenLabs", want, rows[0] if rows else None, write)

    # --- our own site

    def server(self):
        """The recordings and the address ElevenLabs asks are there: a line with a missing file cuts the call at the menu."""
        self.say("Le site")
        lost = [name for name in recordings() if self.fetch(urllib.request.Request(f"{self.site}/vendor/{name}", method="HEAD", headers={"User-Agent": "support-setup/1"}))[0] != 200]
        if lost:
            self.problem(f"messages enregistrés absents du site : {', '.join(lost)}")
        else:
            self.say("  ✓ messages enregistrés")
        # no conversation at all: the server says the fixed goodbye, without a model, and leaves alone the call that may be under way
        status, _ = self.fetch(urllib.request.Request(f"{self.site}/api/v1/support/phone/v1/chat/completions", json.dumps({"stream": True, "messages": [], "telnyx_key": self.public}).encode(),
                                                      {"Authorization": f"Bearer {self.bearer}", "Content-Type": "application/json", "User-Agent": "support-setup/1"}))
        if status == 409:
            return self.problem("team.phone.telnyx_key, sur le serveur, n'est pas la clé publique de ce compte Telnyx : chaque appel serait refusé")
        if status != 200:
            return self.problem(f"le serveur ne répond pas à la clé de la ligne (réponse {status}) : ligne fermée dans config.json, ou autre clé sur le serveur")
        self.say("  ✓ clé du serveur")


def recordings():
    """The file names of the recorded messages."""
    texts = json.loads((HERE / "messages.json").read_text(encoding="utf-8"))
    return [f"phone-{name}-{lang}-{texts['version']}.mp3" for name, lang in
            [(name, "all") for name in texts["all"]] + [(name, lang) for name in texts["one"] for lang in ("fr", "nl", "en")]]


def key(path):
    """The key of a supplier. Anything beside it in the file would end in the error of a header, which quotes it whole."""
    held = Path(path).read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[!-~]+", held):
        raise SystemExit(f"{path} doit contenir une clé, seule sur une ligne")
    return held


def bearer(args):
    """The line of --phone-key; made when absent, by --apply only."""
    path = Path(args.phone_key)
    if not path.exists():
        if not args.apply:
            print(f"{path} n'existe pas encore : --apply le créera")
            return secrets.token_urlsafe(32)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            file.write(secrets.token_urlsafe(32) + "\n")
        print(f"{path} créé : à copier sur le serveur (README.md)")
    line = path.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{43,}", line):
        raise SystemExit(f"{path} ne contient pas une clé de 43 caractères au moins")
    return line


def main(argv=None):
    parser = argparse.ArgumentParser(description="Règle la ligne téléphonique chez Telnyx et ElevenLabs. Sans --apply, montre seulement ce qui changerait.")
    parser.add_argument("--telnyx-key", required=True, metavar="FICHIER", help="clé d'API de Telnyx")
    parser.add_argument("--elevenlabs-key", required=True, metavar="FICHIER", help="clé d'API d'ElevenLabs")
    parser.add_argument("--phone-key", required=True, metavar="FICHIER", help="clé de la ligne, la même que sur le serveur ; créée si le fichier manque")
    parser.add_argument("--site", default="https://bemeshlink.app", metavar="ADRESSE")
    parser.add_argument("--number", metavar="+32…", help="numéro à donner à la ligne")
    parser.add_argument("--fallback", metavar="ADRESSE", help="adresse de la page de secours, un TeXML Bin du portail de Telnyx")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="fait les changements")
    mode.add_argument("--check", action="store_true", help="relit tout, et dit si la ligne est prête")
    args = parser.parse_args(argv)
    if args.number and not re.fullmatch(r"\+[1-9]\d{7,14}", args.number):
        parser.error("--number : un numéro complet, comme +3220000000")
    if not all(address.startswith("https://") for address in (args.site, args.fallback or "https://")):
        parser.error("--site et --fallback : des adresses https")
    line = Line(args, bearer(args))
    line.telnyx()
    line.elevenlabs()
    if args.check:
        line.server()
        print(f"\nLa ligne n'est PAS prête : {line.problems} point(s) à régler." if line.problems else "\nTout est comme prévu : la ligne est prête pour les appels d'essai.")
        return 1 if line.problems else 0
    if args.apply:
        print("\nFait. Relisez maintenant avec --check.")
    else:
        print("\nRien n'a été changé. Relancez avec --apply pour le faire." if line.problems else "\nRien à changer.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
