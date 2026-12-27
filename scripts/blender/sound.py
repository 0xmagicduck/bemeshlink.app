"""The sound of the film: twelve seconds, stereo, that close on themselves like the picture.

    blender --background --python scripts/blender/sound.py -- <cache folder> <out.wav>       # or any Python that has numpy

Seven recordings, all CC0 from freesound.org (SOURCES), are cut, tuned and placed; everything else is synthesised here: the notes of
the message, the strikes under the antennas, the pad, the arrival, the echoes of an open valley. Each sound has its place in space, for
two ears. Then a mix by buses (equaliser, compressor, ducking) and a master: tone, mono lows, glue, true-peak limiter, -18 LUFS. Everything is
laid on a ring of LOOP seconds, and every filter and echo runs on that ring, so a tail that passes the end comes back at the start.
Needs ffmpeg to read the recordings and to measure the loudness."""
from __future__ import annotations

import hashlib
import math
import pathlib
import re
import subprocess
import sys
import urllib.request
import wave

import numpy as np

RATE, LOOP = 48000, 12
N = RATE * LOOP
T = np.arange(N) / RATE
F = np.fft.rfftfreq(N, 1 / RATE)
RNG = np.random.default_rng(42)
SEND, ROOF, ROOF_OUT, HILL, HILL_OUT, ARRIVE = 0.95, 2.75, 3.75, 6.0, 7.1, 9.35                # as in journey.py
LOUDNESS, CEILING = -18.0, -1.5                         # LUFS of the whole, dBTP of the highest peak

HEAD = 1_600_001                                        # bytes read of each file: the long ones are ambiences
SOURCES = {                                             # name: page on freesound.org, account number, SHA-256 of those bytes
    "wood": (479430, 3248005, "6c4189405854fb68bf91f02d1316ab0894a5c408ecde73192f4c9c466d1b0931"),  # Quiet Windy Forest (Stereo), Sheyvan
    "leaves": (848978, 12606846, "2bc519ab07ff6c1d27f6fd529cf697e3cbd73806815a7fe411649f28700189f5"),  # Wind rustling leaves through tree Cardiff, at night, gsparrysound
    "village": (845502, 14079354, "93c83c2f15ed46b2021b0c4db42e5d0e36d4c494bcc26dcbaaecc4d8963a4180"),  # Quiet Winter Night, Altenthann, a village at 11 pm
    "bell": (219047, 4056007, "a11ea72a19f9b8e9b44e1699ac432267122db0eccdd29c5bb440954fa57ee332"),  # Church Clock Strikes 1, JarredGibb
    "owl": (864872, 4846901, "0e99f869c95f813f460e4c2eb09e66717fc13f6e7a6f993c90e411309e40b044"),  # Tawny Owl in Molkom, Sweden, sound368
    "relay": (112844, 1965075, "a962fc090b9b7843fe28e57fac836816d401268379479cae393aacce33692c4d"),  # a relay that closes, ID112844
    "tap": (368682, 6142149, "7ad24fcf46a5a04c20007471827c1cc6564db1a333acbc5646e7a78b0ecbf0d5"),  # Knocking On Screen, 02, LilMati
}


# ---------------------------------------------------------------- tools
def db(x):
    return 10 ** (np.asarray(x, float) / 20)


def record(folder, name):
    """One recording as (2, samples), its mean removed."""
    number, account, digest = SOURCES[name]
    file = folder / f"{number}.ogg"
    if not file.exists():
        ask = urllib.request.Request(f"https://cdn.freesound.org/previews/{number // 1000}/{number}_{account}-hq.ogg",
                                     headers={"User-Agent": "Mozilla/5.0", "Range": f"bytes=0-{HEAD - 1}"})
        with urllib.request.urlopen(ask, timeout=120) as answer:
            file.write_bytes(answer.read(HEAD))
    if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
        sys.exit(f"{file} is not the recording this film was mixed with")
    raw = subprocess.run(["ffmpeg", "-v", "fatal", "-i", str(file), "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"], capture_output=True).stdout
    x = np.frombuffer(raw, np.float32).reshape(-1, 2).T.astype(float)
    return x - x.mean(1, keepdims=True)


def cut(x, start, end, fade_in=0.004, fade_out=0.05):
    x = x[..., round(start * RATE):round(end * RATE)].copy()
    a, b = round(fade_in * RATE), round(fade_out * RATE)
    x[..., :a] *= np.linspace(0, 1, a)
    x[..., -b:] *= np.linspace(1, 0, b) ** 2
    return x / np.abs(x).max()


