"""The committed frontend stays self-contained and interactive."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestFrontend(unittest.TestCase):
    def test_no_external_assets_or_scripts(self):
        html = (ROOT / "web/index.html").read_text()
        self.assertNotIn("<script src=", html)
        self.assertNotIn("<link href=", html)
        self.assertNotIn("fonts.googleapis", html)
        self.assertNotIn("unpkg.com", html)

    def test_interactive_and_motion_hooks(self):
        html = (ROOT / "web/index.html").read_text()
        for marker in ("requestAnimationFrame", "onmousemove", "@keyframes pl",
                       "prefers-reduced-motion", "/api/live", "<canvas"):
            self.assertIn(marker, html)
        self.assertIn("transition:width .7s", html)


if __name__ == "__main__":
    unittest.main()
