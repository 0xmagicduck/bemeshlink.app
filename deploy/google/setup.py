"""Give the support team its calendar, its notes and its register in Google Workspace.

Run by the owner on their own computer, never on the server (README.md, in French, as what this prints). It opens Google's consent page in the
browser, asks for four narrow rights (SCOPES; the last one may be refused), makes what is missing and writes google.key, the file that the server reads. A second time it
renews the access and keeps what it had made. --check tries every part and leaves nothing behind; --doc adds a document of notes. No secret is printed.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from meshinsight.team import google     # noqa: E402

CONSENT = "https://accounts.google.com/o/oauth2/v2/auth"
SCOPES = ("https://www.googleapis.com/auth/calendar.app.created",       # the calendars this app made, not the others
          "https://www.googleapis.com/auth/calendar.freebusy",          # when the account is busy, not with what
          "https://www.googleapis.com/auth/drive.file",                 # the files this app made, not the others
          google.OWNED)         # the events of the account's own calendars: for the owner's secretariat alone (config.json: support.secretary)
NEEDED = SCOPES[:3]
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
CALENDAR, FOLDER, REGISTER = "BeMeshLink – équipe", "BeMeshLink – support", "Registre des demandes"
NOTES = "Notes pour l’équipe"
FIRST = ("Écrivez sous cette ligne ce que l’équipe IA doit savoir. Elle peut répéter à un visiteur tout ce qui est dans ce document : n’y mettez rien de secret, ni nom, ni adresse, ni "
         "mot de passe.\n")
SAID = {"key": "Google refuse l’accès : relancez setup.py avec --key seulement", "network": "Google ne répond pas", "busy": "trop de demandes à la fois : réessayez dans une minute",
        "error": "Google refuse la demande : les trois API sont-elles activées dans le projet (Calendar, Drive, Sheets) ?"}


def suite(key):
    """The server's own code, without its database: what works here works there."""
    return google.Suite(None, {"hours": {"mon": "09:00-10:00"}, "minutes": 30}, key)


def client(path):
    """(id, secret) of the file that Google Cloud gives for an application of the type Desktop."""
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8"))["installed"]
        return found["client_id"], found["client_secret"]
    except (OSError, ValueError, KeyError, TypeError):
        raise SystemExit("Ce fichier n’est pas celui d’un client OAuth de type « Application de bureau ».") from None


