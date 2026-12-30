"""Run the BeMeshLink origin on a compute host with RAM-backed runtime files, on one machine at a time (lease.py)."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

from deploy.home.artifacts import sync
from deploy.home.lease import AFTER_GIVE_S, TUNNEL, Lease, holder
from deploy.doks import runtime
from meshinsight import assistant, repeaters
from meshinsight.config import enabled_sources, load_config, local_broker
from meshinsight.database import schema_for
from meshinsight.store import Store


RUN = (sys.executable, 'deploy/doks/runtime.py')
RETRY_S = (5, 300)            # first and longest pause before a collector that stopped is started again
STEADY_S = 600                # a collector that ran this long starts over from the first pause
STOP_S = 40                   # everything must be down before `docker stop -t 60` kills the container
PERIODS = {'national': 1800, 'compute': 900, 'map': 86400, 'scans': 60}
FIRST = {'national': 60, 'compute': 180, 'map': 600, 'scans': 120}
# A stuck run holds its place in the cycle for good, so every job has a time limit.
LIMITS = {'national': 2700, 'compute': 900, 'map': 900, 'scans': 6000}


class Service:
    """A long-running process. Losing the API, Caddy or the broker (``fatal``) stops the container, which
    Docker restarts; a collector is started again on its own, so a feed error leaves the site up."""

    def __init__(self, name, command, fatal=False):
        self.name, self.command, self.fatal = name, command, fatal
        self.child, self.retry_at, self.delay = None, 0.0, RETRY_S[0]

    def start(self, now):
        self.started = now
        self.child = subprocess.Popen(self.command)
        return self.child

    def watch(self, now):
        if self.child is None:
            if now >= self.retry_at:
                self.start(now)
            return
        if (status := self.child.poll()) is None:
            return
        if self.fatal:
            raise RuntimeError(f'{self.name} exited with status {status}')
        if now - self.started >= STEADY_S:
            self.delay = RETRY_S[0]
        print(f'{self.name} exited with status {status}, next start in {self.delay} s', flush=True)
        self.child, self.retry_at = None, now + self.delay
        self.delay = min(self.delay * 2, RETRY_S[1])


def signal_job(child, signum):
    """Signal a job and everything it started: each job leads its own process group."""
    try:
        os.killpg(child.pid, signum)
    except ProcessLookupError:
        pass


def watch_job(name, child, started, now, grace_s=30):
    """Whether the job is over. Past its limit it is asked to stop, then killed."""
    late = now - started - LIMITS[name]
    if (status := child.poll()) is not None:
        if status:
            print(f'{name} exited with status {status}', flush=True)
        if late >= 0:
            signal_job(child, signal.SIGKILL)       # whatever the job started and left behind
        return True
    if late >= 0:
        print(f'{name} passed its limit of {LIMITS[name]} s, stopping it', flush=True)
        signal_job(child, signal.SIGKILL if late >= grace_s else signal.SIGTERM)
    return False


def shut_down(services, jobs):
    """Stop everything at once under one deadline."""
    children = [service.child for service in services if service.child is not None]
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child, _ in jobs.values():
        signal_job(child, signal.SIGTERM)
    until = time.monotonic() + STOP_S
    for child in (*children, *(child for child, _ in jobs.values())):
        try:
            child.wait(timeout=max(0.1, until - time.monotonic()))
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
    for child, _ in jobs.values():
        signal_job(child, signal.SIGKILL)


def wait_for_port(process, port, name):
    until = time.monotonic() + 10
    while process.poll() is None and time.monotonic() < until:
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.25)
    raise RuntimeError(f'{name} did not start')


def loop():
    if not schema_for(runtime.DATA / 'mesh.db'):
        raise ValueError('The home origin requires a PostgreSQL connection')
    if os.statvfs(runtime.ROOT).f_fsid == os.statvfs('/').f_fsid:
        raise ValueError('Mount a dedicated tmpfs at /srv/brumesh')
    runtime.initialize()
    runtime.caddy(tunnel=True)
    sync('be')
    if os.environ.get('BRUMESH_REHEARSAL') == '1':
        return origin()
    lease = Lease()
    if lease.wait():
        try:
            sync('be')              # the last report of the machine that led
        except Exception as exc:    # the one of this machine's own start is there
            print(f'Older report kept: {type(exc).__name__}: {exc}', flush=True)
    try:
        origin(lease)
    except Exception:               # not SystemExit: after a deploy's `docker stop` this machine is back before the lease ends
        if lease.give() and TUNNEL.is_file():
            print('origin: gave the site away after an error', flush=True)      # deploy.yml looks for it
            time.sleep(AFTER_GIVE_S)
        raise


def origin(lease=None):
    """The site itself; without a lease, a rehearsal."""
    rehearsal = lease is None
    runtime.refresh_dashboard()
    cfg = load_config(runtime.CONFIG)
    mqtt_db = None
    # With our broker enabled as a source, the live process stores its receptions: a journal beside it
    # would show each of them twice in the live feed.
    broker_is_source = any(local_broker(src) for src in enabled_sources(cfg, 'mqtt'))
    if not rehearsal and os.environ.get('MESHINSIGHT_MQTT_USER') and not broker_is_source:
        if not os.environ.get('MESHINSIGHT_MQTT_PASSWORD'):
            raise ValueError('MESHINSIGHT_MQTT_PASSWORD is required for MQTT live collection')
        # Separate the public journal from the analytical store: CoreScope can relay
        # the same reception, with its own observation ID and receive timestamp.
        mqtt_db = Path('/tmp/bemeshlink-mqtt.db')
        Store(mqtt_db).close()
    api = runtime.api_args('be', runtime.PORTS['be'])
    if mqtt_db is not None:
        api += ['--live-mqtt-db', str(mqtt_db)]
    api += ['--wardrive-db', str(runtime.DATA / 'wardrive.db')]
    if os.environ.get('BEMESH_FEEDBACK') == '1':
        # Ideas and bugs board (/idees, /ideas): its tables live in the PostgreSQL schema "feedback".
        api += ['--feedback-db', str(runtime.DATA / 'feedback.db')]
    if os.environ.get('BEMESH_IMAGES') == '1':
        # Images shared by link (/partage, /delen, /share): their index lives in the PostgreSQL schema "images", the
        # files in the private bucket of BEMESH_IMAGES_S3_*.
        api += ['--images-db', str(runtime.DATA / 'images.db')]
    if repeaters.active(cfg):
        # What the owners say of their repeaters (/mon-repeteur, /mijn-repeater, /my-repeater), in the PostgreSQL schema "repeaters".
        api += ['--repeaters-db', str(runtime.DATA / 'repeaters.db')]
    # Requests a person answers in /admin (docs/support.md), in the PostgreSQL schema "support". Always given:
    # turned off, the API takes no request but still deletes the old ones on time.
    api += ['--support-db', str(runtime.DATA / 'support.db')]
    if cfg['assistant'].get('enabled', True):
        # Questions answered by Claude (docs/assistant.md): budget and totals live in the PostgreSQL schema "assistant".
        # Without a key the API leaves it out by itself.
        api += ['--assistant-db', str(runtime.DATA / 'assistant.db')]
    if not rehearsal:
        # The AI agents answer real people, by mail and telephone too: never from a rehearsal beside production, which would answer
        # them a second time, and take their appointments. Nor does the owner's Telegram bot, which one machine at a time may read. What they lack here (key, address,
        # password, number), the API says in its log and does without.
        api += ['--support-team', '--support-mail', '--support-phone', '--support-google', '--support-telegram']
    services = []
    jobs = {}

    def launch(name, command, fatal=False):
        services.append(Service(name, command, fatal))
        return services[-1].start(time.monotonic())

    try:
        launch('api', api, fatal=True)
        caddy = launch('caddy', ('caddy', 'run', '--config', '/generated/Caddyfile', '--adapter', 'caddyfile'), fatal=True)
        if not rehearsal and TUNNEL.is_file():
            wait_for_port(caddy, 8780, 'Caddy')
            launch('tunnel', ('cloudflared', 'tunnel', '--no-autoupdate', '--grace-period', '5s', 'run', '--token-file', str(TUNNEL)))
        if not rehearsal:
            sync('assets')
            broker = runtime.ROOT / 'mqtt/mosquitto.conf'
            broker.write_text(Path('deploy/doks/chart/files/mosquitto.conf').read_text())
            wait_for_port(launch('mosquitto', ('mosquitto', '-c', str(broker)), fatal=True), 1883, 'The local MQTT broker')
            if (cfg.get('private_observers') or {}).get('enabled'):
                launch('ingest', (*RUN, 'ingest'))
            launch('live', (*RUN, 'live'))
            if mqtt_db is not None:
                launch('mqtt journal', (*runtime.MESH, '--db', str(mqtt_db), 'mqtt', '--retention-days', '1',
                                        '--blocklist-db', str(runtime.DATA / 'mesh.db')))
        # Collection is continuous (the live process above); a periodic collect job would
        # share its cursor and contend on the same rows, so only national runs on a cycle.
        names = ['national']
        if os.environ.get('BEMESH_COMPUTE_ENABLED') == '1':
            # The national run itself shares its coverage map with the community workers
            # (BEMESH_COMPUTE_COVERAGE=1, compute/grid.py); this only keeps the queue tidy.
            names.append('compute')
        if enabled_sources(cfg, 'meshcore_map'):
            names.append('map')
        if repeaters.scanning(cfg):
            names.append('scans')
        tick = time.monotonic()
        due = {name: tick + FIRST[name] for name in names}
        while True:
            if lease and lease.lost:
                raise RuntimeError('Another machine is the origin now')
            now = time.monotonic()
            for service in services:
                service.watch(now)
            if not rehearsal:
                for name, (child, started) in list(jobs.items()):
                    if watch_job(name, child, started, now):
                        del jobs[name]
                for name, at in due.items():
                    if name not in jobs and now >= at:
                        jobs[name] = (subprocess.Popen([sys.executable, __file__, name], start_new_session=True), now)
                        due[name] = now + PERIODS[name]
            time.sleep(2)
    finally:
        shut_down(services, jobs)


def job(name):
    if name == 'compute':
        subprocess.run([sys.executable, '-m', 'meshinsight.compute', 'maintain', '--config', runtime.CONFIG], check=True)
        return
    if name == 'map':
        subprocess.run([*runtime.MESH, '--db', str(runtime.DATA / 'mesh.db'), 'map-sync'], check=True)
        return
    if name == 'scans':
        # Minutes of every core and gigabytes for one repeater (meshinsight/scans.py): it takes what the site leaves,
        # and is the first to go when memory runs out. What it starts inherits both.
        os.sched_setscheduler(0, os.SCHED_IDLE, os.sched_param(0))
        Path('/proc/self/oom_score_adj').write_text('1000')
        # In the place of this process: a deploy then lets it give the scan back before it stops.
        os.execv(sys.executable, [*runtime.MESH, 'scans', '--repeaters-db', str(runtime.DATA / 'repeaters.db')])
    if name == 'national':
        # Self-service erasures that are due, only when the config turns privacy.erase_queue on. Before the
        # analysis: the report and the snapshot it uploads are then made without them.
        erased = subprocess.run([*runtime.MESH, '--db', str(runtime.DATA / 'mesh.db'), 'node', 'run-queue',
                                 '--state-db', str(runtime.site('be').parent / 'data/state.db')])
        if erased.returncode:
            print(f'Node erasures failed ({erased.returncode}): retried at the next national run', flush=True)
    subprocess.run([*RUN, name], check=True)
    if name == 'national':
        leader = holder()
        if leader and leader[0] != socket.gethostname():
            raise SystemExit(f'Report not kept: {leader[0]} is the origin now')     # its report is newer
        sync('be', upload=True)
        if assistant.active(load_config(runtime.CONFIG)):
            # a failing AI brief must not fail the analysis it comments
            try:
                subprocess.run([*runtime.MESH, '--db', str(runtime.DATA / 'mesh.db'), 'assistant', 'insights', '--assistant-db', str(runtime.DATA / 'assistant.db'),
                                '--report', str(runtime.site('be') / 'report.json')], timeout=600)
            except subprocess.TimeoutExpired:
                print('AI insights stopped after 10 minutes', flush=True)


def stop(signum, _frame):
    raise SystemExit(128 + signum)


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if len(sys.argv) > 1:
        job(sys.argv[1])
    else:
        loop()
