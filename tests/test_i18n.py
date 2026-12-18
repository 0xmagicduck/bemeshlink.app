"""Every dashboard string has a French translation, and fr.json holds no dead keys; nl.json has the same keys.

The dashboard translates with tr("text"), tr('text') and tr`text ${value}`: a template's key is its
literal parts joined with {0}, {1}…; markup is translated piece by piece (the text between tags and
title/aria-label values). The page template (web/index.html) is translated the same way by render.py.
"""
import html
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from meshinsight.render import bundle_js

WEB = Path(__file__).resolve().parent.parent / "meshinsight" / "web"
MESSAGES = json.loads((WEB / "fr.json").read_text(encoding="utf-8"))
DUTCH = json.loads((WEB / "nl.json").read_text(encoding="utf-8"))

# Values translated outside literal markup and tr calls.
DYNAMIC_KEYS = {
    # navigation chosen by the renderer for the national map (render.py)
    "Belgian networks", "Street scan",
    # score pillar names (analysis.py)
    "Repeater liveness", "Repeater reliability", "Topology resilience", "RF link margin", "Resident coverage",
    "Traffic continuity", "Airtime & congestion",
    # "reason" of an unavailable radio model or planner, and its default
    "not enough links", "radio model unavailable",
    # receiver calibration: how the RSSI semantics and the noise floor were obtained (radio.py)
    "assumed", "fitted", "reported", "implausible",
}
# words of the page template that stay as they are in French
UNTRANSLATED = {"BeMeshLink", "Insight", "API", "MCP", "JSON", "OpenStreetMap", "Leaflet", "MeshCore", "EN", "FR"}


def _skip_string(src, i):
    """Index after the string literal (quote at src[i])."""
    quote, i = src[i], i + 1
    while src[i] != quote:
        i += 2 if src[i] == "\\" else 1
    return i + 1


def _template(src, i):
    """Parse the template literal whose backtick is at src[i]: (literal parts, index after it)."""
    parts, buf, i = [], [], i + 1
    while True:
        c = src[i]
        if c == "\\":
            buf.append(src[i:i + 2])
            i += 2
        elif c == "`":
            parts.append("".join(buf))
            return parts, i + 1
        elif src.startswith("${", i):
            parts.append("".join(buf))
            buf = []
            i = _skip_expression(src, i + 2)
        else:
            buf.append(c)
            i += 1


def _skip_expression(src, i):
    depth = 1
    while depth:
        c = src[i]
        if c in "'\"":
            i = _skip_string(src, i)
            continue
        if c == "`":
            i = _template(src, i)[1]
            continue
        depth += {"{": 1, "}": -1}.get(c, 0)
        i += 1
    return i


def _unescape(text):
    return re.sub(r"\\(.)", r"\1", text)


def calls(src):
    """Every tr(...) literal and tr`...` template key in the source."""
    found = []
    for m in re.finditer(r"\btr(\(\s*['\"]|`)", src):
        start = m.end() - 1
        if src[start] == "`":
            parts, _ = _template(src, start)
            found.append(("template", _unescape("".join(p + (f"{{{k}}}" if k < len(parts) - 1 else "")
                                                     for k, p in enumerate(parts))), parts))
        else:
            end = _skip_string(src, start)
            text = _unescape(src[start + 1:end - 1])
            found.append(("string", text, [text]))
    return found


def markup_keys(text):
    """Pieces render-time markup translation looks up: text between tags, title/aria-label values."""
    keys = [k.strip() for k in re.findall(r">([^<>]+)<", text)]
    keys += re.findall(r"\b(?:title|aria-label)=\"([^\"$]+)\"", text)
    # units and symbols between tags (P, km, dB) stay as they are
    return [k for k in keys if re.search(r"[A-Za-z]{3}", k) and "{" not in k]


def needed(kind, key, parts):
    """The keys one call needs: the whole key, or (for markup) each of its translated pieces."""
    if not re.search(r"[A-Za-z]", key) or key in MESSAGES:
        return []
    if re.search(r"</?[a-z][^<>]*>", key):          # real markup: translated piece by piece
        return [k for part in parts for k in markup_keys(part) if k not in MESSAGES]
    return [key]


