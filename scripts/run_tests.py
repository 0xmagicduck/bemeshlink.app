#!/usr/bin/env python3
"""Run the whole test suite, one process per test module, several at a time.

Same tests as `python -m unittest discover -s tests`, in a fraction of the time: the modules share nothing (each
builds its stores in its own temporary folder). The modules of SPLIT, which alone would set the duration, run one
process per test class. Prints the output of the parts that fail and exits with 1.

    python3 scripts/run_tests.py [-j N]
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPLIT = ("test_learn",)      # far longer than any other module, and no fixture shared between its classes


def run(module: str) -> tuple[str, int, str, float]:
    start = time.monotonic()
    done = subprocess.run([sys.executable, "-m", "unittest", f"tests.{module}"], cwd=ROOT, capture_output=True, text=True)
    return module, done.returncode, done.stdout + done.stderr, time.monotonic() - start


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 2)
    jobs = parser.parse_args().jobs
    # the largest files first: the longest modules should not start last
    files = sorted((ROOT / "tests").glob("test_*.py"), key=lambda p: -p.stat().st_size)
    modules = [part for p in files for part in (
        [f"{p.stem}.{name}" for name in re.findall(r"^class (\w+)\(.*TestCase\):", p.read_text(encoding="utf-8"), re.M)]
        if p.stem in SPLIT else [p.stem])]
    start, tests, skipped, failed = time.monotonic(), 0, 0, []
    with ThreadPoolExecutor(jobs) as pool:
        for module, code, output, seconds in pool.map(run, modules):
            ran = re.search(r"^Ran (\d+) tests? in", output, re.M)
            tests += int(ran[1]) if ran else 0
            skipped += int(m[1]) if (m := re.search(r"skipped=(\d+)", output)) else 0
            if code or not ran:         # a module that ran nothing (an import that exits) is a failure too
                failed.append(module)
                print(f"\n===== tests.{module} failed ({seconds:.0f} s) =====\n{output}", flush=True)
            else:
                print(f"ok   tests.{module} ({ran[1]} tests, {seconds:.0f} s)", flush=True)
    print(f"\nRan {tests} tests of {len(files)} modules in {time.monotonic() - start:.0f} s (skipped={skipped})")
    if failed:
        print("FAILED: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
