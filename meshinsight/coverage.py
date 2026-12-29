"""Can I connect here? Probability that a radio at a given point reaches the main mesh.

For a point and a device (handheld in the street, at a window, antenna on the roof), each live
repeater v of the main mesh (the largest connected group of live repeaters) is reached when the
link works both ways, with the radio model's blockage and shadowing integrated out:

    p_v(delta) = min(p_link(d, dev + delta -> b_v), p_link(e_v -> dev + delta)),

the diffraction loss over the terrain taken at the device's height, p_link with the Gaussian core
of the shadowing (radio.p_link's ``normal``: the Student-t tail is there for mis-resolved hops
between repeaters, and would leave a few percent to every hopeless link of a device). delta is the
device's own unknown effect (site, clutter, antenna) and is common to all of its links:
delta ~ N(0, sigma^2), sigma^2 = s_site^2 + s_dev^2, s_site the spread of a site nobody measured
(planner.site_sigma_db) and s_dev the device's local spread (6 dB in the street, where a step round the
corner changes everything, 4 dB at a window, none on a roof).

The device's offset against an average (mostly rooftop) node is -20 dB in the street (1.5 m
instead of 10-15 m: about 20 dB of height gain at 868 MHz, plus the body and a short antenna),
-10 dB at a window, 0 on the roof. With a clutter grid (clutter.py, from LiDAR surface and
terrain models) the offset follows the buildings around the point: it moves by the typical
rooftop-to-street loss of the region minus the one here, at most 15 dB worse and 6 dB better;
the roof antenna, above its neighbours by definition, keeps its offset.

Links leaving in the same direction cross the same nearby buildings and terrain, so they are not
independent chances: within each 45-degree sector only the best repeater counts (the links of a
sector are taken as fully dependent), and given delta the eight sectors fail independently:

    P(reach) = E_delta[1 - prod_sectors (1 - max_{v in sector} p_v(delta))],

integrated by Gauss-Hermite quadrature: 5 nodes for a point, 3 for the map grid. Counting every
link as an independent chance would let dozens of long shots at a fraction of a percent each add
up to a sizeable probability far from any repeater; both the shared delta and the sectors make
P(reach) lower than that independent formula with the same averaged links, never higher.

The inputs are the report's own (planner.model, planner.nodes, planner.terrain and
coverage.main), so the dashboard's JavaScript port and the API return the same numbers.
"""
from __future__ import annotations

import base64
import math
import zlib

from . import accel
from .parallel import ordered_map, worker_count

from .planner import P_FLOOR, Proj, _bearing
from .radio import p_link, range_km
from .clutter import Clutter
from .learn import Geo, Learned
from .wardrive import Field
from .terrain import REPEATER_HEIGHT_M, Terrain

# probabilists' Gauss-Hermite nodes and weights (weights sum to 1): E[f(Z)], Z ~ N(0, 1)
GH = {
    1: ((0.0, 1.0),),
    3: ((-math.sqrt(3), 1 / 6), (0.0, 2 / 3), (math.sqrt(3), 1 / 6)),
    5: ((-2.856970013872806, 0.011257411327720691), (-1.355626179974266, 0.22207592200561266), (0.0, 8 / 15),
        (1.355626179974266, 0.22207592200561266), (2.856970013872806, 0.011257411327720691)),
}
# device -> (effect in dB against an average, mostly rooftop node; antenna height in metres;
# local spread in dB, shared by all of the device's links)
DEVICES = {"street": (-20.0, 1.5, 6.0), "window": (-10.0, 6.0, 4.0), "roof": (0.0, 10.0, 0.0)}
CLUTTER_DEVICES = ("street", "window")   # below the roofs: their offset follows the buildings around
GRID_KM = 1.0
SECTORS = 8                    # links in the same 45-degree sector count as one chance
GRID_NODATA = 255              # grid byte outside the region; 0..250 encode P(reach)
RAW_GRID_CELLS = 20_000        # up to this many cells the grid is plain base64, beyond zlib-compressed
MAP_STEPS_KM = (0.1, 0.125, 0.2, 0.25, 0.4, 0.5, 1.0, 2.0, 2.5, 4.0, 5.0, 10.0)
# the finest map each engine draws: (cells at most, step at least, quadrature nodes)
MAP_PROFILE = {"gpu": (1_500_000, 0.1, 5), "cpu": (400_000, 0.25, 3), "python": (20_000, None, 3)}
CENTRE_CELLS = 38              # Reach.centre_learned: steps in the region's radius, 4 km apart on Belgium's 152 km
MAX_DISTANCE_KM = 60.0         # the API refuses points farther than this, and outside the region, from its centre
ADVICE = ("street_good", "street_likely", "window", "roof", "repeater")


