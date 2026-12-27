"""The colour of the film, and its files for the site: the frames of journey.py go through one film-like look, then to H.264 and WebP.

    python3 scripts/blender/grade.py still <frame.png> <out.png>            # the look on one frame
    python3 scripts/blender/grade.py film <frames folder> <sound.wav> <out.mp4> <poster.webp>        # the sound comes from sound.py

The look is a table (.cube) written here and applied by ffmpeg: a print's shoulder and toe, petrol shadows under warm lights, greens held back.
The yellow of the signal (#fdda24) goes through untouched. Nothing to install but ffmpeg."""
from __future__ import annotations

import colorsys
import math
import pathlib
import subprocess
import sys
import tempfile

SIZE = 33                       # points of the table along each axis
RATE, FRAMES, BUDGET, VOICE, POSTER = 24, 288, 2_400_000, 128_000, 80_000        # frames a second, frames, bytes of the film, bits a second of its sound, bytes of the poster


def ease(a: float, b: float, x: float) -> float:
    t = min(1.0, max(0.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def look(r: float, g: float, b: float) -> tuple[float, float, float]:
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    light = 0.2126 * r + 0.7152 * g + 0.0722 * b
    signal = ease(0.045, 0.02, abs(h - 0.138)) * ease(0.5, 0.75, s) * ease(0.3, 0.6, v) if s else 0.0
    # contrast around the middle of a night picture, a soft toe that never quite reaches black
    x = max(light, 1e-6)
    y = 0.014 + 0.986 * x ** 1.08 * (1 + 0.34 * math.exp(-((x - 0.45) / 0.27) ** 2))
    y = y if y < 0.75 else 0.75 + 0.25 * (1 - math.exp(-(y - 0.75) / 0.25))
    out = [c * y / x for c in (r, g, b)]
    # green leans to olive-grey, the rest keeps a little more colour than it had
    green = ease(0.12, 0.02, abs(h - 0.30)) if s else 0.0
    keep = (1.12 - 0.45 * green) * (0.72 + 0.28 * ease(0.02, 0.2, y))      # deep shadows lose their colour, as on film
    out = [y + (c - y) * keep for c in out]
    # split tones: petrol below, tungsten above
    low, high = ease(0.42, 0.02, y), ease(0.28, 0.8, y)
    out = [c + low * k + high * w for c, k, w in zip(out, (-0.016, 0.004, 0.018), (0.022, 0.004, -0.026))]
    return tuple(min(1.0, max(0.0, c * (1 - signal) + o * signal)) for c, o in zip(out, (r, g, b)))


def table(folder: str) -> str:
    path = pathlib.Path(folder, "look.cube")
    steps = [i / (SIZE - 1) for i in range(SIZE)]
    path.write_text(f"LUT_3D_SIZE {SIZE}\n" + "".join("%.6f %.6f %.6f\n" % look(r, g, b) for b in steps for g in steps for r in steps))
    return str(path)


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def chain(cube: str) -> str:
    """Halation round the brightest lights (the red glow of film stock), the look, a slight fall-off to the corners."""
    return (f"format=gbrp16le,split[a][b];[b]curves=all='0/0 0.55/0 1/1',gblur=sigma=14,colorchannelmixer=rr=0.30:gg=0.13:bb=0.03[c];[a][c]blend=all_mode=screen,"
            f"lut3d={cube}:interp=tetrahedral,vignette=angle=PI/7:dither=1")


def main() -> None:
    kind, source, *out = sys.argv[1:]
    with tempfile.TemporaryDirectory() as folder:
        cube = table(folder)
        if kind == "still":
            ffmpeg("-i", source, "-vf", chain(cube) + ",format=rgb24", out[0])
            return
        names = sorted(p.name for p in pathlib.Path(source).glob("*.png"))
        if names != [f"{i:04d}.png" for i in range(FRAMES)]:
            sys.exit(f"{source}: {len(names)} images, where the film has {FRAMES} from 0000.png")
        frames = ["-framerate", str(RATE), "-i", str(pathlib.Path(source, "%04d.png"))]
        rate = int(BUDGET * 8 / (FRAMES / RATE)) - VOICE
        sound, *out = out
        master = str(pathlib.Path(folder, "master.mkv"))
        ffmpeg(*frames, "-vf", chain(cube) + ",format=yuv420p10le", "-c:v", "ffv1", master)
        x264 = ["-c:v", "libx264", "-preset", "veryslow", "-tune", "film", "-profile:v", "high", "-pix_fmt", "yuv420p", "-b:v", str(rate), "-x264-params",
                "aq-mode=3:aq-strength=0.9:deblock=-1,-1:keyint=96", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-vf", "scale=out_color_matrix=bt709:out_range=tv:sws_dither=ed", "-passlogfile", str(pathlib.Path(folder, "pass"))]
        ffmpeg("-i", master, *x264, "-an", "-pass", "1", "-f", "null", "-")
        ffmpeg("-i", master, "-i", sound, *x264, "-c:a", "aac", "-b:a", str(VOICE), "-t", str(FRAMES / RATE), "-pass", "2", "-movflags", "+faststart", out[0])
        for quality in range(86, 20, -4):          # the poster is the first frame of the file itself, so that nothing jumps when it starts
            ffmpeg("-i", out[0], "-frames:v", "1", "-vf", "scale=in_color_matrix=bt709,format=bgra", "-c:v", "libwebp", "-quality", str(quality), "-compression_level", "6", out[1])
            if pathlib.Path(out[1]).stat().st_size <= POSTER:
                break
    print(*(f"{path}: {pathlib.Path(path).stat().st_size} bytes" for path in out), sep="\n")


if __name__ == "__main__":
    main()