def speed(x, ratio):
    """Slower and lower, as a tape."""
    at = np.arange(int(x.shape[-1] / ratio)) * ratio
    return np.stack([np.interp(at, np.arange(x.shape[-1]), c) for c in np.atleast_2d(x)]).reshape(*x.shape[:-1], -1)


def ring(x, start):
    """Lays a sound on the ring, from `start` seconds."""
    out = np.zeros(x.shape[:-1] + (N,))
    for k in range(0, x.shape[-1], N):
        part = x[..., k:k + N]
        at = (round(start * RATE) + np.arange(part.shape[-1])) % N
        out[..., at] += part
    return out


def bed(x, start, cross=2.0):
    """LOOP seconds of an ambience, its end melted into its beginning."""
    c = round(cross * RATE)
    x = x[:, round(start * RATE):][:, :N + c]
    out, w = x[:, :N].copy(), np.linspace(0, 1, c)
    out[:, :c] = x[:, :c] * np.sqrt(w) + x[:, N:] * np.sqrt(1 - w)
    return out / np.sqrt((out ** 2).mean())


def curve(*points):
    """An automation on the ring through (second, value), smooth between them."""
    t, v = zip(*points)
    t = np.array([t[-1] - LOOP, *t, t[0] + LOOP])
    v = np.array([v[-1], *v, v[0]], float)
    i = np.clip(np.searchsorted(t, T, side="right") - 1, 0, len(t) - 2)
    u = (T - t[i]) / (t[i + 1] - t[i])
    return v[i] + (v[i + 1] - v[i]) * u * u * (3 - 2 * u)


def place(x, pan, away=1.0, up=0.0):
    """A mono sound put in space for two ears: `pan` from left (-1) to right (1), `away` its distance (1 is close), `up` its height in degrees.
    The model is Brown and Duda's (1998): the way round a head, its shadow on the far ear, the echoes of the outer ear that tell the height.
    It moves on headphones, and stays an ordinary stereo picture on speakers."""
    side = np.broadcast_to(np.clip(pan, -1, 1), (N,)) * math.pi / 2
    away = np.broadcast_to(np.asarray(away, float), (N,))
    turn = 2j * np.pi * F
    if up:
        echoes = ((0.5, 1, 2, 1), (-1, 5, 4, 0.5), (0.5, 5, 7, 0.5), (-0.25, 5, 11, 0.5), (0.25, 5, 13, 0.5))
        x = np.fft.irfft(np.fft.rfft(x) * (1 + sum(0.6 * r * np.exp(-turn * (a * math.sin(d * math.radians(90 - up)) + b) / 44100) for r, a, b, d in echoes)), N)
    air = np.clip((away - 1) / 5, 0, 1)                                  # the air takes the highs of what is far
    x = (x * (1 - air) + eq(x, ("lp", 2500)) * air) / away
    head = 0.0875 / 343                                                  # seconds of sound across a head's radius
    spectrum, steps = np.fft.rfft(x), np.linspace(0, math.pi, 9)
    shades = [np.fft.irfft(spectrum * (1 + turn * head / 2 * (1.05 + 0.95 * math.cos(a * 1.2))) / (1 + turn * head / 2), N) for a in steps]
    out = []
    for ear in (-1, 1):
        off = np.arccos(np.clip(np.sin(side) * ear, -1, 1))              # the angle between this ear and the sound
        late = np.where(off < math.pi / 2, 1 - np.cos(off), 1 + off - math.pi / 2) * head
        heard = sum(shade * np.clip(1 - np.abs(off - a) / steps[1], 0, 1) for a, shade in zip(steps, shades))
        out.append(np.interp((T - late) % LOOP, T, heard, period=LOOP))
    return np.stack(out)


