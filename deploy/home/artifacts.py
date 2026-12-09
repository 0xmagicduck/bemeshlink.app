"""Persist dashboard snapshots and runtime assets in the private Space."""
from __future__ import annotations

from datetime import timezone
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory

from deploy.digitalocean.spaces import client
from deploy.doks.runtime import ROOT, site

PUBLIC = ('index.html', 'index.en.html', 'report.json', 'history.json', 'packets.json', 'alerts.json',
          'manifest.webmanifest', 'manifest.en.webmanifest', 'sw.js', 'app-192.png', 'app-512.png')
ASSETS = ('data/belgium-landscape.json.gz', 'data/brussels-clutter.json', 'data/archived.json',
          'models/egoblur/ego_blur_face_gen2.jit', 'models/egoblur/ego_blur_lp_gen2.jit', 'mqtt/mosquitto.db')


def sync(group, source=ROOT, *, upload=False):
    paths = ASSETS if group == 'assets' else tuple(str(site(group).relative_to(ROOT) / path) for path in PUBLIC)
    s3 = client()
    bucket = os.environ['SPACES_BUCKET']
    key = f'home/{group}.tar.gz'
    with TemporaryDirectory(dir=ROOT if ROOT.exists() else None) as temp:
        bundle = Path(temp) / 'snapshot.tar.gz'
        if upload:
            with tarfile.open(bundle, 'w:gz', compresslevel=2) as archive:
                for name in paths:
                    path = source / name
                    if path.is_file():
                        archive.add(path, arcname=name, recursive=False)
            s3.upload_file(str(bundle), bucket, key, ExtraArgs={'ContentType': 'application/gzip'})
        else:
            s3.download_file(bucket, key, str(bundle))
            with tarfile.open(bundle, 'r:gz') as archive:
                found = set()
                for member in archive:
                    if member.name not in paths or not member.isfile() or member.name in found:
                        raise ValueError(f'Unexpected file in {key}: {member.name}')
                    found.add(member.name)
                    path = source / member.name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(member) as stream, bundle.with_suffix('.part').open('wb') as destination:
                        while block := stream.read(1024 * 1024):
                            destination.write(block)
                    bundle.with_suffix('.part').replace(path)
                report = str((site(group) / 'report.json').relative_to(ROOT)) if group != 'assets' else None
                if report and report not in found:
                    raise ValueError(f'Missing report in {key}')


def check_backup():
    """Use a Spaces timestamp for the Brussels health endpoint."""
    s3 = client()
    obj = s3.head_object(Bucket=os.environ['SPACES_BUCKET'], Key='home/be-bru.tar.gz')
    stamp = obj['LastModified'].astimezone(timezone.utc).isoformat()
    path = ROOT / 'data/archived.json'
    path.with_suffix('.tmp').write_text(f'{{"created_at":"{stamp}"}}\n')
    path.with_suffix('.tmp').replace(path)