def consent(number, secret, browse=webbrowser.open, wait=300):
    """What whoever says yes in the browser gives (RFC 8252, with PKCE): the refresh token, and to what it is good."""
    state, verifier, got = secrets.token_urlsafe(24), secrets.token_urlsafe(48), {}

    class Back(BaseHTTPRequestHandler):
        def do_GET(self):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            ours = secrets.compare_digest(query.get("state", "").encode(), state.encode())
            if ours:
                got.update(query)
            self.send_response(200 if ours else 404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("Vous pouvez fermer cette page et revenir au terminal.\n".encode() if ours else b"")

        def log_message(self, *_):      # the address holds the code
            pass

    with HTTPServer(("127.0.0.1", 0), Back) as server:
        server.timeout, back = 1, f"http://127.0.0.1:{server.server_port}"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        address = CONSENT + "?" + urllib.parse.urlencode({"client_id": number, "redirect_uri": back, "response_type": "code", "scope": " ".join(SCOPES), "state": state,
                                                          "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"})
        print(f"Ouvrez cette page si elle ne s’ouvre pas seule, et choisissez le compte de l’équipe :\n{address}")
        browse(address)
        until = time.monotonic() + wait
        while not got and time.monotonic() < until:
            server.handle_request()
    if "code" not in got:
        raise SystemExit("Accès refusé dans le navigateur." if got else "Pas de réponse du navigateur en cinq minutes.")
    body = urllib.parse.urlencode({"client_id": number, "client_secret": secret, "code": got["code"], "code_verifier": verifier, "grant_type": "authorization_code",
                                   "redirect_uri": back}).encode()
    work = suite({})
    found = json.loads(work._open(urllib.request.Request(work._at(google.TOKEN), body)))
    given = set(found.get("scope", "").split())
    if missing := set(NEEDED) - given:
        raise SystemExit(f"Il manque {len(missing)} des trois autorisations de l’équipe : recommencez et cochez toutes les cases.")
    if google.OWNED not in given:
        print("  – sans la case des événements de vos agendas, le secrétariat ne lit ni ne change votre agenda principal")
    if not found.get("refresh_token"):
        raise SystemExit("Google n’a pas donné d’accès durable : recommencez.")
    return {"refresh_token": found["refresh_token"], "scope": " ".join(sorted(given))}


def write(path, key):
    """In one go, and readable by its owner alone from the first byte."""
    new = path.with_name(path.name + ".new")
    new.unlink(missing_ok=True)
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        json.dump(key, file)
    os.replace(new, path)


def add_doc(work, folder, name, text=FIRST):
    made = work._json("POST", f"{google.DRIVE}/files", {"name": name, "mimeType": "application/vnd.google-apps.document", "parents": [folder]}, fields="id")["id"]
    work.call("PATCH", f"{UPLOAD}/{made}", text.encode(), uploadType="media")
    print(f"  ✓ document « {name} » : https://docs.google.com/document/d/{made}/edit")


def make(path, key):
    """What is missing. Each thing is written in the file as soon as it exists: after a failure, the next time goes on from there."""
    work = suite(key)
    if not key.get("calendar"):
        key["calendar"] = work._json("POST", f"{google.CALENDAR}/calendars", {"summary": CALENDAR, "timeZone": "Europe/Brussels"})["id"]
        write(path, key)
        print(f"  ✓ agenda « {CALENDAR} »")
    if not key.get("folder"):
        key["folder"] = work._json("POST", f"{google.DRIVE}/files", {"name": FOLDER, "mimeType": "application/vnd.google-apps.folder"}, fields="id")["id"]
        write(path, key)
        print(f"  ✓ dossier « {FOLDER} » : https://drive.google.com/drive/folders/{key['folder']}")
    if not key.get("notes"):
        add_doc(work, key["folder"], NOTES)
        key["notes"] = "made"
        write(path, key)
    if not key.get("register"):
        key["register"] = work._json("POST", f"{google.DRIVE}/files", {"name": REGISTER, "mimeType": "application/vnd.google-apps.spreadsheet", "parents": [key["folder"]]}, fields="id")["id"]
        write(path, key)
        print(f"  ✓ feuille « {REGISTER} » : https://docs.google.com/spreadsheets/d/{key['register']}/edit")


def video(work, now):
    """An event with a video call, a year from now, made then deleted."""
    event = f"bml{uuid.uuid4().hex}"
    start = now + 365 * 86400
    try:
        work.meeting(event, "Essai de setup.py", "", start, start + 1800, {})
    finally:
        work.call("DELETE", work._calendar(f"/{event}"), sendUpdates="none")


def check(key, now):
    """Whether every part works, said one by one."""
    work, good = suite(key), True
    for name, part in (("notes", lambda: work._read_notes(now)), ("agenda et heures occupées", lambda: work._read_calendar(now)), ("appel vidéo", lambda: video(work, now)),
                       ("registre", lambda: work.call("GET", f"{google.SHEETS}/spreadsheets/{key['register']}/values/A1")),
                       *([("agenda principal", lambda: work.agenda(now, now + 86400))] if work.owned else [])):
        try:
            part()
            print(f"  ✓ {name}")
        except google.Trouble as exc:
            good = False
            print(f"  ✗ {name} : {SAID[exc.word]} ({exc})")
    print(f"  {len(work.docs)} document(s) de notes, {len(work.notes)} caractères lus" + (" : la suite est trop longue et n’est pas lue" if work.cut else ""))
    return good


def main(argv=None):
    p = argparse.ArgumentParser(description="L’agenda, les notes et le registre de l’équipe IA dans Google Workspace (README.md)")
    p.add_argument("--key", type=Path, required=True, help="google.key : écrit par ce programme, lu par le serveur")
    p.add_argument("--client", help="fichier JSON du client OAuth, de type Application de bureau ; la première fois seulement")
    p.add_argument("--check", action="store_true", help="essayer chaque partie")
    p.add_argument("--doc", metavar="TITRE", help="ajouter un document de notes")
    args = p.parse_args(argv)
    try:
        key = json.loads(args.key.read_text(encoding="utf-8")) if args.key.exists() else {}
    except ValueError:
        raise SystemExit(f"{args.key} n’est pas un fichier de ce programme.") from None
    try:
        if args.check or args.doc:
            if not all(key.get(name) for name in google.NEEDED):
                raise SystemExit(f"{args.key} manque ou n’est pas complet : lancez d’abord avec --client.")
            if args.doc:
                add_doc(suite(key), key["folder"], args.doc)
            return 0 if not args.check or check(key, time.time()) else 1
        if args.client:
            number, secret = client(args.client)
        elif key.get("client_id") and key.get("client_secret"):       # Google gives the file once
            number, secret = key["client_id"], key["client_secret"]
        else:
            raise SystemExit("Il faut --client, le fichier JSON téléchargé de Google Cloud.")
        key |= {"client_id": number, "client_secret": secret, **consent(number, secret)}
        write(args.key, key)
        make(args.key, key)
        print(f"Vérification :\n{'Prêt : ' if check(key, time.time()) else 'Pas encore prêt : '}{args.key}")
        return 0
    except google.Trouble as exc:
        raise SystemExit(f"{SAID[exc.word]} ({exc}).") from None


if __name__ == "__main__":
    sys.exit(main())