def eq(x, *bands):
    """The equaliser. Bands: ("hp"|"lp", Hz[, Q]), ("peak"|"low"|"high", Hz, dB[, Q]); second-order sections, applied on the ring."""
    z = np.exp(-2j * np.pi * F / RATE)
    h = np.ones_like(z)
    for kind, hz, *rest in bands:
        gain = rest.pop(0) if kind in ("peak", "low", "high") else 0
        q, w, a = (rest or [0.707])[0], 2 * math.pi * hz / RATE, 10 ** (gain / 40)
        c, s = math.cos(w), math.sin(w) / (2 * q)
        if kind in ("hp", "lp"):
            k = -1 if kind == "hp" else 1
            up, down = ((1 - k * c) / 2, k * (1 - k * c), (1 - k * c) / 2), (1 + s, -2 * c, 1 - s)
        elif kind == "peak":
            up, down = (1 + s * a, -2 * c, 1 - s * a), (1 + s / a, -2 * c, 1 - s / a)
        else:
            k, r = (1 if kind == "low" else -1), 2 * math.sqrt(a) * s
            up = (a * (a + 1 - k * (a - 1) * c + r), k * 2 * a * (a - 1 - k * (a + 1) * c), a * (a + 1 - k * (a - 1) * c - r))
            down = (a + 1 + k * (a - 1) * c + r, -k * 2 * (a - 1 + k * (a + 1) * c), a + 1 + k * (a - 1) * c - r)
        h = h * (up[0] + up[1] * z + up[2] * z * z) / (down[0] + down[1] * z + down[2] * z * z)
    return np.fft.irfft(np.fft.rfft(x) * h, N)


def open_air(returns, scatter, seed):
    """What comes back outdoors: no walls, so no room. A few returns from facades and hillsides, each later, duller and more blurred than the last,
    and very far under them what a wood scatters. `returns` are (seconds, dB, pan); `scatter` is a level in dB."""
    rng = np.random.default_rng(seed)
    out = np.zeros((2, N))
    for at, loud, pan in returns:
        n = round((0.004 + 0.03 * at) * RATE)
        burst = rng.normal(size=(2, n)) * np.hanning(n)
        burst = ring(burst / np.sqrt((burst ** 2).sum(1, keepdims=True)), at)
        out += eq(burst, ("hp", 200), ("lp", 5200 / (1 + 2.2 * at))) * db(loud) * np.sqrt(np.array([[1 - pan], [1 + pan]]))
    tail = eq(rng.normal(size=(2, N)), ("hp", 300), ("lp", 1800)) * np.clip(T / 0.35, 0, 1) ** 2 * np.exp(-T / 0.42)
    return np.fft.rfft(out + tail / np.sqrt((tail ** 2).sum(1, keepdims=True)) * db(scatter))


def through(x, room):
    return np.fft.irfft(np.fft.rfft(x) * room, N)


