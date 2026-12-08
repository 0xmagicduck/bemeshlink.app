"""Create namespaced Secrets from a protected tar of the original /etc files."""
from __future__ import annotations

import argparse
import base64
import json
import shlex
import subprocess
import tarfile
from pathlib import Path


NAMESPACE = 'brumesh'


def read(archive, file):
    with archive.extractfile(archive.getmember(file)) as handle:
        return handle.read()


def env(archive, name, prefixes):
    result = {}
    for line in read(archive, f'etc/brumesh/{name}.env').decode().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        key, value = line.split('=', 1)
        if key.startswith(prefixes):
            result[key] = ' '.join(shlex.split(value))
    return result


def values(archive, vapid_key=None):
    config = json.loads(read(archive, 'etc/brumesh/config.json'))
    if config.get('street_scan', {}).get('enabled'):
        config['street_scan'].update(
            reconstruct_cmd=['/usr/local/bin/python', '-I', '/app/meshinsight/recon.py',
                             '--models', '/srv/brumesh/models/egoblur', '--blur-python', '/usr/local/bin/python',
                             '--blur-device', 'cpu', '--remote', 'modal', '--require-remote', '--blur-timeout', '3600'],
            reconstruct_timeout_s=7200,
        )
    yield 'brumesh-config', {'config.json': json.dumps(config).encode()}
    groups = {
        'brumesh-api': [('push', ('MESHINSIGHT_VAPID_',)), ('wardrive', ('MESHINSIGHT_WARDRIVE_',))],
        'brumesh-scan': [('scan', ('MESHINSIGHT_SCAN_',))],
        'brumesh-private': [('private', ('MESHINSIGHT_PRIVATE_',))],
        'brumesh-spaces': [('spaces', ('SPACES_', 'AWS_'))],
        'brumesh-modal': [('modal', ('MODAL_',))],
    }
    for group, files in groups.items():
        data = {key: value.encode() for name, prefixes in files for key, value in env(archive, name, prefixes).items()}
        if not data:
            raise ValueError(f'{group}: aucun paramètre trouvé')
        if group == 'brumesh-api' and data.get('MESHINSIGHT_VAPID_PRIVATE', b'').startswith(b'/'):
            if vapid_key is None:
                raise ValueError('Le chemin VAPID de production nécessite --vapid-key')
            yield 'brumesh-vapid', {'vapid.pem': vapid_key.read_bytes()}
            data['MESHINSIGHT_VAPID_PRIVATE'] = b'/etc/brumesh-vapid/vapid.pem'
        yield group, data
    yield 'brumesh-broker-auth', {key: read(archive, f'etc/mosquitto/brumesh-private.{key}')
                                 for key in ('passwd', 'acl')}


def apply(name, data, secret_type='Opaque'):
    payload = {'apiVersion': 'v1', 'kind': 'Secret', 'type': secret_type,
               'metadata': {'name': name, 'namespace': NAMESPACE},
               'data': {key: base64.b64encode(value).decode() for key, value in data.items()}}
    process = subprocess.run(['kubectl', 'apply', '--server-side', '--field-manager=brumesh-bootstrap', '-f', '-'],
                             input=json.dumps(payload), text=True, capture_output=True)
    if process.returncode:
        raise SystemExit(f'Impossible d’appliquer {name} (kubectl a renvoyé {process.returncode})')
    print(f'{name} appliqué')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--registry-config', type=Path)
    parser.add_argument('--vapid-key', type=Path)
    args = parser.parse_args()
    with tarfile.open(args.archive) as source:
        for name, data in values(source, args.vapid_key):
            apply(name, data)
    if args.registry_config:
        apply('brumesh-registry', {'.dockerconfigjson': args.registry_config.read_bytes()},
              'kubernetes.io/dockerconfigjson')


if __name__ == '__main__':
    main()
