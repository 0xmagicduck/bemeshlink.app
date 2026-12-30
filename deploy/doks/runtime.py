"""Container entry points for the existing BeMeshLink services."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from meshinsight import repeaters
from meshinsight.belgium import DOMAIN, PORTAL, REGIONS, origin
from meshinsight.config import load_config

ROOT = Path('/srv/brumesh')
CONFIG = '/etc/brumesh/config.json'
DATA = ROOT / 'data'
MESH = [sys.executable, '-m', 'meshinsight', '--config', CONFIG]
DEPLOY = Path('deploy/digitalocean')
PORTS = {'be-bru': 8081, 'be': 8090}
GENERATED = Path('/generated')


def site(code):
    return ROOT / 'site' if code == 'be-bru' else ROOT / 'regions' / code / 'site'


def initialize():
    umask = os.umask(0o027)
    try:
        for path, mode in [(DATA, 0o700), (ROOT / 'mqtt', 0o700), (ROOT / 'tls', 0o2770)]:
            path.mkdir(mode=mode, exist_ok=True)
            path.chmod(mode)
        for code in PORTS:
            folder = site(code)
            folder.mkdir(mode=0o2750, parents=True, exist_ok=True)
            folder.chmod(0o2750)
            if code != 'be-bru':
                state = folder.parent / 'data'
                state.mkdir(mode=0o700, exist_ok=True)
                state.chmod(0o700)
    finally:
        os.umask(umask)


def refresh_dashboard():
    """Publish the current interface with the existing national data during a rollout."""
    from meshinsight.render import (ESPTOOL, FLASH_PAGES, MAP_ASSETS, OFFICE, PHONE, PRIVACY_PAGES, SOLAR_PAGES, TROPO_PAGES, WEB, dashboard_view, pack, publish_vendor, render,
                                    render_404, render_flash, render_privacy, render_solar, render_tropo)
    from meshinsight import assistant, support
    from meshinsight.database import exists
    from meshinsight.privacy import Blocklist, scrub_site

    folder = site('be')
    path = folder / 'report.json'
    # the restored site may predate a hiding: no file of it is served before the list was applied
    if path.exists() and exists(DATA / 'mesh.db') and (changed := scrub_site(folder, Blocklist(DATA / 'mesh.db').keys())):
        print(f"[privacy] hidden nodes removed from {', '.join(changed)}", flush=True)
    try:
        with path.open() as stream:
            previous = os.fstat(stream.fileno())
            report = json.load(stream)
    except (FileNotFoundError, json.JSONDecodeError):
        return
    report['meta']['region']['brand'] = REGIONS['be']['brand']
    cfg = load_config(CONFIG)
    report['meta']['region']['node_page'] = cfg['privacy']['self_service'] is True
    report['meta']['region']['tropo'] = cfg['tropo']['enabled'] is True
    report['meta']['region']['channels'] = cfg['channels']['enabled'] is True
    report['meta']['region']['repeater_page'] = repeaters.active(cfg)
    report['meta']['region']['scans'] = repeaters.scanning(cfg)
    report['meta']['region']['sky'] = cfg['sky']['enabled'] is True
    ask, human = assistant.active(cfg), support.active(cfg)
    report['meta']['region']['support_page'] = human
    with TemporaryDirectory(dir=folder) as temp:
        stage = Path(temp)
        view = dashboard_view(report)
        for name, slim in (('dashboard.v2.json', pack(view)), ('dashboard.json', view)):
            (stage / name).write_text(json.dumps(slim, separators=(',', ':')), encoding='utf-8')
        render(report, stage / 'index.html', ask=ask, support=human)
        render(report, stage / 'index.nl.html', lang='nl', ask=ask, support=human)
        render(report, stage / 'index.en.html', lang='en', ask=ask, support=human)
        brand = report['meta']['region'].get('brand', 'BeMeshLink')
        for lang, page in FLASH_PAGES.items():   # the menu links to the T-Deck flasher
            (stage / page).write_text(render_flash(lang, brand, PORTAL[:-1]), encoding='utf-8')
        for lang, page in SOLAR_PAGES.items():
            (stage / page).write_text(render_solar(lang, brand, PORTAL[:-1]), encoding='utf-8')
        for lang, page in PRIVACY_PAGES.items():   # and to the privacy page, which /privacy serves
            (stage / page).write_text(render_privacy(lang, cfg, brand, PORTAL[:-1]), encoding='utf-8')
        if cfg['tropo']['enabled'] is True:   # its tropo.json comes with the next national run
            for lang, page in TROPO_PAGES.items():
                (stage / page).write_text(render_tropo(lang, brand, PORTAL[:-1]), encoding='utf-8')
                (stage / page).replace(folder / page)
        (stage / '404.html').write_text(render_404(brand), encoding='utf-8')
        # The restored snapshot holds no vendor/: the page needs its map library before the next national run.
        (stage / 'vendor').mkdir(exist_ok=True)
        icons = ('app-192.png', 'app-512.png')
        for name in (*icons, *MAP_ASSETS.values(), *OFFICE.values(), ESPTOOL, *PHONE):
            shutil.copyfile(WEB / name, stage / name)
        if not os.path.samestat(previous, path.stat()):
            return  # the national job has published a newer snapshot
        publish_vendor(stage, folder)
        for name in (*icons, *FLASH_PAGES.values(), *SOLAR_PAGES.values(), *PRIVACY_PAGES.values(), '404.html', 'dashboard.json', 'dashboard.v2.json', 'index.nl.html', 'index.en.html', 'index.html'):
            (stage / name).replace(folder / name)


# Caddy writes no access log, but a warning about a visitor who left, or an upstream that failed, carries the whole
# request: address, URL with its query, headers. The privacy page promises none of that is kept.
CADDY_LOG = "\tlog {\n\t\tformat filter {\n\t\t\twrap json\n\t\t\tfields {\n\t\t\t\trequest delete\n\t\t\t}\n\t\t}\n\t}\n"


def caddy(tunnel=False):
    shared = (DEPLOY / 'mesh.caddy').read_text()
    national_host = f"{REGIONS['be']['host']}.{DOMAIN}"
    national, brussels = PORTS['be'], PORTS['be-bru']
    hosts = ', '.join(f"{area['host']}.{DOMAIN}" for code, area in REGIONS.items() if code not in PORTS)
    if tunnel:
        from meshinsight import discovery
        from meshinsight.sources.mqtt import DEFAULT_HOST

        global_options = ("{\n" + CADDY_LOG + "\tadmin off\n\tauto_https off\n\tdefault_bind 127.0.0.1\n"
                          "\tservers {\n\t\ttrusted_proxies static 127.0.0.1/32\n"
                          "\t\tclient_ip_headers CF-Connecting-IP\n\t}\n}\n")
        shared = shared.replace('trusted_proxies 10.77.0.1/32', 'header_up X-Forwarded-For {client_ip}')
        compute_routes = ""
        worker_proxy = ""
        if os.environ.get("BEMESH_COMPUTE_ENABLED") == "1":
            from meshinsight.compute.service import from_environment
            worker = from_environment().worker_host
            if worker == DOMAIN:
                raise ValueError("Le domaine des workers doit être distinct du site")
            compute_routes = f"""    @compute_admin path /admin /admin/* /worker-install
    handle @compute_admin {{
        header Cache-Control no-store
        reverse_proxy 127.0.0.1:{national} {{
            header_up X-Forwarded-For {{client_ip}}
        }}
    }}
"""
            worker_proxy = f"""http://{worker}:8780 {{
    @compute_worker path /api/compute/v1/*
    handle @compute_worker {{
        reverse_proxy 127.0.0.1:{national} {{
            header_up X-Forwarded-For {{client_ip}}
        }}
    }}
    handle {{
        respond 404
    }}
}}
"""
        from meshinsight.compute.community import API as COMMUNITY_API, ASSETS, PAGES, enabled
        boards = enabled()
        if boards:
            public_pages = " ".join(path for path, board in PAGES.items() if board in boards)
            compute_routes += f"""    @community path {public_pages} {' '.join(ASSETS)} {COMMUNITY_API}/*
    handle @community {{
        header Cache-Control no-store
        reverse_proxy 127.0.0.1:{national} {{
            header_up X-Forwarded-For {{client_ip}}
        }}
    }}
"""
        blocks = [global_options, shared, f'''http://{DOMAIN}:8780 {{
{compute_routes}
    # What agents read to find the API and the MCP server (meshinsight/discovery.py), and the home's pointer to it.
    # ">": the header is set last, or the answer would carry the site's own Cache-Control beside this one.
    @discovery path {' '.join(discovery.documents())}
    handle @discovery {{
        header >Cache-Control "{discovery.MAX_AGE}"
        reverse_proxy 127.0.0.1:{national} {{
            header_up X-Forwarded-For {{client_ip}}
        }}
    }}
    @home path / /nl /en
    header @home Link `{discovery.LINK}`
    @seo path /robots.txt /sitemap.xml
    handle @seo {{
        root * {GENERATED}
        file_server
    }}
    handle_errors 404 {{
        root * {site('be')}
        rewrite * /404.html
        file_server
    }}
    handle /en {{
        rewrite * /index.en.html
        file_server
    }}
    handle /nl {{
        rewrite * /index.nl.html
        file_server
    }}
    import mesh-dashboard {site('be')} {national}
    import mesh-regional-health {national}
    import mesh-home index.html
    import mesh-private-mqtt
}}
http://{DEFAULT_HOST}:8780 {{
    import mesh-private-mqtt
    handle {{
        respond 404
    }}
}}
''']
        if worker_proxy:
            blocks.append(worker_proxy)
        write_caddy(blocks)
        return
    global_options = "{\n" + CADDY_LOG + "\tadmin off\n\thttp_port 8080\n\thttps_port 8443\n}\n"
    ready_port = 8080
    blocks = [global_options, f"http://:{ready_port} {{\n\trespond /runtime-ready 200\n}}\n", shared,
              f'''{national_host} {{
    @wards {{
        method POST OPTIONS
        path /api/v1/wardrive /api/v1/wardrive/ /wardrive-api.php/*
    }}
    handle @wards {{
        reverse_proxy 127.0.0.1:{brussels}
    }}
    handle /en {{
        rewrite * /index.en.html
        file_server
    }}
    handle /nl {{
        rewrite * /index.nl.html
        file_server
    }}
    import mesh-dashboard {site('be')} {national}
    import mesh-regional-health {national}
    import mesh-home index.html
    import mesh-private-mqtt
}}
{REGIONS['be-bru']['host']}.{DOMAIN} {{
    @push path /api/v1/push /api/v1/push/*
    handle @push {{
        reverse_proxy 127.0.0.1:{national}
    }}
    handle /healthz {{
        root * {site('be-bru')}
        header Cache-Control no-store
        try_files /health.json =503
        file_server
    }}
    import mesh-dashboard {site('be')} {brussels}
    import mesh-home index.html
    import mesh-private-mqtt
}}
{hosts} {{
    header Cache-Control no-store
    handle /sw.js {{
        root * {GENERATED}
        rewrite * /retire-sw.js
        header Content-Type application/javascript
        file_server
    }}
    handle {{
        redir {origin('be')}{{uri}} 307
    }}
}}
''']
    write_caddy(blocks)


def write_caddy(blocks):
    from meshinsight.discovery import ROBOTS
    from meshinsight.render import FLASH_PAGES, GUIDE_PAGES, STATUS_PAGES
    (GENERATED / 'Caddyfile').write_text('\n'.join(blocks))
    (GENERATED / 'robots.txt').write_text(ROBOTS)
    pages = ['', 'nl', 'en', *STATUS_PAGES.values(), *GUIDE_PAGES.values(), *FLASH_PAGES.values(), 'api.html', 'api.nl.html', 'api.en.html', 'solar.html', 'solar.nl.html', 'solar.en.html', 'privacy', 'privacy.nl.html', 'privacy.en.html']
    cfg = load_config(CONFIG)
    if cfg['privacy']['self_service'] is True:
        pages += ['noeud', 'mijn-node', 'node']
    if repeaters.active(cfg):
        pages += [page[1:] for page in repeaters.PAGES]
    if cfg['tropo']['enabled'] is True:
        pages += ['tropo.html', 'tropo.nl.html', 'tropo.en.html']
    if os.environ.get('BEMESH_FEEDBACK') == '1':  # the ideas board exists only when feedback.py is on
        pages += ['idees', 'ideeen', 'ideas']
    if os.environ.get('BEMESH_IMAGES') == '1':    # and image sharing with images.py; the shared images themselves are never listed
        pages += ['partage', 'delen', 'share']
    urls = ''.join(f'  <url><loc>{PORTAL}{page}</loc></url>\n' for page in pages)
    (GENERATED / 'sitemap.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                           f'{urls}</urlset>\n')
    (GENERATED / 'retire-sw.js').write_bytes(Path('deploy/doks/pages/sw.js').read_bytes())


def api_args(code, port):
    args = [*MESH, 'serve', '--port', str(port), '--report', str(site(code) / 'report.json'),
            '--live-db', str(DATA / 'mesh.db')]
    if code != 'be-bru':     # Brussels keeps its state in the packet store itself
        args += ['--state-db', str(site(code).parent / 'data/state.db')]
    if code == 'be-bru':
        args += ['--wardrive-db', str(DATA / 'wardrive.db'), '--public-origin', origin('be-bru')]
    else:
        args += ['--public-origin', origin(code), '--mcp-origin', origin(code), '--brand', REGIONS[code]['brand']]
        if os.environ.get('MESHINSIGHT_VAPID_PUBLIC'):
            args += ['--push-db', str(DATA / 'push.db'),
                     '--push-origin', origin(code), '--push-origin', origin('be-bru'),
                     '--push-origin', f"https://{REGIONS['be']['host']}.{DOMAIN}"]
    return args


def apis():
    """Supervise the national API and the existing Brussels service endpoints."""
    def stop(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    children = []
    try:
        for code, port in PORTS.items():
            children.append((code, subprocess.Popen(api_args(code, port))))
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
    modes = ('init', 'api', 'ready', 'collect', 'live', 'national', 'archive', 'check', 'ingest')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=modes)
    mode = parser.parse_args().mode
    os.umask(0o027 if mode in ('init', 'collect', 'live', 'national', 'check') else 0o077)
    if mode == 'init':
        initialize()
        caddy()
        refresh_dashboard()
    elif mode == 'api':
        apis()
    elif mode == 'ready':
        ready()
    elif mode == 'archive':
        archive()
    else:
        args, priority = {
            'collect': ([*MESH, '--db', str(DATA / 'mesh.db'), '--quiet', 'analyze', '--out', str(ROOT / 'site')], 0),
            'live': ([*MESH, '--db', str(DATA / 'mesh.db'), 'live'], 5),
            'national': ([sys.executable, str(DEPLOY / 'regions.py'), 'render', 'be'], 5),
            'check': ([sys.executable, str(DEPLOY / 'check.py')], 0),
            'ingest': ([*MESH, 'private-ingest', '--private-db', str(DATA / 'private.db')], 0),
        }[mode]
        replace(args, priority)


if __name__ == '__main__':
    main()
