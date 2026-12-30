"""Only expose a green health endpoint while collection and offsite backup are recent."""
import json
import time
from datetime import datetime
from pathlib import Path

root = Path('/srv/brumesh')
health = root / 'site/health.json'
try:
    report = json.loads((root / 'site/report.json').read_text())
    archive = json.loads((root / 'data/archived.json').read_text())
    now = time.time()
    age = now - report['meta']['generated']
    archive_age = now - datetime.fromisoformat(archive['created_at']).timestamp()
    if age > 3600 or archive_age > 7 * 3600 or not report['meta']['counts']['observations']:
        raise ValueError(f'packet age {age / 60:.0f} min; archive age {archive_age / 60:.0f} min')
    stage = health.with_suffix('.tmp')
    stage.write_text(json.dumps({'status': 'ok', 'data_age_seconds': round(age),
                                'archive_age_seconds': round(archive_age)}) + '\n')
    stage.replace(health)
except (OSError, KeyError, ValueError) as error:
    health.unlink(missing_ok=True)
    raise SystemExit(f'BeMeshLink health check failed: {error}') from None
