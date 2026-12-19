"""A Node harness header that loads the dashboard's radio models (frontend/src/lib/logic/models.js, an ES
module) as globals, so a test can call reachAt(...) and compare it with the Python model."""
from pathlib import Path

MODELS = Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "logic" / "models.js"
HARNESS = f"""import {{ createRequire }} from "node:module";
const require = createRequire(import.meta.url);
Object.assign(globalThis, await import({MODELS.as_uri()!r}));
"""
