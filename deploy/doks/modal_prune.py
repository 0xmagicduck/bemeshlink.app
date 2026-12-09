"""Stop the Modal apps of former releases.

doks.yml deploys one Modal app per commit (``brumesh-learned-<sha>``, ``brumesh-scan-<sha>``) so the
pods of a release, and a Helm rollback, call the functions of their own version. Run after the
deploy is verified, this keeps the current app and the most recent previous ones of each family
and stops the rest:

    python deploy/doks/modal_prune.py --keep 3 brumesh-learned-<sha> brumesh-scan-<sha>
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import re
import subprocess

FAMILY = re.compile(r'^(.*)-[0-9a-f]{12}$')


def field(app, name):
    # modal >= 1.x prints snake_case keys; older 1.x releases printed the column headers.
    return app.get(name.lower().replace(' ', '_'), app.get(name))


def family_of(name):
    match = FAMILY.match(name or '')
    return match and match.group(1)


def stale(apps, current, keep):
    """Return the ids of the deployed apps to stop, oldest last."""
    stop = []
    for name in current:
        if not family_of(name):
            raise ValueError(f'{name}: not a per-commit app name')
        family = [app for app in apps if field(app, 'State') == 'deployed'
                  and family_of(field(app, 'Description')) == family_of(name)]
        if not any(field(app, 'Description') == name for app in family):
            raise ValueError(f'{name}: not deployed, refusing to prune its family')
        family.sort(key=lambda app: (field(app, 'Description') == name,
                                     datetime.fromisoformat(field(app, 'Created at'))), reverse=True)
        stop += [field(app, 'App ID') for app in family[max(keep, 1):]]
    return stop


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('current', nargs='+', help='app names of the release just deployed')
    parser.add_argument('--keep', type=int, default=3, help='apps kept per family, current included')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    apps = json.loads(subprocess.check_output(['modal', 'app', 'list', '--json']))
    for app_id in stale(apps, args.current, args.keep):
        print(f'stop {app_id}', flush=True)
        if not args.dry_run:
            subprocess.run(['modal', 'app', 'stop', '--yes', app_id], check=True)


if __name__ == '__main__':
    main()
