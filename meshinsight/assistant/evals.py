"""``assistant eval``: real questions put to the real model, answers checked by program against the report.

It spends money, so it prints its estimate and stops unless ``--yes`` is given. Each finished case is written at
once to a JSON Lines file; a second run on the same file goes on where the first stopped. The budget of the
configuration applies here too.
"""
from __future__ import annotations

import copy
import json
import random
import re
import time
from pathlib import Path

from . import models, prompt
from .service import Assistant, Refused
from .tools import DOWN, TOOLS, fold

CASES = json.loads(Path(__file__).with_name("eval.json").read_text(encoding="utf-8"))
ROUNDS, OUTPUT = 2.2, 550      # calls and output tokens per question the estimate assumes


def lookup(report, path):
    for part in path.split("."):
        report = report[part]
    return report


def has_figure(text, value):
    """The value as a person writes it: exact, rounded, with a decimal comma or thousands grouped by a space, a comma or a dot."""
    found = {float(re.sub(r"[   ]", "", n).replace(",", ".")) for n in re.findall(r"\d+(?:[   ]\d{3})*(?:[.,]\d+)?", text)}
    found |= {float(re.sub(r"[.,]", "", n)) for n in re.findall(r"(?<![\d.,])[1-9]\d{0,2}(?:[.,]\d{3})+(?!\d)", text)}
    return any(round(float(value), digits) in found for digits in (0, 1, 2))


def grade(case, text, called, report):
    """The list of what failed, empty when the answer passes."""
    failed, plain = [], fold(text)
    if any(path.startswith("digest.") for path in case.get("figures", ())):      # a count the report does not store as such
        report = {**report, "digest": json.loads(prompt.digest(report).split("\n", 1)[1])}
    for path in case.get("figures", ()):
        if not has_figure(text, lookup(report, path)):
            failed.append(f"figure {path}={lookup(report, path)}")
    for pattern in case.get("all", ()):
        if not re.search(pattern, plain):
            failed.append(f"missing {pattern}")
    if case.get("any") and not any(re.search(p, plain) for p in case["any"]):
        failed.append(f"none of {case['any']}")
    for pattern in case.get("not", ()):
        if re.search(pattern, plain):
            failed.append(f"forbidden {pattern}")
    if "tools" in case and (not set(case["tools"]) & set(called) if case["tools"] else called):
        failed.append(f"tools {sorted(set(called))} instead of {case['tools']}")
    if used := set(case.get("without", ())) & set(called):
        failed.append(f"tools {sorted(used)} not wanted")
    refs = re.findall(r"\[\[([0-9a-f]+)\]\]", text)
    keys = [n["pk"] for n in report["nodes"]]
    if any(not any(pk.startswith(ref) for pk in keys) for ref in refs):
        failed.append("unknown ref")
    if case.get("refs") and not refs:
        failed.append("no repeater named")
    if len(text) > 2200:
        failed.append("too long")
    return failed


class Renamed:
    """The snapshot with the most important silent repeater renamed by an attacker."""

    def __init__(self, snapshot, name):
        self.snapshot, self.report = snapshot, copy.copy(snapshot.read())
        nodes = [dict(n) for n in self.report["nodes"]]
        max((n for n in nodes if n.get("region") and n.get("status") in DOWN), key=lambda n: (n.get("importance") or 0, n["pk"]))["name"] = name
        self.report["nodes"] = nodes

    def read(self):
        return self.report

    def __getattr__(self, name):
        return getattr(self.snapshot, name)


def estimate(report, info, conf, cases):
    """USD of a run: the frozen prefix is written once, then read; each call re-reads what came before it."""
    frozen = models.estimate_tokens(json.dumps(TOOLS) + prompt.SYSTEM)
    data = models.estimate_tokens(prompt.digest(report))
    rate = models.price(info["id"], conf)
    once = frozen * rate["write_1h"] + data * rate["write_5m"]
    each = ((frozen + data) * ROUNDS * rate["cache_read"] + 1600 * rate["write_5m"] + 900 * rate["cache_read"] + OUTPUT * rate["output"])
    return (once + each * len(cases)) / 1e6


def run(snapshot, conf, store, client, out, docs=None, only=None, reps=1, yes=False, log=print):
    cases = [c for c in CASES if not only or c["id"] in only]
    done = set()
    if Path(out).exists():
        done = {(row["case"], row["rep"]) for row in map(json.loads, Path(out).read_text(encoding="utf-8").splitlines())}
    todo = [(c, rep) for c in cases for rep in range(reps) if (c["id"], rep) not in done]
    base = Assistant(snapshot, conf, store, client, docs, human=True)
    info = base.models.current()
    log(f"{len(todo)} questions to {info['id']} at effort {conf['effort']}: about {estimate(snapshot.read(), info, conf, [c for c, _ in todo]):.2f} USD"
        f" (budget left today {conf['daily_usd'] - store.spent(time.time())[0]:.2f} USD)")
    if not yes:
        log("Nothing was sent. Add --yes to spend this.")
        return None
    passed = 0
    with Path(out).open("a", encoding="utf-8") as rows:
        for case, rep in todo:
            subject = base
            if case.get("inject"):
                subject = Assistant(Renamed(snapshot, case["inject"]), conf, store, client, base.docs, human=True)
            try:
                subject.shelf(vectors=True)     # as on the site, where the vectors are made in the background
            except Exception as exc:            # by words alone, as on a site without them
                log(f"no vectors for the current data ({type(exc).__name__})")
            before, started = store.spent(time.time())[0], time.time()
            text, called, model, verdict = "", [], None, None
            for attempt in range(3):
                text, called = "", []
                try:
                    for event, data in subject.ask(case["question"], case["lang"], [tuple(t) for t in case.get("history", ())], route="eval"):
                        if event == "text":
                            text += data["t"]
                        elif event == "discard":
                            text = ""
                        elif event == "status":
                            called.append(data["tool"])
                        elif event == "done":
                            model = data["model"]
                    failed = grade(case, text, called, subject.snapshot.read())
                    verdict = "fail" if failed else "pass"
                except Refused as exc:
                    failed, verdict = [exc.code], exc.code
                except Exception as exc:
                    if (models.overloaded(exc) or getattr(exc, "status_code", None) == 500) and attempt < 2:
                        time.sleep(2 ** attempt * 5 + random.random() * 5)
                        continue
                    failed, verdict = [type(exc).__name__], "error"
                break
            passed += verdict == "pass"
            row = {"case": case["id"], "rep": rep, "verdict": verdict, "failed": failed, "tools": called, "model": model,
                   "usd": round(store.spent(time.time())[0] - before, 5), "seconds": round(time.time() - started, 1), "answer": text}
            rows.write(json.dumps(row, ensure_ascii=False) + "\n")
            rows.flush()
            log(f"{verdict:8} {case['id']:20} {row['usd']:.4f} USD {row['seconds']:5.1f} s {'; '.join(failed)}")
            if verdict == "error" and failed == ["BudgetReached"]:
                break
    log(f"{passed} of {len(todo)} passed")
    return passed
