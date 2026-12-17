"""End-to-end check of a running BBS in simulated-radio mode (BBS_RADIO=sim, BBS_SIM_API=1).

    BBS_E2E_PASSWORD_FILE=... BBS_E2E_WRITER=<12+ hex> python3 deploy/bbs/e2e.py [http://127.0.0.1:8790] [https://origin]

It drives the container through deploy/bbs/bbs.sh for the restart, backup and restore steps.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8790"
ORIGIN = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("BBS_E2E_ORIGIN", "")
WRITER = os.environ["BBS_E2E_WRITER"][:12]
STRANGER = "0f0f0f0f0f0f"
SCRIPT = Path(__file__).with_name("bbs.sh")
cookie = None
ts = int(time.time())
BODY = f"e2e {ts}"


def call(path, body=None, use_cookie=True):
    global cookie
    headers = {"Origin": ORIGIN} if ORIGIN else {}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if use_cookie and cookie:
        headers["Cookie"] = cookie
    try:
        with urllib.request.urlopen(urllib.request.Request(BASE + path, data=data, headers=headers), timeout=10) as res:
            if res.headers.get("Set-Cookie"):
                cookie = res.headers["Set-Cookie"].split(";")[0]
            return res.status, json.loads(res.read())
    except urllib.error.HTTPError as err:
        with err:
            return err.code, json.loads(err.read())


def dm(sender, text, sender_ts=None):
    global ts
    ts += 1
    return call("/api/sim/dm", {"sender": sender, "text": text, "sender_ts": sender_ts or ts})[1]["replies"]


def check(label, ok):
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        sys.exit(1)


def wait_up():
    for _ in range(60):
        try:
            if call("/healthz")[0] == 200:
                return
        except OSError:
            pass
        time.sleep(1)
    check("web back up", False)


def sh(*args):
    subprocess.run([str(SCRIPT), *args], check=True)


health = call("/healthz")[1]
check("health separates web and radio", health["web"] == "ok" and health["radio"]["mode"] == "simulated")
check("simulated radio is not reported available", call("/healthz/radio")[0] == 503)
check("MENU answers", dm(STRANGER, "MENU")[0].startswith("BBS BeMeshLink"))
check("unauthorized contact cannot POST", dm(STRANGER, "POST spam") == ["Écriture réservée aux contacts autorisés."])
check("POST warns it is public", "PUBLIC" in dm(WRITER, f"POST {BODY}")[0])
check("OUI queues for moderation", "modération" in dm(WRITER, "OUI")[0])
check("pending post is not public", all(BODY != i["body"] for i in call("/api/posts")[1]["items"]))
check("admin is closed without a session", call("/api/admin/state")[0] == 401)
check("wrong password refused", call("/api/admin/login", {"password": "x"})[0] == 401)
password = Path(os.environ["BBS_E2E_PASSWORD_FILE"]).read_text().strip()
check("admin login", call("/api/admin/login", {"password": password})[0] == 200)
pending = [p for p in call("/api/admin/state")[1]["pending"] if p["body"] == BODY]
check("post is in the moderation queue", len(pending) == 1)
check("publish", call(f"/api/admin/posts/{pending[0]['id']}/publish", {})[0] == 200)
page = call("/api/posts", use_cookie=False)[1]
check("post visible on the web", any(i["body"] == BODY for i in page["items"]))
check("no radio key in public pages", WRITER not in json.dumps(page) and "sender" not in json.dumps(page))
check("radio reads the same board", f"#{pending[0]['id']}" in dm(STRANGER, "NEWS")[0])
same = ts + 100
check("first copy answered", dm(STRANGER, "MENU", same) != [])
check("duplicate ignored", dm(STRANGER, "MENU", same) == [])
check("kill switch", call("/api/admin/radio", {"replies": "off"})[0] == 200 and dm(WRITER, "MENU") == [])
call("/api/admin/radio", {"replies": "on"})
check("replies back on", dm(WRITER, "MENU") != [])

sh("restart")
wait_up()
check("post persists across a restart", any(i["id"] == pending[0]["id"] for i in call("/api/posts")[1]["items"]))
check("duplicate still ignored after a restart", dm(STRANGER, "MENU", same) == [])

sh("backup")
backups = sorted((Path(os.environ.get("BBS_HOME", Path.home() / ".local/share/bemeshlink-bbs")) / "data/backups").glob("bbs-*.sqlite3"))
check("backup written", bool(backups))
cookie = None
call("/api/admin/login", {"password": password})
marker = call("/api/admin/news", {"body": f"après sauvegarde {ts}"})[1]["id"]
sh("restore", backups[-1].name)
wait_up()
items = call("/api/posts")[1]["items"]
check("restore brings back the backed-up state", all(i["id"] != marker for i in items) and any(i["id"] == pending[0]["id"] for i in items))
print("all end-to-end checks passed")
