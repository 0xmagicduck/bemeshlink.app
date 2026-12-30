"""The guides hold together: no dead link or anchor, every guide in the index, and the ones Merle searches are in the image."""
import re
import subprocess
import unittest
from pathlib import Path
from urllib.parse import unquote

from meshinsight.assistant import docs

ROOT = Path(__file__).resolve().parent.parent
LINK = re.compile(r"\]\(([^)\s]+)\)|(?:src|srcset|href)=\"([^\"]+)\"")
OUT = ("docs/superpowers/", "meshinsight/")      # dated plans, and copies of MeshCore's documents


def guides():
    if not (ROOT / ".git").exists():
        raise unittest.SkipTest("not a checkout")
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
    return [ROOT / name for name in names if name and not name.startswith(OUT) and (ROOT / name).exists()]


def anchors(path):
    found, out = {}, set()
    for head, _ in docs._sections(path.read_text(encoding="utf-8")):
        slug = docs._anchor(head)[1:]
        out.add(f"{slug}-{found[slug]}" if slug in found else slug)
        found[slug] = found.get(slug, 0) + 1
    return out


class TestDocs(unittest.TestCase):
    def test_every_link_and_anchor_leads_somewhere(self):
        dead = []
        for path in guides():
            for match in LINK.finditer(docs.CODE.sub("", path.read_text(encoding="utf-8"))):
                target, _, anchor = unquote(match[1] or match[2]).partition("#")
                if re.match(r"[a-z][a-z0-9+.-]*:", target):
                    continue
                to = (path.parent / target).resolve() if target else path
                if not to.exists() or anchor and to.suffix == ".md" and anchor not in anchors(to):
                    dead.append(f"{path.relative_to(ROOT)}: {match[1] or match[2]}")
        self.assertEqual(dead, [])

    def test_the_index_names_every_guide(self):
        index = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
        self.assertEqual([p.name for p in sorted((ROOT / "docs").glob("*.md")) if p.name != "README.md" and f"]({p.name})" not in index], [])

    def test_merle_searches_every_guide_and_the_image_has_them(self):
        found = {chunk["href"].partition("#")[0] for chunk in docs.corpus()}
        self.assertEqual([name for name in docs.GUIDES if f"{docs.REPOSITORY}docs/{name}.md" not in found], [])
        self.assertIn("COPY docs/*.md ./docs/", (ROOT / "deploy/doks/Dockerfile").read_text(encoding="utf-8"))
        self.assertIn("!docs/*.md", (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines())


if __name__ == "__main__":
    unittest.main()
