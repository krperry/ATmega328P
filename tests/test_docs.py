"""The tutorial pages: links resolve, and the reference page is current."""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


class Docs(unittest.TestCase):
    def test_links_resolve(self):
        for page in DOCS.glob("*.html"):
            text = page.read_text(encoding="utf-8")
            ids = re.findall(r'id="([^"]+)"', text)
            self.assertEqual(len(ids), len(set(ids)), f"duplicate id in {page.name}")
            for href in re.findall(r'href="([^"]+)"', text):
                name, _, frag = href.partition("#")
                target = DOCS / name if name else page
                with self.subTest(page=page.name, href=href):
                    self.assertTrue(target.exists())
                    if frag:
                        self.assertIn(f'id="{frag}"', target.read_text(encoding="utf-8"))

    def test_opcodes_page_is_current(self):
        sys.path.insert(0, str(ROOT / "tools"))
        try:
            import make_opcodes_doc
        finally:
            sys.path.pop(0)
        current = (DOCS / "opcodes.html").read_text(encoding="utf-8")
        self.assertEqual(current, make_opcodes_doc.render(),
                         "run python tools/make_opcodes_doc.py")


if __name__ == "__main__":
    unittest.main()
