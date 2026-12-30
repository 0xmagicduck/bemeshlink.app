"""Verify all public dashboards, JSON APIs and the main write-path frontends."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess
import time

REGIONS = json.loads((Path(__file__).resolve().parents[2] / 'meshinsight/belgium-regions.json').read_text())


def check(host, path, ip, expected=200, location='', contents=None, post_origin=None):
    domain = host if '.' in host else f'{host}.bemeshlink.app'
    command = ['curl', '--silent', '--show-error', '--compressed', '--max-time', '20',
               '--write-out', '\n%{http_code}\t%{redirect_url}']
    if ip:
        command += ['--resolve', f'{domain}:443:{ip}']
    if post_origin:
        command += ['--header', f'Origin: {post_origin}', '--header', 'Content-Type: application/json', '--data', '{}']
    output = subprocess.check_output([*command, f'https://{domain}{path}'])
    body, info = output.rsplit(b'\n', 1)
    status, redirect = info.decode().split('\t', 1)
    if int(status) != expected:
        raise ValueError(f'{path} HTTP {status} (attendu {expected})')
    if location != redirect:
        raise ValueError(f'{path} redirection inattendue {redirect!r}')
    if contents and contents not in body:
        raise ValueError(f'{path} contenu inattendu')
    if path == '/healthz' and json.loads(body).get('status') != 'ok':
        raise ValueError(f'{path} état invalide')
    if path == '/api/v1/meta' and not json.loads(body):
        raise ValueError(f'{path} réponse vide')
    if path == '/api/v1/push' and not json.loads(body).get('public_key'):
        raise ValueError(f'{path} clé VAPID absente')


def check_region(code, region, ip, home=False, previous=False):
    host = region['host']
    if code == 'be' and home:
        host = 'bemeshlink.app'
    title = b'<meta property="og:site_name" content="BeMeshLink">'    # in the previous image too, which a rollback checks
    national = 'https://bemeshlink.app' if home else 'https://mesh.bemeshlink.app'
    try:
        if code not in ('be', 'be-bru'):
            for path in ('/', '/api/v1/nodes?limit=1'):
                check(host, path, ip, expected=307, location=national + path)
            check(host, '/sw.js', ip, contents=b'self.registration.unregister()')
            return None
        for path in ('/healthz', '/api/v1/meta', '/api/v1/push'):
            check(host, path, ip)
        check(host, '/', ip, contents=title)
        origin = 'https://' + (host if '.' in host else f'{host}.bemeshlink.app')
        check(host, '/api/v1/wardrive', ip, expected=401, post_origin=origin, contents=b'X-API-Key')
        check(host, '/api/v1/push/subscriptions', ip, expected=400, post_origin=origin,
              contents=b'Invalid push subscription')
        check(host, '/api/v1/push/subscriptions', ip, expected=403, post_origin='https://example.invalid',
              contents=b'Invalid request origin')
        if code == 'be':
            check(host, '/nl', ip, contents=b'<html lang="nl"')
            check(host, '/en', ip, contents=title)
            check(host, '/privacy', ip, contents=b'id="legal"')   # the policy URL the Play listing gives
            if not previous:    # new in 2.72, 2.89 and 2.101: the image before, which a rollback restores, answers 404
                check(host, '/noeud', ip, contents=b'id="nd-form"')   # node rights (config privacy.self_service)
                check(host, '/.well-known/ai-catalog.json', ip, contents=b'"specVersion"')   # new in 2.100
                check(host, '/rejoindre', ip, contents=b'id="settings"')
                check(host, '/support', ip, contents=b'id="su-form"')   # requests (config support.enabled, where /admin is configured)
        return None
    except (ValueError, subprocess.CalledProcessError) as error:
        return f'{host}: {error}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ip', help='send SNI and Host to a specific IPv4 address before DNS changes')
    parser.add_argument('--home', action='store_true', help='check the single national site at bemeshlink.app')
    parser.add_argument('--previous', action='store_true', help='after a rollback: leave out the pages the previous image lacks')
    parser.add_argument('--attempts', type=int, default=1)
    args = parser.parse_args()
    if args.attempts < 1:
        parser.error('--attempts must be positive')
    targets = {'be': REGIONS['be']} if args.home else REGIONS
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for attempt in range(args.attempts):
            futures = {pool.submit(check_region, code, region, args.ip, args.home, args.previous) for code, region in targets.items()}
            errors = sorted(error for item in futures if (error := item.result()))
            if not errors:
                print(f'Carte nationale et services vérifiés sur {len(targets)} domaine(s) HTTPS')
                return
            if attempt + 1 < args.attempts:
                time.sleep(10)
    raise SystemExit('\n'.join(errors))


if __name__ == '__main__':
    main()