def template_texts():
    page = (WEB / "index.html").read_text(encoding="utf-8")
    page = re.sub(r"<script>.*?</script>", "", page, flags=re.S)
    texts = [html.unescape(t.strip()) for t in re.findall(r">([^<>]+)<", page)]
    texts += [html.unescape(t) for t in re.findall(
        r"\b(?:aria-label|title|placeholder|content|data-copied|data-failed)=\"([^\"]+)\"", page)]
    return [t for t in texts if re.search(r"[A-Za-z]", t) and not re.fullmatch(r"[\s\W]*__[A-Z_]+__[\s\W]*", t)
            and t not in UNTRANSLATED and not re.fullmatch(r"#[0-9a-f]{6}|width=.*|light dark|website|summary|https://\S+", t)]


class TestTranslations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = bundle_js()
        cls.calls = calls(cls.src)

    def test_extraction_finds_nested_templates(self):
        found = calls('x = tr`A ${n} b ${tr`C ${m}`}`; tr("D"); tr(\'E \\\'q\\\'\')')
        self.assertEqual([k for _, k, _ in found], ["A {0} b {1}", "C {0}", "D", "E 'q'"])

    def test_every_dashboard_string_is_translated(self):
        missing = sorted({k for call in self.calls for k in needed(*call)})
        self.assertEqual(missing, [], "add these to web/fr.json")

    def test_every_template_text_is_translated(self):
        missing = sorted({t for t in template_texts() if t not in MESSAGES})
        self.assertEqual(missing, [], "add these to web/fr.json")

    def test_no_dead_keys(self):
        used = set(template_texts())
        for kind, key, parts in self.calls:
            used.add(key)
            for part in parts:
                used.update(markup_keys(part))
        dead = sorted(k for k in MESSAGES if k not in used and k not in DYNAMIC_KEYS)
        self.assertEqual(dead, [], "remove from web/fr.json or list in DYNAMIC_KEYS")

    def test_dynamic_keys_exist(self):
        self.assertEqual(sorted(DYNAMIC_KEYS - set(MESSAGES)), [])

    def test_dutch_has_every_french_key_and_no_other(self):
        # fr.json is checked for coverage and dead keys above, so the same key set holds nl.json to both rules
        self.assertEqual(sorted(set(MESSAGES) - set(DUTCH)), [], "add these to web/nl.json")
        self.assertEqual(sorted(set(DUTCH) - set(MESSAGES)), [], "remove from web/nl.json")

    def test_placeholders_match(self):
        tokens = r"\{\d+\}|</?[a-z][^<>]*>|__[A-Z_]+__"
        for messages in (MESSAGES, DUTCH):
            for key, value in messages.items():
                self.assertEqual(sorted(re.findall(tokens, key)), sorted(re.findall(tokens, value)), key)


class TestBundle(unittest.TestCase):
    def test_no_duplicate_top_level_names(self):
        names = {}
        for path in sorted((WEB / "js").glob("*.js")):
            for m in re.finditer(r"^  (?:const|let|function|async function)\s+([\w$]+)|^  const \{([^}]+)\} =",
                                 path.read_text(encoding="utf-8"), re.M):
                for name in ([m[1]] if m[1] else [n.split(":")[-1].strip() for n in m[2].split(",")]):
                    self.assertNotIn(name, names, f"{name} in {path.name} and {names.get(name)}")
                    names[name] = path.name
            for m in re.finditer(r"^  (?:const|let) ([\w$]+ = [^;]*?, [\w$]+ = .*)$", path.read_text(encoding="utf-8"), re.M):
                for name in re.findall(r"(?:^|, )([\w$]+) =", m[1]):
                    names.setdefault(name, path.name)

    def test_modules_are_indented_and_ordered(self):
        files = sorted((WEB / "js").glob("*.js"))
        self.assertEqual(files[0].name, "00-core.js")
        self.assertEqual(files[-1].name, "99-main.js")
        for path in files:
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                self.assertTrue(not line or line.startswith("  "), f"{path.name}:{n} is outside the bundle indent")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_bundle_parses(self):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(bundle_js())
        try:
            result = subprocess.run(["node", "--check", f.name], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            Path(f.name).unlink()


if __name__ == "__main__":
    unittest.main()
