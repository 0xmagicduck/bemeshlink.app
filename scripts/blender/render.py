"""Render journey.py on any Linux x64 machine with an NVIDIA card: nothing to install but Python and Blender's few system libraries.

    apt-get install -y python3 xz-utils libx11-6 libxi6 libxxf86vm1 libxfixes3 libxrender1 libxkbcommon0 libsm6 libice6 libgl1 libegl1 libgomp1 libxext6
    python3 render.py prepare <folder>                                        # the official Blender, checked, and the scans
    python3 render.py stills <folder> <out> 0,72 [journey.py options...]      # some frames
    python3 render.py film <folder> <out> <cut> [1/2] [options...]            # every frame still missing from <out>, or a share of them: 1/2 here, 2/2 there

The film was rendered on rented RTX 4090s (vast.ai). The scans (ground, bricks, firs, moss, sky...) come from Poly Haven, CC0: no credit is due
and nothing of them is committed."""
from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import sys
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BLENDER = "blender-5.2.6-linux-x64"
SHA256 = "cb46b4a3f2cb033e4a1813d024ca5b184bd8738194e5aca8e6d313cd8a4cde4e"
SCANS = "81b884e3377fae6cb0041732f4b8c619b46bd7df0c8c44f4a4a3b201497e2be0"        # SHA-256 of the list of files and of their MD5s
FRAMES = 288       # 12 s at 24 images a second
MODELS = ["fir_sapling_medium", "grass_medium_01", "grass_medium_02", "moss_01", "rock_moss_set_01",
          "rock_moss_set_02", "fern_02", "dry_branches_medium_01", "fir_tree_01"]
TEXTURES = ["brick_wall_001", "brick_wall_005", "brick_wall_006", "castle_brick_02_red", "dark_brick_wall", "worn_mossy_plasterwall",
            "cobblestone_floor_08", "cobblestone_05", "forest_ground_04", "aerial_grass_rock", "concrete_moss"]
SKIES = ["evening_road_01_puresky"]


def get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "asset-client"}), timeout=300) as answer:
        return answer.read()


def scans(folder: pathlib.Path) -> None:
    jobs = []
    for kind, names in (("models", MODELS), ("textures", TEXTURES), ("skies", SKIES)):
        for name in names:
            files, place = json.loads(get(f"https://api.polyhaven.com/files/{name}")), folder / kind / name
            if kind == "models":
                blend = files["blend"]["1k"]["blend"]
                jobs += [(blend, place / f"{name}.blend")] + [(f, place / path) for path, f in blend["include"].items()]
            elif kind == "textures":
                jobs += [(files[part]["4k"]["jpg"], place / f"{short}.jpg") for part, short in (("Diffuse", "diff"), ("Rough", "rough"), ("Displacement", "disp"))]
            else:
                jobs.append((files["hdri"]["8k"]["exr"], place.with_suffix(".exr")))

    listed = hashlib.sha256("".join(sorted(f"{path.relative_to(folder)} {file['md5']}\n" for file, path in jobs)).encode()).hexdigest()
    if listed != SCANS:
        sys.exit(f"Poly Haven has changed these scans since the film was made ({listed})")

    def save(job):
        file, path = job
        if not path.exists():
            body = get(file["url"])
            if hashlib.md5(body).hexdigest() != file["md5"]:
                raise SystemExit(f"{file['url']}: not what Poly Haven announces")
            path.parent.mkdir(parents=True, exist_ok=True)
            half = path.with_name(path.name + ".part")          # a file with its own name is whole
            half.write_bytes(body)
            half.replace(path)
        return path.stat().st_size
    with ThreadPoolExecutor(12) as pool:
        print(f"scans: {len(jobs)} files, {sum(pool.map(save, jobs)) / 1e6:.0f} MB")


def prepare(folder: pathlib.Path) -> None:
    if not (folder / BLENDER).exists():
        body = get(f"https://download.blender.org/release/Blender5.2/{BLENDER}.tar.xz")
        if hashlib.sha256(body).hexdigest() != SHA256:
            raise SystemExit("Blender: wrong checksum")
        folder.mkdir(parents=True, exist_ok=True)
        archive, half = folder / "blender.tar.xz", folder / "unpacking"
        archive.write_bytes(body)
        with tarfile.open(archive) as tar:
            tar.extractall(half, filter="tar") if hasattr(tarfile, "tar_filter") else tar.extractall(half)
        (half / BLENDER).replace(folder / BLENDER)
        archive.unlink()
    scans(folder / "scans")


def render(folder: pathlib.Path, out: str, frames: list[int], options: list[str]) -> None:
    subprocess.run([str(folder / BLENDER / "blender"), "--background", "--factory-startup", "--python-exit-code", "1", "--python", str(pathlib.Path(__file__).with_name("journey.py")),
                    "--", "--assets", str(folder / "scans"), "--out", out, "--frames", ",".join(map(str, frames)), *options], check=True)


def main() -> None:
    kind, folder, *rest = sys.argv[1:]
    folder = pathlib.Path(folder).resolve()
    if kind == "prepare":
        prepare(folder)
    elif kind == "stills":
        render(folder, rest[0], [int(f) for f in rest[1].split(",")], rest[2:])
    else:
        out, cut, *options = rest
        part, parts = map(int, options.pop(0).split("/")) if options and "/" in options[0] else (1, 1)
        if not 1 <= part <= parts:
            sys.exit("a share is 1/2 or 2/2")
        frames = [f for f in range(FRAMES) if f % parts == part - 1 and not pathlib.Path(out, f"{f:04d}.png").exists()]
        if frames:
            render(folder, out, frames, ["--cut", cut, *options])


if __name__ == "__main__":
    main()
