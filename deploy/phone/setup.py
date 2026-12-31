"""Set the telephone line at ElevenLabs, which hears and speaks; the number is at OVH, and gateway.py answers it.

Run by the owner on their own computer, never on the server (README.md, in French, as what this prints). Alone it only reads, and
says what it would change; --apply changes it, a second time changes nothing; --check says whether the line is as wanted, and
refuses to call it ready otherwise. It finds what it made by the exact name "support-line" and touches nothing else in the
account. The keys are read from files; no key, nor what derives from one, is ever printed.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import ipaddress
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
SOUNDS = HERE / "sounds"
ELEVENLABS = "https://api.elevenlabs.io"
MODEL = "eleven_v4_turbo"
MINUTES = 6             # team.phone.max_minutes of config.json
CALLS = 30              # a day for everybody, at ElevenLabs: a second wall behind the gate, which counts 8 for each caller and 200 minutes a month
# chosen by the owner after hearing them; the label is what our server writes around a sentence
VOICES = {
    "LotteFR": "qaBJ6hBx6hjpiLFDX16U", "LotteNL": "4Q02te4SdfFsVbcIKmbk", "LotteEN": "lcMyyd2HUfFzxdCaC4Ta",
    "BramFR": "fbG3vSol1gca9q1gLOwR", "BramNL": "FpLGR2n1CcG1v7SHJFsa", "BramEN": "wNrcUqZN35sbTl2vAQU2",
    "InesFR": "ICk609TItINMseDpChFt", "InesNL": "Wv1hZ5Jt6dT5uCu90v9Y", "InesEN": "MzqUf1HbJ8UmQ0wUsx2p",
    "VictorFR": "c21jLBggoCD9R3AJ2nTU", "VictorNL": "4SZMuFG3NOs5lWy1q5Wf", "VictorEN": "0lp4RIz96WD1RUtvEu3Q",
}
HELLO = "{{sip_hello}}"         # the header X-Hello of the gateway, which has it from the site: a call without it fails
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
    "call_limits.agent_concurrency_limit": "le nombre d'appels à la fois n'est pas celui prévu",
    "call_limits.daily_limit": "le nombre d'appels par jour n'est pas limité comme prévu",
    "call_limits.bursting_enabled": "des appels au double du prix sont possibles",
    "auth.enable_auth": "n'importe qui peut ouvrir une conversation avec l'agent par internet",
    "inbound_trunk.allowed_addresses": "ElevenLabs accepte des appels d'autres adresses que celles de --gateway",
    "inbound_trunk.media_encryption": "ElevenLabs accepte un appel dont le son n'est pas chiffré",
    "inbound_trunk.username": "ElevenLabs ne demande pas notre mot de passe à l'appel",
}


def derive(bearer, label):
    """The password of the SIP leg ("sip"), which is never stored: gateway.py does the same."""
    return base64.urlsafe_b64encode(hmac.new(bearer.encode(), label.encode(), hashlib.sha256).digest()).decode()[:32]


def differences(want, got, path=""):
    """[(key, got, want)] for every setting of ``want`` that is not so in ``got``, which may hold more."""
    if isinstance(want, dict):
        got = got if isinstance(got, dict) else {}
        return [row for key, value in want.items() for row in differences(value, got.get(key), f"{path}.{key}".strip("."))]
    if isinstance(want, list) and want and isinstance(want[0], dict) and isinstance(got, list) and len(got) == len(want):
        return [row for n, value in enumerate(want) for row in differences(value, got[n], f"{path}.{n}")]
    return [] if want == got else [(path, got, want)]


class Line:
    def __init__(self, args, bearer):
        self.args, self.bearer = args, bearer
        self.site = args.site.rstrip("/")
        self.password = derive(bearer, "sip")
        # follows the bearer without giving it: ElevenLabs shows no stored secret, so its name tells whether it is the present one
        self.named = f"{NAME} {hashlib.sha256(bearer.encode()).hexdigest()[:8]}"
        self.key = key(args.elevenlabs_key)
        self.problems = 0

    # --- talking

    def masked(self, text):
        for secret in (self.password, self.bearer, self.key):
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

    def call(self, method, path, body=None, missing=False, **query):
        """The JSON answer of ElevenLabs; None when ``missing`` is allowed and it has no such thing."""
        if method != "GET" and not self.args.apply:
            raise AssertionError("only --apply writes")
        headers = {"xi-api-key": self.key, "User-Agent": "support-setup/1"}
        if body is not None:
            headers["Content-Type"], body = "application/json", json.dumps(body).encode()
        where = f"{ELEVENLABS}{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
        status, raw = self.fetch(urllib.request.Request(where, body, headers, method=method))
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
                # two: a caller comes back at once when the owner does not answer, maybe before their first conversation is quite over; the site takes one caller at a time
                "call_limits": {"agent_concurrency_limit": 2, "daily_limit": CALLS, "bursting_enabled": False},
                "queueing_config": {"enabled": False},
                "auth": {"enable_auth": True},
                # both are on for a real agent although the public description does not list them; a model of Anthropic, as the privacy page says
                "sentiment_analysis": {"enabled": False}, "topic_discovery": {"enabled": False}, "analysis_llm": "claude-haiku-5-5",
                "trust_context": "low",
            }}

    def elevenlabs(self):
        self.say("ElevenLabs")
        had = [row for row in self.call("GET", "/v1/convai/secrets", search=NAME)["secrets"] if row["name"] == self.named]
        made = self.settle("clé que l'agent envoie à notre serveur", {"name": self.named}, had[0] if had else None,
                           lambda: self.call("POST", "/v1/convai/secrets", {"type": "new", "name": self.named, "value": self.bearer}))
        want = self.agent((had[0] if had else made or {}).get("secret_id"))
        found = self.ours(self.call("GET", "/v1/convai/agents", search=NAME, page_size=100)["agents"], "name", "agents")
        had = self.call("GET", f"/v1/convai/agents/{found['agent_id']}") if found else None
        made = self.settle("agent", want, had, lambda: self.call("PATCH", f"/v1/convai/agents/{found['agent_id']}", want) if found
                           else self.call("POST", "/v1/convai/agents/create", want))
        if had and (had["conversation_config"].get("asr") or {}).get("emotion_detection"):      # not in the public description: read only
            self.problem(SAID["asr.emotion_detection"])
        self.trunk((found or made or {}).get("agent_id"))
        if self.args.check:
            for label, voice in VOICES.items():
                if self.call("GET", f"/v1/voices/{voice}", missing=True) is None:
                    self.problem(f"la voix {label} n'existe plus")

    def trunk(self, agent):
        """The number as ElevenLabs knows it: whom it answers (our gateway, with our password), and with which agent."""
        number, trunk = self.args.number, {"allowed_addresses": self.args.gateway, "media_encryption": "required"}
        rows = [row for row in self.call("GET", "/v1/convai/phone-numbers") if row["phone_number"] == number]
        if rows and not rows[0]["label"].startswith(NAME):
            self.stop(f"ElevenLabs a déjà le numéro {number}, sous le nom « {rows[0]['label']} » : ce n'est pas ce script qui l'a mis, retirez-le d'abord")
        want = {"label": self.named, "assigned_agent": {"agent_id": agent}, "inbound_trunk": {**trunk, "username": "gate", "has_auth_credentials": True},
                "outbound_trunk": None, "store_sip_messages": False}
        body = {"label": self.named, "agent_id": agent, "inbound_trunk_config": {**trunk, "credentials": {"username": "gate", "password": self.password}}}

        def write():
            made = rows[0] if rows else self.call("POST", "/v1/convai/phone-numbers", {"provider": "sip_trunk", "phone_number": number, **body})
            return self.call("PATCH", f"/v1/convai/phone-numbers/{made['phone_number_id']}", {**body, "store_sip_messages": False})
        self.settle("numéro chez ElevenLabs", want, rows[0] if rows else None, write)

    # --- our own site

    def server(self):
        """The address ElevenLabs asks is there, with our key."""
        self.say("Le site")
        # no conversation at all: the server says the fixed goodbye, without a model, and leaves alone the call that may be under way
        status, _ = self.fetch(urllib.request.Request(f"{self.site}/api/v1/support/phone/v1/chat/completions", json.dumps({"stream": True, "messages": []}).encode(),
                                                      {"Authorization": f"Bearer {self.bearer}", "Content-Type": "application/json", "User-Agent": "support-setup/1"}))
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
    parser = argparse.ArgumentParser(description="Règle la ligne téléphonique chez ElevenLabs. Sans --apply, montre seulement ce qui changerait.")
    parser.add_argument("--elevenlabs-key", required=True, metavar="FICHIER", help="clé d'API d'ElevenLabs")
    parser.add_argument("--phone-key", required=True, metavar="FICHIER", help="clé de la ligne, la même que sur le serveur ; créée si le fichier manque")
    parser.add_argument("--site", default="https://bemeshlink.app", metavar="ADRESSE")
    parser.add_argument("--number", required=True, metavar="+32…", help="numéro de la ligne chez OVH")
    parser.add_argument("--gateway", required=True, nargs="+", metavar="ADRESSE", help="adresse IPv4 publique de la machine où tourne la passerelle, ou les plages de son fournisseur : ElevenLabs n'écoute personne d'autre")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="fait les changements")
    mode.add_argument("--check", action="store_true", help="relit tout, et dit si la ligne est prête")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"\+[1-9]\d{7,14}", args.number):
        parser.error("--number : un numéro complet, comme +3220000000")
    try:
        args.gateway = [str(ipaddress.IPv4Network(address)) for address in args.gateway]
    except ValueError:
        parser.error("--gateway : des adresses IPv4, ou des plages comme 192.0.2.0/24")
    if not args.site.startswith("https://"):
        parser.error("--site : une adresse https")
    line = Line(args, bearer(args))
    line.elevenlabs()
    if args.check:
        line.server()
        print(f"\nLa ligne n'est PAS prête : {line.problems} point(s) à régler." if line.problems else "\nTout est comme prévu chez ElevenLabs et sur le site. Vérifiez aussi la passerelle : line.sh status.")
        return 1 if line.problems else 0
    if args.apply:
        print("\nFait. Relisez maintenant avec --check.")
    else:
        print("\nRien n'a été changé. Relancez avec --apply pour le faire." if line.problems else "\nRien à changer.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
