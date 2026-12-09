"""Run the BruMesh origin on a compute host with RAM-backed runtime files."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from deploy.home.artifacts import sync
from deploy.doks import runtime
from meshinsight.config import load_config
from meshinsight.database import schema_for


RUN = (sys.executable, 'deploy/doks/runtime.py')


def loop():
    if not schema_for(runtime.DATA / 'mesh.db'):
        raise ValueError('The home origin requires a PostgreSQL connection')
    if os.statvfs(runtime.ROOT).f_fsid == os.statvfs('/').f_fsid:
        raise ValueError('Mount a dedicated tmpfs at /srv/brumesh')
    runtime.initialize()
    runtime.caddy(tunnel=True)
    for group in ('be', 'assets'):
        sync(group)
    runtime.refresh_dashboard()
    broker = runtime.ROOT / 'mqtt/mosquitto.conf'
    broker.write_text(Path('deploy/doks/chart/files/mosquitto.conf').read_text())
    rehearsal = os.environ.get('BRUMESH_REHEARSAL') == '1'
    scan = load_config(runtime.CONFIG)['street_scan']['enabled']
    api = runtime.api_args('be', runtime.PORTS['be'], scan)
    api += ['--wardrive-db', str(runtime.DATA / 'wardrive.db'), '--scan-admin']
    services = [api, ('caddy', 'run', '--config', '/generated/Caddyfile', '--adapter', 'caddyfile')]
    if not rehearsal:
        services += [('mosquitto', '-c', str(broker)), (*RUN, 'ingest'), (*RUN, 'scan')]
    periods = {'collect': 900, 'national': 1800, 'scan-cleanup': 1800}
    tick = time.monotonic()
    due = {name: tick + delay for name, delay in zip(periods, (2, 60, 300))}
    jobs = {}
    children = []
    try:
        for command in services:
            children.append(subprocess.Popen(command))
        while True:
            for command, child in zip(services, children):
                if (result := child.poll()) is not None:
                    raise RuntimeError(f'{command[0]} {command[-1]} exited with status {result}')
            if not rehearsal:
                for name, child in list(jobs.items()):
                    if (result := child.poll()) is None:
                        continue
                    del jobs[name]
                    if result:
                        print(f'{name} exited with status {result}', flush=True)
                for name, at in due.items():
                    if name not in jobs and time.monotonic() >= at:
                        jobs[name] = subprocess.Popen([sys.executable, __file__, name])
                        due[name] = time.monotonic() + periods[name]
            time.sleep(2)
    finally:
        for child in (*children, *jobs.values()):
            if child.poll() is None:
                child.terminate()
        for child in (*children, *jobs.values()):
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def job(name):
    if name == 'collect':
        args = [*runtime.MESH, '--db', str(runtime.DATA / 'mesh.db'), '--quiet', 'collect']
        subprocess.run(args, check=True)
    else:
        subprocess.run([*RUN, name], check=True)
    if name == 'national':
        sync('be', upload=True)


def stop(signum, _frame):
    raise SystemExit(128 + signum)


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if len(sys.argv) > 1:
        job(sys.argv[1])
    else:
        loop()