def level(x, attack, release):
    """The envelope of a sound, followed at 1 kHz twice round the ring."""
    peak = np.abs(x).reshape(-1, N // 48, 48).max((0, 2)) if x.ndim > 1 else np.abs(x).reshape(-1, 48).max(1)
    up, down, y, out = math.exp(-1 / (attack * 1000)), math.exp(-1 / (release * 1000)), 0.0, np.empty(len(peak))
    for _ in range(2):
        for i, p in enumerate(peak):
            k = up if p > y else down
            y = k * y + (1 - k) * p
            out[i] = y
    return np.interp(T, (np.arange(len(out)) + 0.5) * 48 / RATE, out, period=LOOP)


def squeeze(x, threshold, ratio, attack=0.01, release=0.15):
    """A compressor: what passes `threshold` (dB) comes back by `ratio`."""
    over = np.maximum(20 * np.log10(level(x, attack, release) + 1e-9) - threshold, 0)
    return x * db(-over * (1 - 1 / ratio))


def warm(x, drive):
    return np.tanh(x * drive) / math.tanh(drive)


# ---------------------------------------------------------------- what is synthesised
NOTE = 0.0                                              # the hum of the bell, in hertz: every note is tuned on it (set by `buses`)


def message(start, end, steps):
    """The message in flight: a soft, clear note for each stroke of light, that slides up into its pitch, which is all that is kept of a LoRa chirp
    (the real sweeps, slowed down, are heard as noise). `steps` are multiples of the bell's hum."""
    out = np.zeros(N)
    for k, step in enumerate(steps):
        t = np.arange(round(0.9 * RATE)) / RATE
        hz = NOTE * step * (1 - 0.11 * np.exp(-t / 0.035))
        turn = 2 * np.pi * np.cumsum(hz) / RATE
        note = np.sin(turn) + 0.16 * np.sin(2 * turn) * np.exp(-t / 0.09) + 0.05 * np.sin(3 * turn) * np.exp(-t / 0.05)
        swell = (1 - np.exp(-t / 0.012)) * np.exp(-t / 0.2) * np.minimum((0.9 - t) / 0.2, 1)
        out += ring(note * swell * step ** -0.4, start + (end - start) * 0.92 * k / len(steps))
    return out


def strike(at, weight):
    """The blow under an antenna that lights: a low note that sinks, its harmonics kept for small speakers."""
    t = np.arange(round(1.6 * RATE)) / RATE
    hz = 44 + 62 * np.exp(-t / 0.045)
    return ring(warm(np.sin(2 * np.pi * np.cumsum(hz) / RATE) * np.exp(-t / 0.33) * np.minimum(t / 0.002, 1) * np.minimum((1.6 - t) / 0.4, 1), 1.9) * weight, at)


def struck(at, hz, seconds, bright=1.0, soft=0.004):
    """A small metal bar: a few modes out of tune with each other, the high ones short."""
    t = np.arange(round(seconds * RATE)) / RATE
    x = sum(a * np.sin(2 * np.pi * hz * m * t * (1 + 0.0007 * k)) * np.exp(-t * (3.2 + 1.7 * k) / seconds)
            for k, (m, a) in enumerate(((1, 1), (2.004, 0.42 * bright), (3.011, 0.2 * bright), (5.43, 0.10 * bright), (8.2, 0.05 * bright))))
    return ring(x * np.minimum(t / soft, 1) * np.minimum((seconds - t) / 0.1, 1), at)


def pad(hz, points, seed):
    """One held note: five strings that beat slowly, whole turns of the ring so that it never clicks."""
    rng = np.random.default_rng(seed)
    out = np.zeros((2, N))
    for k in range(5):
        turns = round(hz * LOOP) + (k - 2) * 2
        angle = 2 * np.pi * turns * T / LOOP + rng.uniform(0, 6.3)
        voice = sum(np.sin(h * angle + h) / h ** 1.7 for h in range(1, 8))
        out += voice * np.array([[1 - 0.3 * (k - 2)], [1 + 0.3 * (k - 2)]])
    return out * curve(*points) / 5


# ---------------------------------------------------------------- the film
def buses(folder):
    global NOTE
    get = {name: record(folder, name) for name in SOURCES}
    bell = cut(get["bell"], 0.10, 3.70, 0.001, 1.2)
    spectrum = np.abs(np.fft.rfft(bell.mean(0), 1 << 19))
    hz = np.fft.rfftfreq(1 << 19, 1 / RATE)
    band = (hz > 250) & (hz < 500)
    NOTE = float(hz[band][spectrum[band].argmax()]) / 2                # the strongest partial, an octave down
    print(f"tuned on {NOTE:.1f} Hz")
    mono = lambda x: x.mean(0)
    town = open_air(((0.11, -14, -0.6), (0.19, -17, 0.7), (0.34, -20, -0.2), (0.58, -25, 0.5)), -27, 3)
    hills = open_air(((0.42, -14, 0.6), (0.71, -17, -0.8), (1.18, -21, 0.3), (1.7, -26, -0.4)), -22, 5)

    # where things are in the picture, from left (-1) to right (1), as the camera sees them
    hop = [curve((0.0, 0.15), (1.0, 0.18), (1.5, -0.1), (2.1, -0.6), (2.75, 0.0), (3.4, 0.0)),
           curve((3.4, 0.0), (3.75, 0.0), (4.2, -0.65), (4.9, 0.1), (5.5, 0.4), (6.0, 0.1), (6.6, 0.0)),
           curve((6.6, 0.0), (7.1, 0.0), (7.5, 0.4), (8.0, 0.65), (8.8, 0.5), (9.35, 0.2), (10, 0.2))]

    # ambience: three places recorded at night or in the open, as they are; a head model would only colour them. The village belongs to the
    # ground, the wood to the heights, and a gust goes through the leaves with each flight of the camera.
    height = curve((0.0, 0.0), (2.0, 0.3), (3.6, 0.45), (5.6, 1.0), (7.2, 1.0), (9.2, 0.25), (11.0, 0.0))
    # Their highs are taken down: played softly on small speakers, they are heard as hiss and not as leaves.
    village = eq(bed(get["village"], 22.0), ("hp", 80), ("lp", 2500))
    wood = eq(bed(get["wood"], 3.5), ("hp", 140), ("high", 2200, -9), ("lp", 5000))
    leaves = eq(bed(get["leaves"], 46.0), ("hp", 260), ("high", 3000, -6), ("lp", 7000))
    leaves = leaves / np.sqrt((leaves ** 2).mean())
    gust = curve((0.0, -30), (1.1, -14), (1.8, 0), (2.9, -20), (3.7, -14), (4.5, 0), (5.7, -14), (6.7, -10), (7.5, 0), (9.0, -20), (10.5, -30))
    ambience = village * db(-51 - 4 * height) + wood * db(-54 + 6 * height) + leaves * db(-49 + gust)
    # far away: the church strikes as its clock goes by, an owl answers from the wood
    ambience += through(eq(place(ring(mono(speed(bell, 0.5)), 2.02), curve((2.0, -0.45), (3.2, -0.9), (5.5, -0.9)), 1.6, 25), ("hp", 110), ("lp", 3600), ("peak", 600, -2)), 1 + 1.6 * town) * db(-19)
    owl = eq(place(ring(mono(cut(get["owl"], 6.2, 8.9, 0.05, 0.3)), 4.75), 0.85, 1.5), ("hp", 300), ("lp", 4000))
    ambience += through(owl, 1 + 1.8 * hills) * db(-29)

    # what is close enough to touch
    tap = mono(cut(get["tap"], 0.0, 0.16, 0.001, 0.05))
    relay = mono(cut(get["relay"], 1.44, 1.75, 0.001, 0.1))
    foley = eq(place(ring(tap, SEND - 0.24), -0.25), ("hp", 120), ("peak", 2500, 4)) * db(-9)
    for at, ratio, gain, pan in ((SEND - 0.02, 1.7, -21, 0.2), (ROOF, 0.85, -12, 0.0), (ROOF_OUT - 0.05, 1.05, -16, 0.0),
                                 (HILL, 0.75, -12, 0.0), (HILL_OUT - 0.05, 0.95, -16, 0.05), (ARRIVE, 1.7, -19, 0.25)):
        foley += place(ring(speed(relay, ratio), at), pan) * db(gain)
    foley = eq(foley, ("hp", 90), ("peak", 380, -3, 1.0), ("peak", 3400, 3, 0.9), ("high", 9000, 2))
    foley = squeeze(foley, -20, 3, 0.002, 0.08) * db(6)

    # the message
    # it leaves close by, crosses over the town or the forest, and comes down on the next antenna. In the open nothing sends it back: no echo at all
    far = [curve((SEND, 0), (2.0, -5), (ROOF, -2)), curve((ROOF_OUT, 0), (4.8, -5), (HILL, -2)), curve((HILL_OUT, 0), (8.2, -6), (ARRIVE, 0))]
    tunes = ((4, 5, 6, 8, 6, 8, 10, 12), (6, 8, 9, 12, 9, 12, 13.5, 16), (16, 12, 10, 8, 10, 8, 6, 8))       # up to the roof, up to the hill, down home
    signal = 0
    for k, (a, b) in enumerate(((SEND, ROOF), (ROOF_OUT, HILL), (HILL_OUT, ARRIVE))):
        signal = signal + place(eq(message(a, b, tunes[k]), ("hp", 300), ("peak", 3000, -2, 0.8)), hop[k]) * db(far[k] - 14)

    # the weight of each relay
    low = eq(strike(ROOF, 0.8) + strike(HILL, 1.0) + strike(ARRIVE, 0.55), ("hp", 32), ("peak", 62, 2, 1.0), ("peak", 240, -4, 1.0), ("lp", 900)) * db(-18)
    low = np.stack([low, low])

    # the music: one note is added by each relay, and the chord closes when the message arrives
    root, fifth, tenth = NOTE, NOTE * 1.5, NOTE * 2.5
    music = pad(root / 2, ((0.4, 0.0), (2.6, 0.12), (3.2, 0.8), (8.8, 0.8), (11.4, 0.0)), 50) + 0.8 * pad(root, ((0.6, 0.0), (2.7, 0.1), (3.1, 0.9), (9.0, 0.7), (11.0, 0.12)), 51)
    music += 0.6 * pad(fifth, ((2.5, 0.0), (5.9, 0.1), (6.4, 1.0), (9.0, 0.8), (11.2, 0.0)), 52) + 0.42 * pad(tenth, ((5.5, 0.0), (9.2, 0.05), (9.8, 1.0), (11.6, 0.0)), 53)
    music = eq(music, ("hp", 55), ("peak", 260, -3, 0.8), ("lp", 1800), ("high", 3000, -6)) * db(-29)
    bars = struck(ROOF, root * 4, 2.2, 0.8) * db(-3) + struck(HILL, fifth * 4, 2.6, 0.8) * db(-3)
    bars += struck(ARRIVE + 0.06, root * 4, 1.6, 0.5) * db(-1) + struck(ARRIVE + 0.21, fifth * 4, 1.8, 0.5) * db(-1) + struck(ARRIVE + 0.36, tenth * 4, 2.2, 0.5)
    bars = eq(place(bars, curve((8.0, 0.0), (9.3, 0.15), (11.5, 0.0)), up=20), ("hp", 250), ("peak", 3000, -2, 1.0), ("lp", 9000)) * db(-22)
    music += bars + through(bars, hills) * db(-5)
    return {"ambience": ambience, "foley": foley, "signal": signal, "low": low, "music": music}


def mix(parts):
    """The message leads: whatever it crosses steps back a little, and leaves it the band it speaks in."""
    lead = level(parts["signal"] + parts["foley"], 0.02, 0.35)
    duck = lambda depth: db(-depth * np.clip(lead / lead.max(), 0, 1))
    parts["ambience"] = eq(parts["ambience"], ("peak", 1500, -2, 0.7)) * duck(4)
    parts["music"] = parts["music"] * duck(2.5)
    return sum(parts.values())


def limit(x, ceiling):
    """No peak above `ceiling`, seen at four times the rate, with 3 ms of warning."""
    wide = np.fft.irfft(np.fft.rfft(x), N * 4) * 4
    peak = np.abs(wide).reshape(2, N, 4).max((0, 2))
    need = np.minimum(1, ceiling / np.maximum(peak, 1e-9))
    ahead = round(0.003 * RATE)
    held = need.copy()
    for shift in range(1, 9):                                            # the lowest gain within 3 ms, by doubling
        step = min(2 ** (shift - 1), ahead)
        held = np.minimum(np.minimum(held, np.roll(held, step)), np.roll(held, -step))
    kernel = np.zeros(N)
    kernel[:ahead], kernel[-ahead:] = 1, 1
    return x * np.fft.irfft(np.fft.rfft(held) * np.fft.rfft(kernel / kernel.sum()), N)


def save(x, path):
    data = np.clip(x.T * 32767 + RNG.triangular(-1, 0, 1, x.T.shape), -32768, 32767).round().astype("<i2")
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2), f.setsampwidth(2), f.setframerate(RATE), f.writeframes(data.tobytes())


