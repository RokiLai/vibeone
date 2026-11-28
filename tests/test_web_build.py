"""Tests for standalone static PWA builder and VIBEONE_WEB_DIST_DIR serving."""

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

import server
from vibeone.routes.static_assets import get_app_js_bundle, render_index_html
from vibeone.web_build import build_web_dist, load_app_script_files


class WebBuildTest(unittest.IsolatedAsyncioTestCase):
    def test_build_web_dist_outputs_self_contained_static_bundle(self):
        base_dir = server.config.BASE_DIR
        scripts = load_app_script_files(base_dir)
        self.assertGreater(len(scripts), 0)

        with tempfile.TemporaryDirectory(prefix="vibeone-web-dist-") as tmp:
            out_dir = Path(tmp) / "web_dist"
            meta = build_web_dist(base_dir, out_dir)

            for rel in (
                "index.html",
                "sw.js",
                "manifest.json",
                "apple-touch-icon.png",
                "icon-192.png",
                "icon-512.png",
                "favicon.png",
                "favicon.ico",
                "build-meta.json",
                "static/app.css",
                "static/app.bundle.js",
                "vendor/tailwind.min.css",
                "vendor/marked.min.js",
            ):
                self.assertTrue((out_dir / rel).is_file(), f"Missing built file: {rel}")

            html = (out_dir / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("<!-- INCLUDE:", html)
            self.assertNotIn("__APP_BUNDLE_V__", html)
            self.assertNotIn("__APP_CSS_V__", html)
            self.assertNotIn("__TAILWIND_CSS_V__", html)
            self.assertIn(f'/static/app.bundle.js?v={meta["bundle_v"]}', html)
            self.assertIn(f'/static/app.css?v={meta["app_css_v"]}', html)
            self.assertIn(f'/vendor/tailwind.min.css?v={meta["tailwind_css_v"]}', html)

            saved_meta = json.loads((out_dir / "build-meta.json").read_text(encoding="utf-8"))
            self.assertEqual(saved_meta["bundle_v"], meta["bundle_v"])
            self.assertEqual(saved_meta["app_scripts"], list(scripts))

    async def test_static_routes_serve_from_web_dist_dir_when_configured(self):
        base_dir = server.config.BASE_DIR
        with tempfile.TemporaryDirectory(prefix="vibeone-web-dist-") as tmp:
            out_dir = Path(tmp) / "web_dist"
            meta = build_web_dist(base_dir, out_dir)

            prev = os.environ.get("VIBEONE_WEB_DIST_DIR")
            os.environ["VIBEONE_WEB_DIST_DIR"] = str(out_dir)
            try:
                html = render_index_html()
                self.assertIn(f'/static/app.bundle.js?v={meta["bundle_v"]}', html)

                raw, digest = get_app_js_bundle()
                self.assertEqual(digest, meta["bundle_v"])
                self.assertGreater(len(raw), 1000)

                resp = await server.serve_static_asset("app.js")
                self.assertEqual(Path(resp.path).resolve(), (out_dir / "static" / "app.js").resolve())

                sw_resp = await server.serve_service_worker()
                self.assertEqual(Path(sw_resp.path).resolve(), (out_dir / "sw.js").resolve())
            finally:
                if prev is None:
                    os.environ.pop("VIBEONE_WEB_DIST_DIR", None)
                else:
                    os.environ["VIBEONE_WEB_DIST_DIR"] = prev


if __name__ == "__main__":
    unittest.main()
