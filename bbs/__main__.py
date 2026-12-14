"""python -m bbs serve | backup | restore FILE | radio on|off | hash-password | setup-radio [NAME]"""
import argparse
import asyncio
import getpass
import logging
import os
import sys
import threading
import time
from pathlib import Path

from .core import Bbs
from .feeds import Feeds
from .radio import MeshCoreRadio, SimulatedRadio, setup_radio
from .store import Store, restore
from .web import App, hash_password, serve

env = os.environ.get
DB = env("BBS_DB", "/data/bbs.sqlite3")
BACKUPS = env("BBS_BACKUPS", "/data/backups")
log = logging.getLogger("bbs")


def backups_forever(store):
    while True:
        # Daily, counted from the newest backup: restarts (or a crash loop) must not rotate the history away.
        newest = max((f.stat().st_mtime for f in Path(BACKUPS).glob("bbs-*.sqlite3")), default=0)
        wait = newest + 24 * 3600 - time.time()
        if wait > 0:
            time.sleep(wait)
            continue
        try:
            store.prune()
            log.info("backup: %s", store.backup(BACKUPS).name)
        except Exception:
            log.exception("backup failed")
            time.sleep(3600)


def cmd_serve(_args):
    admin_hash = env("BBS_ADMIN_PASSWORD_HASH", "")
    if not admin_hash.startswith("scrypt$"):
        sys.exit("BBS_ADMIN_PASSWORD_HASH is missing (python -m bbs hash-password)")
    store = Store(DB)
    feeds = None if env("BBS_FEEDS") == "off" else Feeds()
    bbs = Bbs(store, writers=env("BBS_RADIO_WRITERS", "").split(","), web=env("BBS_PUBLIC_ORIGIN", ""),
              replies_forced_off=env("BBS_RADIO_REPLIES", "on") == "off", feeds=feeds,
              moderation=env("BBS_MODERATION", "on") != "off")
    mode = env("BBS_RADIO", "sim")
    radio = MeshCoreRadio(bbs, env("BBS_RADIO_PORT", "/dev/meshcore")) if mode == "meshcore" else SimulatedRadio(bbs)
    app = App(store, bbs, radio, admin_hash, origin=env("BBS_PUBLIC_ORIGIN", ""), sim_api=env("BBS_SIM_API") == "1")
    server = serve(app, env("BBS_HOST", "0.0.0.0"), int(env("BBS_PORT", "8790")))
    radio.start()
    if feeds:
        feeds.start()
    threading.Thread(target=backups_forever, args=(store,), name="backup", daemon=True).start()
    log.info("serving, radio mode %s, replies %s", radio.kind, "on" if bbs.replies_on() else "off")
    server.serve_forever()


def cmd_backup(_args):
    print(Store(DB).backup(BACKUPS))


def cmd_restore(args):
    restore(args.file, DB)
    print("restored", args.file)


def cmd_radio(args):
    Store(DB).set_setting("radio_replies", args.state)
    print("radio replies", args.state)


def cmd_hash(_args):
    password = sys.stdin.readline().rstrip("\n") if not sys.stdin.isatty() else getpass.getpass()
    if len(password) < 16:
        sys.exit("use at least 16 characters")
    print(hash_password(password))


def cmd_setup(args):
    asyncio.run(setup_radio(env("BBS_RADIO_PORT", "/dev/meshcore"), args.name))


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="bbs")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve").set_defaults(func=cmd_serve)
    sub.add_parser("backup").set_defaults(func=cmd_backup)
    p = sub.add_parser("restore")
    p.add_argument("file")
    p.set_defaults(func=cmd_restore)
    p = sub.add_parser("radio")
    p.add_argument("state", choices=["on", "off"])
    p.set_defaults(func=cmd_radio)
    sub.add_parser("hash-password").set_defaults(func=cmd_hash)
    p = sub.add_parser("setup-radio")
    p.add_argument("name", nargs="?", default="BeMeshLink BBS")
    p.set_defaults(func=cmd_setup)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
