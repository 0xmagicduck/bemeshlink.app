"""Transfer a consistent BruMesh state bundle between quiesced production origins.

An online export is useful for rehearsal. Stop every writer for the final export.
A complete bundle lives in a separate directory before activation on the destination.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tarfile
import tempfile


GROUPS = ('data', 'regions', 'scan', 'site', 'mqtt')
IGNORED = {'cache', 'cupy-cache', 'home', 'gpu.lock', '__pycache__'}


def exportable(path, root):
    relative = path.relative_to(root)
    return (relative.parts[0] in GROUPS and not set(relative.parts).intersection(IGNORED)
            and not path.name.endswith(('-wal', '-shm', '-journal', '.lock', '.tmp')))


def digest(path):
    checksum = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


def quick_check(db, path):
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise ValueError(f'Intégrité SQLite invalide pour {path}')


def sqlite_file(path):
    return path.suffix == '.db' and path.name != 'mosquitto.db'


def copy(path, target):
    if sqlite_file(path):
        with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=60)) as src:
            with contextlib.closing(sqlite3.connect(target)) as dst:
                src.backup(dst, pages=4096)
                dst.execute('PRAGMA journal_mode=delete')
                quick_check(dst, path.name)
    else:
        shutil.copyfile(path, target)
    # Caddy uses a different UID and the same GID to serve the generated public files.
    target.chmod(0o640 if 'site' in target.parts else 0o600)


def export(root, bundle):
    with tempfile.TemporaryDirectory(dir=bundle.parent) as tmp:
        stage = Path(tmp)
        files = {}
        for group in GROUPS:
            for path in sorted((root / group).rglob('*')):
                if path.is_symlink() or not path.is_file() or not exportable(path, root):
                    continue
                relative = path.relative_to(root)
                dest = stage / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    copy(path, dest)
                except FileNotFoundError:
                    if sqlite_file(path):
                        raise
                    continue  # transient publisher scratch files in an online rehearsal
                files[relative.as_posix()] = digest(dest)
        if 'data/mesh.db' not in files:
            raise ValueError('Base de collecte absente')
        manifest = stage / 'manifest.json'
        manifest.write_text(json.dumps(files, indent=2) + '\n')
        with tarfile.open(bundle, mode='x:gz', compresslevel=2) as archive:
            archive.add(manifest, arcname='manifest.json')
            for name in files:
                archive.add(stage / name, arcname=name)
    print(f'{len(files)} fichiers exportés, dont {sum(sqlite_file(Path(name)) for name in files)} bases SQLite')


def stage(bundle, root):
    root.mkdir(mode=0o700)
    with tarfile.open(bundle, mode='r:gz') as archive:
        member = archive.next()
        if member is None or member.name != 'manifest.json' or not member.isfile():
            raise ValueError('Manifeste absent')
        with archive.extractfile(member) as source:
            files = json.load(source)
        if 'data/mesh.db' not in files:
            raise ValueError('Base de collecte absente')
        names = set()
        while (member := archive.next()) is not None:
            part = Path(member.name)
            if (not member.isfile() or part.is_absolute() or '..' in part.parts or member.name not in files
                    or member.name in names or not exportable(root / part, root)):
                raise ValueError('Membre de bundle invalide')
            path = root / part
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as source, path.open('xb') as destination:
                shutil.copyfileobj(source, destination)
            if digest(path) != files[member.name]:
                raise ValueError(f'Empreinte invalide pour {part}')
            if sqlite_file(path):
                with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                    quick_check(db, part)
            path.chmod(0o640 if 'site' in part.parts else 0o600)
            names.add(member.name)
        if names != files.keys():
            raise ValueError('Bundle incomplet')
    print(f'{len(files)} fichiers vérifiés et prêts à installer')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('export', 'stage'))
    parser.add_argument('root', type=Path)
    parser.add_argument('bundle', type=Path)
    args = parser.parse_args()
    if args.action == 'export':
        export(args.root, args.bundle)
    else:
        stage(args.bundle, args.root)


if __name__ == '__main__':
    main()