def sector_of(dx: float, dy: float) -> int:
    """Compass sector (0 = north, clockwise) of the direction (dx east, dy north), as planner._bearing."""
    a = (math.degrees(math.atan2(dx, dy)) + 360) % 360
    return int((a + 180 / SECTORS) // (360 / SECTORS)) % SECTORS


def devices(cfg: dict | None = None) -> dict:
    """The device table; the street handheld follows the planner's companion_offset_db."""
    out = dict(DEVICES)
    street = (cfg or {}).get("companion_offset_db")
    if street is not None:
        out["street"] = (float(street), *DEVICES["street"][1:])
        out["window"] = (float(street) / 2, *DEVICES["window"][1:])
    return out


def advice(by_device: dict) -> str:
    """One key the dashboard turns into a sentence: what would connect this place."""
    if by_device["street"] >= 0.8:
        return "street_good"
    if by_device["street"] >= 0.5:
        return "street_likely"
    if by_device["window"] >= 0.5:
        return "window"
    if by_device["roof"] >= 0.5:
        return "roof"
    return "repeater"


def centre_step_km(radius_km: float) -> float:
    """The lattice of Reach.centre_learned: a mean over some 4,500 points, 2 km apart at the least. On the national
    mesh a lattice of 2 km costs four times as much for the same shift, to 0.001 dB."""
    return max(2.0, radius_km / CENTRE_CELLS)


class Reach:
    """``model``: radio model parameters (mu, beta, xbar, c, tau, block_a0, block_a1).
    ``nodes``: {pk: [lat, lon, tx_effect, rx_effect, ...]} as in the report's planner.nodes.
    ``main``: the main-mesh repeaters a device has to reach. ``names``: optional {pk: name}.
    ``clutter`` and ``clutter_ref`` ({device: typical street loss}): move each device's offset with
    the buildings around the point. ``learned``: the learned layer's payload (learn.py); when it is
    applied, every device link gets its residual and the shadowing left (its ``tau``)."""

    def __init__(self, model: dict, nodes: dict, main, center, *, sigma_db: float, terrain: Terrain | None = None,
                 table: dict | None = None, names: dict | None = None, clutter: Clutter | None = None,
                 clutter_ref: dict | None = None, learned: dict | None = None, field: dict | None = None):
        self.model = dict(model)          # range_km caches into the dict: keep the caller's clean
        self.learned = Learned(learned)
        if self.learned.applied:
            self.model["tau"] = self.learned.tau
        self.P = Proj(*center)
        self.center = tuple(center)
        # the wardriving field (wardrive.Field): the street handheld's chance, corrected where people measured
        self.field = Field.from_json(self.P, field) if field else None
        self.sigma = max(0.0, float(sigma_db))
        self.terrain = terrain
        self.table = table or dict(DEVICES)
        self.names = names or {}
        self.clutter = clutter if clutter_ref else None
        self.clutter_ref = clutter_ref or {}
        self.geo = Geo(terrain, self.clutter)
        main = set(main)
        self.nodes = [(pk, *self.P.xy(n[0], n[1]), n[0], n[1], n[2], n[3]) for pk, n in nodes.items() if pk in main]
        self.max_eff = max((max(n[5], n[6]) for n in self.nodes), default=0.0) + self.learned.max_up

    def _up(self) -> float:
        """The most dB the learned layer can add to a device link."""
        return self.learned.max_up + max(0.0, self.learned.shift) if self.learned.applied else 0.0

    def _cut(self, dev_db: float, z_max: float, sigma: float) -> float:
        """Beyond this distance no link reaches P_FLOOR, even at the best quadrature node."""
        return range_km(self.model, dev_db + z_max * sigma + self.max_eff, 0.0, P_FLOOR)

    def centre_learned(self, radius_km: float, step_km: float | None = None) -> float:
        """Centre the learned residual of street links on the region: the mean residual of every
        link from a lattice of points (``step_km``, centre_step_km's by default) to the repeaters a street device could reach
        from there, negated, becomes the layer's device shift (and is applied here). Returns it."""
        if not self.learned.applied:
            return 0.0
        if self.learned.street_trained:
            # trained on street links (wardrive discoveries) each class at its fitted level: the
            # residual of a street link is identified, and centring it would erase what they taught
            self.learned.shift = 0.0
            return 0.0
        step_km = step_km or centre_step_km(radius_km)
        B = accel.backend()
        if B is not None:
            from .fastgrid import ArrayReach
            with accel.gpu_lock(B):
                return ArrayReach(B, self).centre_learned(radius_km, step_km)
        self.learned.shift = 0.0
        height = self.table["street"][1]
        cut = self._cut(self.table["street"][0], GH[5][-1][0], math.hypot(self.sigma, self.table["street"][2]))
        k = int(radius_km // step_km)
        total = n = 0
        for i in range(-k, k + 1):
            for j in range(-k, k + 1):
                x, y = i * step_km, j * step_km
                if math.hypot(x, y) > radius_km:
                    continue
                lat, lon = self.P.ll(x, y)
                for node in self.nodes:
                    d = math.hypot(node[1] - x, node[2] - y)
                    if d > cut:
                        continue
                    raw = self.terrain.loss((lat, lon), (node[3], node[4]), d, height, REPEATER_HEIGHT_M) if self.terrain else None
                    total += self.learned.device_residual(self.geo, (lat, lon), (node[3], node[4]), node[0], d, h_dev=height,
                                                          e_node=node[5], loss=raw)
                    n += 1
        self.learned.shift = round(-total / n, 3) if n else 0.0
        return self.learned.shift

    def offset(self, lat: float, lon: float, device: str) -> float:
        """The device's effect at this point: its base offset, moved by the buildings around it."""
        dev, height, _ = self.table[device]
        ref = self.clutter_ref.get(device)
        if self.clutter is None or ref is None:
            return dev
        return dev + self.clutter.shift(lat, lon, height, ref)

    def _loss(self, lat, lon, vlat, vlon, d, height):
        if not self.terrain:
            return 0.0
        return self.terrain.loss((lat, lon), (vlat, vlon), d, height, REPEATER_HEIGHT_M) or 0.0

    def link_loss(self, lat, lon, node, d, height) -> float:
        """dB taken off the link between a device here and a repeater ``node`` (a self.nodes
        tuple): the terrain's diffraction, minus the learned residual when the layer is applied."""
        pk, _, _, vlat, vlon, tx, _ = node
        raw = self.terrain.loss((lat, lon), (vlat, vlon), d, height, REPEATER_HEIGHT_M) if self.terrain else None
        loss = raw or 0.0
        if self.learned.applied:
            loss -= self.learned.device_residual(self.geo, (lat, lon), (vlat, vlon), pk, d, h_dev=height, e_node=tx, loss=raw)
        return loss

    def probability(self, lat: float, lon: float, device: str = "street", quad: int = 5, keep: int = 0):
        """P(reach), and with keep > 0 the repeaters most likely to answer: [(p, pk, d, dx, dy)]."""
        top, nodes_q, best = self.tops(lat, lon, device, quad, keep)
        p = min(1.0, max(0.0, sum(w * (1.0 - math.prod(1.0 - q for q in top[k])) for k, (_, w) in enumerate(nodes_q))))
        if self.field is not None and device == "street":
            p = self.field.apply(p, lat, lon)
        best.sort(key=lambda t: -t[0])
        return p, best[:keep]

    def tops(self, lat: float, lon: float, device: str = "street", quad: int = 5, keep: int = 0):
        """(best link per sector at each quadrature node, the nodes, the ``keep`` candidates). A
        link that could not reach P_FLOOR over open ground at the best node is left out before its
        terrain profile: most of the pairs within the longest range of the strongest repeater."""
        _, height, spread = self.table[device]
        dev = self.offset(lat, lon, device)
        sigma = math.hypot(self.sigma, spread)
        nodes_q = GH[quad] if sigma > 0 else GH[1]
        x, y = self.P.xy(lat, lon)
        e_max = dev + nodes_q[-1][0] * sigma + self._up()
        top = [[0.0] * SECTORS for _ in nodes_q]     # best link per sector, per quadrature node
        best = []
        m = self.model
        for node in self.nodes:
            pk, vx, vy, vlat, vlon, tx, rx = node
            dx, dy = vx - x, vy - y
            d = math.hypot(dx, dy)
            if p_link(m, d, e_max, min(tx, rx), normal=True) < P_FLOOR:
                continue
            loss = self.link_loss(lat, lon, node, d, height)
            sector = sector_of(dx, dy)
            avg = 0.0
            for k, (z, w) in enumerate(nodes_q):
                e = dev + z * sigma
                p = min(p_link(m, d, e, rx, terrain_loss_db=loss, normal=True),
                        p_link(m, d, tx, e, terrain_loss_db=loss, normal=True))
                if p > top[k][sector]:
                    top[k][sector] = p
                avg += w * p
            if keep and avg >= 0.005:
                best.append((avg, pk, d, dx, dy))
        return top, nodes_q, best

    def at(self, lat: float, lon: float, device: str = "street", keep: int = 3) -> dict:
        """Everything the "Can I connect here?" card shows, for one point."""
        if device not in self.table:
            raise ValueError("unknown device")
        by_device = {}
        best = []
        for name in self.table:
            p, b = self.probability(lat, lon, name, 5, keep if name == device else 0)
            by_device[name] = round(p, 3)
            if name == device:
                best = b
        cell = self.clutter.at(lat, lon) if self.clutter else None
        return {
            "lat": round(lat, 5), "lon": round(lon, 5), "device": device, "p": by_device[device], "by_device": by_device,
            "advice": advice(by_device),
            "offset_db": {name: round(self.offset(lat, lon, name), 1) for name in self.table},
            "clutter": {"height_m": cell[0], "cover": round(cell[1], 3)} if cell else None,
            "distance_from_center_km": round(math.hypot(*self.P.xy(lat, lon)), 1),
            "best": [{"pk": pk, "name": self.names.get(pk), "p": round(p, 3), "km": round(d, 1), "dir": _bearing(dx, dy)}
                     for p, pk, d, dx, dy in best],
        }

    def grid(self, radius_km: float, step_km: float = GRID_KM, device: str = "street", quad: int = 3, *,
             terrain: Terrain | None = None, max_samples: int | None = None, backend=False, workers: int | None = None,
             distribute=None) -> dict:
        """P(reach) on a square grid over the region, one byte per cell (north row first): plain
        base64 up to RAW_GRID_CELLS cells, beyond zlib of the bytes with each row taken as its
        difference from the row above (``encoding`` "zlib-up"). With an array backend
        (accel.backend(), or ``backend``) every cell is computed at once (fastgrid.py), on
        ``terrain`` when given (a finer map grid than the one the point check reads).
        ``distribute`` (compute.coordinator.Distributor) shares the cells with the community workers; it
        returns None, and the map is computed here, whenever it cannot."""
        backend = accel.backend() if backend is False else backend
        cells = self.grid_cells(radius_km, step_km)
        values = None
        if distribute is not None:
            values = distribute(self, radius_km, step_km, device, quad, terrain, max_samples, backend, cells)
        if values is None:
            values = self.grid_values(cells, device, quad, terrain, max_samples, backend, workers)
        return self.grid_result(radius_km, step_km, cells, values, device, quad, backend)

    def grid_cells(self, radius_km, step_km, rows=None):
        k = int(radius_km // step_km)
        size = 2 * k + 1
        cells = []
        for r in range(size) if rows is None else rows:
            j = k - r                     # north to south
            for i in range(-k, k + 1):
                x, y = i * step_km, j * step_km
                if math.hypot(x, y) <= radius_km:
                    cells.append((r * size + i + k, *self.P.ll(x, y)))
        return cells

    def grid_values(self, cells, device, quad, terrain, max_samples, backend, workers):
        B = backend
        count = worker_count(workers)
        if B is not None and (B.gpu or count == 1 or len(cells) < 128) and cells:
            from .fastgrid import ArrayReach
            with accel.gpu_lock(B):
                AR = ArrayReach(B, self, terrain=terrain, max_samples=max_samples)
                got = AR.probability([c[1] for c in cells], [c[2] for c in cells], device, quad)
                del AR
                B.free()
            values = got.tolist()
        else:
            # GPU work stays in one process. CPU array batches and the pure Python path
            # share the same ordered scheduler, without serialising models for every cell.
            # Arrays earn their set-up on larger batches (a fine national map takes half the time).
            size = 64 if B is None else max(64, min(1024, len(cells) // (8 * count)))
            batches = [cells[i:i + size] for i in range(0, len(cells), size)]
            state = (self, device, quad, B is not None, terrain, max_samples, {})
            values = [p for batch in ordered_map(_grid_batch, state, batches, workers=count,
                                                 chunksize=1, minimum=2) for p in batch]
        return values

    def grid_result(self, radius_km, step_km, cells, values, device, quad, B):
        k = int(radius_km // step_km)
        size = 2 * k + 1
        data = bytearray([GRID_NODATA]) * (size * size)
        for (q, _, _), p in zip(cells, values):
            data[q] = round(p * 250)
        half = (k + 0.5) * step_km
        south, west = self.P.ll(-half, -half)
        north, east = self.P.ll(half, half)
        share = (lambda t: round(sum(1 for v in values if v >= t) / len(values), 3)) if values else (lambda t: None)
        out = {
            "device": device, "step_km": step_km, "size": size, "quadrature": quad,
            "engine": B.name if B is not None else "python",
            "bounds": [[round(south, 5), round(west, 5)], [round(north, 5), round(east, 5)]],
            "share_50": share(0.5), "share_80": share(0.8),
            "expected_km2": round(sum(values) * step_km * step_km, 1), "area_km2": round(len(values) * step_km * step_km, 1),
        }
        out.update(encode_grid(bytes(data), size))
        return out


def encode_grid(raw: bytes, size: int) -> dict:
    """{"data": ...} for a grid's bytes (rows of ``size``), plus "encoding" when compressed."""
    if size * size <= RAW_GRID_CELLS:
        return {"data": base64.b64encode(raw).decode("ascii")}
    up = bytearray(raw[:size])
    for r in range(1, size):
        row, prev = raw[r * size:(r + 1) * size], raw[(r - 1) * size:r * size]
        up += bytes((a - b) & 255 for a, b in zip(row, prev))
    return {"encoding": "zlib-up", "data": base64.b64encode(zlib.compress(bytes(up), 9)).decode("ascii")}


def grid_bytes(grid: dict) -> bytes:
    """The grid's cell bytes, whatever its encoding."""
    raw = base64.b64decode(grid["data"])
    if grid.get("encoding") != "zlib-up":
        return raw
    n = grid["size"]
    out = bytearray(zlib.decompress(raw))
    for r in range(1, n):
        for c in range(r * n, (r + 1) * n):
            out[c] = (out[c] + out[c - n]) & 255
    return bytes(out)


def shift_grid(raw: bytes, logit: float) -> bytes:
    """The grid's bytes with every P moved by ``logit`` on the logit scale: what a change of the
    device offset does to the map. Over 150 residents' points of the national report of 18
    December 2026, 1.9 dB moved each logit by 0.36 (0.32 to 0.46), 0.003 off per point."""
    return raw.translate(bytes(b if b > 250 else round(250 * shift_p(b / 250, logit)) for b in range(256)))


def shift_p(p: float, logit: float) -> float:
    return p if p <= 0 or p >= 1 else 1 / (1 + (1 - p) / p * math.exp(-logit))


def inside_mask(grid: dict, rings) -> bytearray:
    """One byte per grid cell (north row first), 1 where the cell's centre lies inside ``rings``
    (((lat, lon), ...), filled even-odd). A scanline per grid row keeps it linear in the edges."""
    n = grid["size"]
    (south, west), (north, east) = grid["bounds"]
    mask = bytearray(n * n)
    edges = [(a, b) for ring in rings for a, b in zip(ring, ring[1:] + ring[:1]) if a[0] != b[0]]
    for r in range(n):
        lat = north - (r + 0.5) * (north - south) / n
        xs = sorted(a[1] + (lat - a[0]) * (b[1] - a[1]) / (b[0] - a[0]) for a, b in edges if (a[0] > lat) != (b[0] > lat))
        for lo, hi in zip(xs[::2], xs[1::2]):
            c0 = max(0, math.ceil((lo - west) / (east - west) * n - 0.5))
            c1 = min(n - 1, math.floor((hi - west) / (east - west) * n - 0.5))
            for c in range(c0, c1 + 1):
                mask[r * n + c] = 1
    return mask


def inside_share(grid: dict, rings, population=None, at=None) -> dict | None:
    """The grid's shares restricted to the cells inside ``rings`` (inside_mask): the headline
    coverage of a Belgian area, rather than of the disc around it that the grid spans. With a
    population.Population, also the share of the residents there: ``people_50`` / ``people_80``
    live in a cell reached with P >= 0.5 / 0.8, ``people_expected`` is the mean P over residents."""
    if not rings or not grid.get("data"):
        return None
    raw, n, step = grid_bytes(grid), grid["size"], grid["step_km"]
    mask = inside_mask(grid, rings)
    values = [raw[k] / 250 for k in range(n * n) if mask[k] and raw[k] != GRID_NODATA]
    if not values:
        return None
    share = lambda t: round(sum(1 for v in values if v >= t) / len(values), 3)
    out = {"share_50": share(0.5), "share_80": share(0.8), "expected_km2": round(sum(values) * step * step, 1),
           "area_km2": round(len(values) * step * step, 1)}
    if population is not None:
        out.update(people_share(grid, population, mask, raw, at) or {})
    return out


def people_share(grid: dict, population, mask=None, raw=None, at=None) -> dict | None:
    """Residents (population.Population points) by the P of the grid cell they fall in, over the
    cells with a value (and inside ``mask`` when given); None when no resident lands there.
    ``at``: P at each population point itself (residents), read instead of the cell's: a street
    link changes within the hundreds of metres that one cell of the map spans."""
    raw = raw if raw is not None else grid_bytes(grid)
    n = grid["size"]
    (south, west), (north, east) = grid["bounds"]
    total = at50 = at80 = expected = 0.0
    for n_point, (lat, lon, people) in enumerate(population.points):
        r = int((north - lat) / (north - south) * n)
        c = int((lon - west) / (east - west) * n)
        if not (0 <= r < n and 0 <= c < n):
            continue
        k = r * n + c
        if raw[k] == GRID_NODATA or (mask is not None and not mask[k]):
            continue
        p = raw[k] / 250 if at is None or at[n_point] is None else at[n_point]
        total += people
        expected += people * p
        at50 += people if p >= 0.5 else 0.0
        at80 += people if p >= 0.8 else 0.0
    if total <= 0:
        return None
    return {"people_50": round(at50 / total, 3), "people_80": round(at80 / total, 3),
            "people_expected": round(expected / total, 3), "residents": round(total)}


def residents(reach: Reach, population, radius_km: float, quad: int, terrain, max_samples, backend, workers) -> list:
    """P(reach) in the street at every population point of the region's disc (None outside)."""
    out = [None] * len(population.points)
    cells = [(k, lat, lon) for k, (lat, lon, _) in enumerate(population.points) if math.hypot(*reach.P.xy(lat, lon)) <= radius_km]
    for (k, _, _), p in zip(cells, reach.grid_values(cells, "street", quad, terrain, max_samples, backend, workers)):
        out[k] = p
    return out


def map_step(radius_km: float, base_km: float, engine: str, cfg: dict | None = None) -> tuple[float, int]:
    """(grid step, quadrature nodes) of the coverage map for this engine: the finest step of
    MAP_STEPS_KM within the engine's cell budget, never coarser than the configured ``grid_km``.
    ``map_cells`` and ``map_step_km`` in the coverage settings override the profile."""
    cfg = cfg or {}
    cells, floor, quad = MAP_PROFILE.get(engine, MAP_PROFILE["python"])
    if engine == "python":
        return base_km, quad
    cells = int(cfg.get("map_cells", cells))
    floor = float(cfg.get("map_step_km", floor))
    for s in MAP_STEPS_KM:
        if s >= floor and (2 * int(radius_km // s) + 1) ** 2 <= cells:
            return min(s, base_km), quad
    return base_km, quad


def decode_grid(grid: dict) -> list[list[float | None]]:
    """The grid's probabilities, north row first; None outside the region (tests, API users)."""
    raw = grid_bytes(grid)
    n = grid["size"]
    return [[None if raw[r * n + c] == GRID_NODATA else raw[r * n + c] / 250 for c in range(n)] for r in range(n)]


def build(plan: dict, main, center, radius_km: float, *, sigma_db: float, cfg: dict | None = None,
          names: dict | None = None, clutter: Clutter | None = None, learned: dict | None = None,
          field: dict | None = None, terrain_map: Terrain | None = None, workers: int | None = None,
          experiment=None, distribute=None, population=None) -> dict:
    """The report's coverage section, from the planner's published inputs. With an array backend
    the map is finer (map_step) and, given ``terrain_map``, drawn on that terrain (the Belgian
    landscape at full resolution) rather than on the report's own crop. With ``population`` too,
    ``_residents`` carries P at each population point, for people_share: not for the report."""
    if not plan.get("ok"):
        return {"ok": False, "reason": plan.get("reason", "radio model unavailable")}
    cfg = cfg or {}
    table = devices(cfg)
    main = sorted(pk for pk in main if pk in plan["nodes"])
    ref = clutter.reference(center, radius_km, {k: v[1] for k, v in table.items() if k in CLUTTER_DEVICES}) if clutter else None
    learned = learned_section(learned, main)
    reach = Reach(plan["model"], plan["nodes"], main, center, sigma_db=sigma_db, terrain=from_report(plan),
                  table=table, names=names, clutter=clutter, clutter_ref=ref, learned=learned, field=field)
    if learned is not None:
        learned["device_shift"] = reach.centre_learned(radius_km)
    step = float(cfg.get("grid_km", GRID_KM))
    if not math.isfinite(step) or step <= 0 or (2 * int(radius_km // step) + 1) ** 2 > 20000:
        raise ValueError("coverage grid needs a positive step and at most 20,000 cells")
    B = accel.backend()
    engine = B.name if B is not None else "python"
    step, quad = map_step(radius_km, step, engine, cfg)
    grid = reach.grid(radius_km, step, quad=quad, terrain=terrain_map if B is not None else None,
                      max_samples=(terrain_map.max_samples if terrain_map is not None else None), backend=B, workers=workers,
                      distribute=distribute)
    if distribute is not None and getattr(distribute, "stats", None):
        grid["community"] = distribute.stats
    if experiment:
        from .compute.experiment import save
        save(experiment, plan, reach, main, learned, field, terrain_map if B is not None else None,
             radius_km, step, quad, grid)
    if terrain_map is not None and B is not None:
        grid["terrain"] = {"step_km": terrain_map.data.get("step_km"), "max_samples": terrain_map.max_samples,
                           "dataset": terrain_map.data.get("dataset")}
    people = residents(reach, population, radius_km, quad, terrain_map, terrain_map.max_samples if terrain_map is not None else None,
                       B, workers) if population is not None and B is not None else None
    return {
        "ok": True, "_residents": people, "sigma_db": round(reach.sigma, 2), "quadrature": {"point": 5, "grid": quad},
        "devices": {k: {"db": v[0], "height_m": v[1], "spread_db": v[2]} for k, v in table.items()},
        "clutter": clutter_section(clutter, ref),
        "learned": learned,
        "field": {k: field[k] for k in ("step_km", "bandwidth_km", "columns", "cells")} if field else None,
        "main": main, "grid": grid,
        "share_50": grid["share_50"], "share_80": grid["share_80"], "expected_km2": grid["expected_km2"],
        "area_km2": grid["area_km2"],
    }


def learned_section(payload: dict | None, main) -> dict | None:
    """What a device link needs of the learned layer (learn.py), the sector residuals cut down to
    the main mesh: the dashboard and the API score the same trees. None when it is not applied."""
    if not (payload and payload.get("ok") and payload.get("applied")):
        return None
    keep = set(main)
    return {"ok": True, "applied": True, "tau": payload["tau"], "max_up": payload["max_up"], "features": payload["features"],
            "trees": payload["trees"], "te": {pk: v for pk, v in payload["te"].items() if pk in keep},
            "street_effects": {pk: v for pk, v in (payload.get("street_effects") or {}).items() if pk in keep},
            # trained on wardrive discoveries: no centring, and their held-out score for wardrive.evaluate
            "device": payload.get("device"), "street_cv": (payload.get("cv") or {}).get("device")}


def clutter_section(clutter: Clutter | None, ref: dict | None) -> dict | None:
    """The clutter grid as the dashboard and the API read it back, with each device's typical loss."""
    if clutter is None or not ref:
        return None
    keep = ("source", "dataset", "origin", "step", "size", "step_m", "sample_m", "obstacle_m", "mhz", "height", "cover")
    return {**{k: clutter.data[k] for k in keep if k in clutter.data}, "ref_db": ref}


def clutter_from_report(cov: dict) -> tuple[Clutter | None, dict | None]:
    c = cov.get("clutter")
    if not c:
        return None, None
    return Clutter(c), c["ref_db"]


def from_report(plan: dict) -> Terrain | None:
    """The planner's terrain grid as a Terrain, or None."""
    t = plan.get("terrain")
    if not t:
        return None
    return Terrain(t)


def reach_from_report(report: dict, lat: float, lon: float, device: str = "street", terrain: Terrain | None = None,
                      clutter: tuple | None = None) -> dict:
    """The API's /reach: same inputs as the dashboard, read from a published report."""
    plan, cov = report.get("planner") or {}, report.get("coverage") or {}
    if not (plan.get("ok") and cov.get("ok")):
        raise LookupError("coverage unavailable in this snapshot")
    reg = report["meta"]["region"]
    names = {n["pk"]: n.get("name") for n in report.get("nodes", ())}
    table = {k: (v["db"], v["height_m"], v.get("spread_db", 0.0)) for k, v in cov["devices"].items()}
    clutter, ref = clutter if clutter is not None else clutter_from_report(cov)
    reach = Reach(plan["model"], plan["nodes"], cov["main"], (reg["lat"], reg["lon"]), sigma_db=cov["sigma_db"],
                  terrain=terrain if terrain is not None else from_report(plan), table=table, names=names,
                  clutter=clutter, clutter_ref=ref, learned=cov.get("learned"), field=cov.get("field"))
    limit = max(MAX_DISTANCE_KM, float(reg.get("radius_km") or 0.0))   # a national instance covers more than 60 km around its centre
    if math.hypot(*reach.P.xy(lat, lon)) > limit:
        raise ValueError(f"point more than {limit:g} km from the region centre")
    return reach.at(lat, lon, device)


def _grid_batch(state, cells):
    reach, device, quad, arrays, terrain, max_samples, cache = state
    if arrays:
        from .fastgrid import ArrayReach
        # Explicit CPU selection: spawned workers must never probe or allocate a GPU.
        # Keep the array model/terrain for this worker's whole stage, not one copy per batch.
        if "array" not in cache:
            cache["array"] = ArrayReach(accel.backend("cpu"), reach, terrain=terrain, max_samples=max_samples)
        return cache["array"].probability([c[1] for c in cells], [c[2] for c in cells], device, quad).tolist()
    return [reach.probability(lat, lon, device, quad)[0] for _, lat, lon in cells]
