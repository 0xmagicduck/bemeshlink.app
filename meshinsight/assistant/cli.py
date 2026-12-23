"""``meshinsight assistant <action>``: the owner's commands."""
from __future__ import annotations

import time

from .. import database
from ..api import Snapshot
from ..privacy import Blocklist
from . import api_key, client, insights, models, settings
from .live import cards
from .store import Store, day_of


def status(store, conf, now):
    day, month = store.spent(now)
    state = store.get("model") or {}
    model = state.get("model") or models.START_INFO
    wanted = conf["model"]
    current = model["id"] if wanted == models.LATEST else wanted
    yield f"enabled: {'yes' if conf['enabled'] else 'no'} · key: {'found' if api_key(conf) else 'missing'} · paused: {'yes' if store.get('paused') else 'no'}"
    yield f"model: {current} (assistant.model = {wanted})"
    if not models.priced(current, conf):
        yield f"  price of {current} unknown: counted at the prudent rate; set assistant.prices in the configuration"
    for name, refused in (state.get("rejected") or {}).items():
        yield f"  {name} rejected our requests ({refused['tries']} time(s)), tried again after {day_of(refused['until'])}: {refused['error']}"
    yield f"spent today {day:.3f} of {conf['daily_usd']:g} USD · this month {month:.2f} of {conf['monthly_usd']:g} USD (UTC, open reservations included)"
    totals = store.totals(day_of(now)[:8] + "01")
    for row in totals["usage"]:
        read = row["cache_read"] / max(1, row["cache_read"] + row["input"] + row["write_5m"] + row["write_1h"])
        yield (f"  {row['route']:9} {row['model']}: {row['calls']} calls, {row['output']} tokens out, "
               f"{read:.0%} of the input read from the cache, {row['usd']:.2f} USD")
    if totals["counts"]:
        yield "  " + ", ".join(f"{name} {n}" for name, n in totals["counts"].items())


def main(args, cfg):
    conf = settings(cfg)
    # a node hidden since the report was written stays out of what the model reads
    snapshot = Snapshot(args.report, Blocklist(args.db) if database.exists(args.db) else None)
    if args.action == "insights":
        if not args.report.exists():
            raise ValueError(f"no report at {args.report}")
        items = insights.run(snapshot, args.assistant_db, args.report.parent, cfg)
        print("AI insights are off" if items is None else f"AI insights published: {', '.join(items) or 'none'}")
        return
    store = Store(args.assistant_db)
    if args.action == "status":
        print("\n".join(status(store, conf, time.time())))
    elif args.action in ("pause", "resume"):
        store.put("paused", args.action == "pause")
        print("The assistant answers nothing until 'assistant resume'" if args.action == "pause" else "The assistant answers again")
        if args.action == "pause":      # the texts already on the page go too, and do not come back
            state, published = store.get("insights"), args.report.parent / insights.FILE
            if state:
                store.put("insights", {**state, "items": {}})
            if published.exists():
                insights.publish(published, {"schema": 1, "items": {}})
                print(f"{published} emptied")
            else:
                print(f"No {published}: give the site's --report, or the AI texts stay on the page until the next analysis")
    elif args.action == "index":
        from .docs import Docs, Embedder
        docs = Docs(cfg=cfg)
        try:
            embedder = Embedder(conf["embedder"], download=args.download)
        except ImportError:
            raise ValueError("fastembed is missing (pip install 'meshinsight[assistant]', Python 3.11 or later): the search uses words alone") from None
        print(f"{docs.index(store, embedder)} of {len(docs.chunks)} passages embedded")
        if args.report.exists():
            live = Docs(cards(snapshot.read()))
            print(f"{live.index(store, embedder, '#live')} of {len(live.chunks)} cards of the current data embedded")
    else:
        from . import evals
        from .docs import Docs, Embedder
        docs = Docs(cfg=cfg)
        try:
            docs.index(store, Embedder(conf["embedder"], download=args.download))
        except Exception as exc:
            print(f"words only, no vector search ({type(exc).__name__})")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        evals.run(snapshot, conf, store, client(conf), args.out, docs, args.case, args.reps, args.yes)
