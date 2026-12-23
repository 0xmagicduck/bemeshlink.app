#!/usr/bin/env python3
"""The ground of the 3D map: web/vendor/belgium-ground-1.bin from the Belgian landscape grid (meshinsight/landscape.py).

    python3 scripts/build_ground.py belgium-landscape.json.gz

Zlib of 1,045,330 elevations, metres rounded, one per 250 m cell, rows south to north: each row minus the one below it, first
the low bytes of all the differences, then the high ones. The lattice is written in frontend/src/lib/engines/depth.js (GROUND)."""
import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from meshinsight.landscape import Landscape  # noqa: E402

grid = Landscape.load(sys.argv[1])
metres = [max(0, round(v / 10)) for v in grid.ground]
cols = grid.cols
steps = struct.pack(f"<{len(metres)}h", *(v - (metres[k - cols] if k >= cols else 0) for k, v in enumerate(metres)))
out = ROOT / "meshinsight" / "web" / "vendor" / "belgium-ground-1.bin"
out.write_bytes(zlib.compress(steps[::2] + steps[1::2], 9))
print(f"{out}: {out.stat().st_size} bytes, {cols} x {grid.rows}, origin {grid.lat}, {grid.lon}, step {grid.dlat}, {grid.dlon}, highest {max(metres)} m")