def measure(path):
    """Loudness (LUFS), range (LU) and true peak (dBTP) by EBU R128; the film is played twice, as it loops."""
    said = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-stream_loop", "1", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True).stderr
    said = said[said.rindex("Summary:"):]
    return [float(re.search(p + r":\s+(-?[\d.]+)", said)[1]) for p in ("I", "LRA", "Peak")]


def master(x, path):
    x = eq(x, ("hp", 30), ("low", 110, 1.0), ("peak", 280, -1.5, 0.8), ("peak", 3200, 1.2, 0.7), ("high", 9500, 2.0))
    middle, side = x.mean(0), (x[0] - x[1]) / 2
    side = eq(side, ("hp", 130), ("high", 4000, 1.5))                    # the lows stay in the middle, for one small speaker as for two large
    x = np.stack([middle + side, middle - side])
    x = squeeze(x / np.abs(x).max(), -14, 1.8, 0.03, 0.25)
    gain = 1.0
    for _ in range(5):
        y = limit(warm(x * gain, 0.35), float(db(CEILING - 0.3)))
        save(y, path)
        loud, spread, peak = measure(path)
        if abs(loud - LOUDNESS) < 0.1:
            break
        gain *= float(db(LOUDNESS - loud))
    print(f"{path}: {loud} LUFS, range {spread} LU, peak {peak} dBTP")
    assert abs(loud - LOUDNESS) < 0.5 and peak <= CEILING + 0.1, "the master misses its target"


def main():
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    folder, out = pathlib.Path(args[0]), pathlib.Path(args[1])
    folder.mkdir(parents=True, exist_ok=True)
    parts = buses(folder)
    if len(args) > 2:                                                    # each bus alone, to listen to
        pathlib.Path(args[2]).mkdir(parents=True, exist_ok=True)
        for name, x in parts.items():
            save(x, pathlib.Path(args[2], f"{name}.wav"))
    for name, x in parts.items():
        print(f"{name:9} peak {20 * math.log10(np.abs(x).max()):6.1f} dB   mean {10 * math.log10((x ** 2).mean()):6.1f} dB")
    master(mix(parts), out)


if __name__ == "__main__":
    main()
