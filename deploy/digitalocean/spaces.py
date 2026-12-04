"""Upload and retrieve verified snapshot bundles in the private Space."""
from __future__ import annotations

import argparse
import base64
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

import boto3
from botocore.config import Config

from meshinsight.archive import _sha256, restore, snapshot


def client():
    return boto3.client("s3", endpoint_url=os.environ["SPACES_ENDPOINT"], region_name="us-east-1",
                        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                      retries={"mode": "standard", "max_attempts": 5}))


def upload(s3, bucket, prefix, folder):
    bundle = folder / "mesh.sqlite3.gz"
    manifest = folder / "manifest.json"
    info = json.loads(manifest.read_text())
    if _sha256(bundle) != info["sha256"] or bundle.stat().st_size != info["size_bytes"]:
        raise ValueError("local archive does not match manifest")
    key = prefix + "/mesh.sqlite3.gz"
    s3.upload_file(str(bundle), bucket, key,
                   ExtraArgs={"ContentType": "application/gzip", "Metadata": {"sha256": info["sha256"]}})
    remote = s3.head_object(Bucket=bucket, Key=key)
    if remote["ContentLength"] != info["size_bytes"] or remote["Metadata"].get("sha256") != info["sha256"]:
        raise ValueError("Spaces archive size or checksum metadata does not match")
    s3.put_object(Bucket=bucket, Key=prefix + "/manifest.json", Body=manifest.read_bytes(),
                  ContentType="application/json")
    print(f"s3://{bucket}/{prefix} · {info['counts']['observations']} observations", flush=True)
    return info


def publish_current(s3, bucket, prefix, info):
    """Keep a durable copy with the manifest attached to the object itself."""
    manifest = base64.b64encode(json.dumps(info, separators=(",", ":")).encode()).decode("ascii")
    key = "current/mesh.sqlite3.gz"
    s3.copy({"Bucket": bucket, "Key": prefix + "/mesh.sqlite3.gz"}, bucket, key,
            ExtraArgs={"MetadataDirective": "REPLACE", "ContentType": "application/gzip",
                       "Metadata": {"sha256": info["sha256"], "manifest": manifest}})
    remote = s3.head_object(Bucket=bucket, Key=key)
    if remote["ContentLength"] != info["size_bytes"] or remote["Metadata"].get("manifest") != manifest:
        raise ValueError("the durable archive is missing its verified manifest")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=("upload", "backup", "restore"))
    p.add_argument("path", type=Path, help="bundle directory for upload, database path for backup or restore")
    p.add_argument("--prefix", help="object directory below the Space")
    args = p.parse_args()
    s3, bucket = client(), os.environ["SPACES_BUCKET"]
    if args.action == "upload":
        if not args.prefix:
            p.error("upload requires --prefix")
        upload(s3, bucket, args.prefix, args.path)
        return
    with tempfile.TemporaryDirectory(dir=args.path.parent) as tmp:
        folder = Path(tmp)
        if args.action == "backup":
            info = snapshot(args.path, folder)
            stamp = datetime.fromisoformat(info["created_at"]).strftime("%Y/%m/%d/%H%M%SZ")
            prefix = args.prefix or f"snapshots/{stamp}"
            upload(s3, bucket, prefix, folder)
            publish_current(s3, bucket, prefix, info)
            status = folder / "archived.json"
            status.write_text(json.dumps({"prefix": prefix, **info}), encoding="utf-8")
            status.replace(args.path.parent / "archived.json")
        else:
            if not args.prefix:
                p.error("restore requires --prefix")
            if args.prefix == "current":
                key = "current/mesh.sqlite3.gz"
                remote = s3.head_object(Bucket=bucket, Key=key)
                (folder / "manifest.json").write_bytes(base64.b64decode(remote["Metadata"]["manifest"], validate=True))
                version = {"VersionId": remote["VersionId"]} if remote.get("VersionId") else {}
                s3.download_file(bucket, key, str(folder / "mesh.sqlite3.gz"), ExtraArgs=version)
            else:
                for name in ("manifest.json", "mesh.sqlite3.gz"):
                    s3.download_file(bucket, args.prefix + "/" + name, str(folder / name))
            print(json.dumps(restore(folder, args.path)), flush=True)


if __name__ == "__main__":
    main()
