"""Container entry points for the existing BruMesh services."""
from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from meshinsight.belgium import DOMAIN, REGIONS, origin
from meshinsight.config import load_config

ROOT = Path('/srv/brumesh')
CONFIG = '/etc/brumesh/config.json'
DATA = ROOT / 'data'
SCAN = ROOT / 'scan/scan.db'
MESH = [sys.executable, '-m', 'meshinsight', '--config', CONFIG]
DEPLOY = Path('deploy/digitalocean')
PORTS = {'be-bru': 8081, **{code: port for port, code in enumerate(
    (code for code in REGIONS if code != 'be-bru'), 8090)}}


def site(code):
    return ROOT / 'site' if code == 'be-bru' else ROOT / 'regions' / code / 'site'


def initialize():
    umask = os.umask(0o027)
    try:
        for path, mode in [(DATA, 0o700), (SCAN.parent, 0o700), (ROOT / 'mqtt', 0o700),
                           (ROOT / 'tls', 0o2770), (ROOT / 'models', 0o700)]:
            path.mkdir(mode=mode, exist_ok=True)
            path.chmod(mode)
        for code in REGIONS:
            folder = site(code)
            folder.mkdir(mode=0o2750, parents=True, exist_ok=True)
            folder.chmod(0o2750)
            if code != 'be-bru':
                state = folder.parent / 'data'
                state.mkdir(mode=0o700, exist_ok=True)
                state.chmod(0o700)
    finally:
        os.umask(umask)


def caddy():
    shared = (DEPLOY / 'mesh.caddy').read_text()
    blocks = ["{\n\tadmin off\n\thttp_port 8080\n\thttps_port 8443\n}\n",
              "http://:8080 {\n\trespond /runtime-ready 200\n}\n", shared]
    for code, port in PORTS.items():
        host = REGIONS[code]['host']
        home = 'belgium.html' if code == 'be' else 'index.html'
        health = 'mesh-brussels' if code == 'be-bru' else f'mesh-regional-health {port}'
        extra = {'be-bru': '\timport mesh-private-mqtt\n', 'be': '\timport mesh-national\n'}.get(code, '')
        blocks.append(f'{host}.{DOMAIN} {{\n\timport mesh-dashboard {site(code)} {port}\n'
                      f'\timport {health}\n\timport mesh-home {home}\n{extra}}}\n')
    Path('/generated/Caddyfile').write_text('\n'.join(blocks))


def api_args(code, port, scan_enabled):
    args = [*MESH, 'serve', '--port', str(port), '--report', str(site(code) / 'report.json'),
            '--region-code', code]
    if code == 'be-bru':
        args += ['--wardrive-db', str(DATA / 'wardrive.db'), '--push-db', str(DATA / 'push.db'), '--scan-admin']
        if os.environ.get('MESHINSIGHT_VAPID_PUBLIC'):
            args += ['--push-origin', origin(code)]
    else:
        args += ['--public-origin', origin(code), '--mcp-origin', origin(code), '--brand', REGIONS[code]['brand']]
    if scan_enabled:
        args += ['--scan-db', str(SCAN)]
    return args


def apis():
    """Keep every region supervised. Kubelet restarts the group if any API exits."""
    def stop(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    scan_enabled = load_config(CONFIG)['street_scan']['enabled']
    children = []
    try:
        for code, port in PORTS.items():
            children.append((code, subprocess.Popen(api_args(code, port, scan_enabled))))
        while True:
            for code, child in children:
                if (status := child.poll()) is not None:
                    raise SystemExit(f'API {code} exited with status {status}')
            time.sleep(1)
    finally:
        for _, child in children:
            child.terminate()
        for _, child in children:
            child.wait()


def ready():
    for port in PORTS.values():
        with socket.create_connection(('127.0.0.1', port), timeout=0.25):
            pass


def replace(args, priority=0):
    os.nice(priority)
    os.execvp(args[0], args)


def archive():
    base = [sys.executable, str(DEPLOY / 'spaces.py')]
    commands = [('backup', DATA / 'mesh.db'), ('backup-regions', ROOT / 'regions'),
                ('backup-wardrive', DATA / 'wardrive.db'), ('backup-auxiliary', ROOT)]
    os.nice(10)
    failed = [action for action, path in commands if subprocess.run([*base, action, str(path)]).returncode]
    if failed:
        raise SystemExit('Échec des sauvegardes ' + ', '.join(failed))


def main():
    modes = ('init', 'api', 'ready', 'collect', 'regions', 'archive', 'check', 'scan', 'scan-cleanup', 'ingest')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=modes)
    mode = parser.parse_args().mode
    os.umask(0o027 if mode in ('init', 'collect', 'regions', 'check') else 0o077)
    if mode == 'init':
        initialize()
        caddy()
    elif mode == 'api':
        apis()
    elif mode == 'ready':
        ready()
    elif mode == 'archive':
        archive()
    else:
        args, priority = {
            'collect': ([*MESH, '--db', str(DATA / 'mesh.db'), '--quiet', 'run', '--out', str(ROOT / 'site')], 0),
            'regions': ([sys.executable, str(DEPLOY / 'regions.py'), 'render'], 5),
            'check': ([sys.executable, str(DEPLOY / 'check.py')], 0),
            'scan': ([*MESH, 'scan-worker', '--scan-db', str(SCAN), '--wardrive-db', str(DATA / 'wardrive.db')], 10),
            'scan-cleanup': ([*MESH, 'scan-cleanup', '--scan-db', str(SCAN)], 10),
            'ingest': ([*MESH, 'private-ingest', '--private-db', str(DATA / 'private.db')], 0),
        }[mode]
        replace(args, priority)


if __name__ == '__main__':
    main()
