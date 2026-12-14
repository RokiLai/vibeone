import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from fastapi import HTTPException  # noqa: E402

import server  # noqa: E402
from vibeone import config  # noqa: E402
from vibeone.web_build import build_app_js_bundle_bytes, render_index_html_from_source  # noqa: E402


class FileBrowserRoutesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_list_entries_dirs_files_hidden_and_symlinks(self) -> None:
        sub = self.root / "alpha"
        sub.mkdir()
        (sub / ".git").mkdir()

        hidden_dir = self.root / ".hidden_dir"
        hidden_dir.mkdir()
        hidden_file = self.root / ".env"
        hidden_file.write_text("SECRET=1\n", encoding="utf-8")

        code_file = self.root / "main.py"
        code_file.write_text("print('ok')\n", encoding="utf-8")
        img_file = self.root / "photo.png"
        img_file.write_bytes(b"\x89PNG\r\n\x1a\n")

        link_file = self.root / "link.py"
        os.symlink(code_file, link_file)

        res = await server.list_directory_entries(path=str(self.root), show_hidden=False, _token="valid")
        self.assertEqual(res["current"], str(self.root))
        self.assertEqual(res["dir_count"], 1)
        self.assertEqual(res["file_count"], 3)

        names = [e["name"] for e in res["entries"]]
        self.assertEqual(names, ["alpha", "link.py", "main.py", "photo.png"])
        self.assertEqual(res["entries"][0]["kind"], "dir")
        self.assertTrue(res["entries"][0]["is_git"])

        by_name = {e["name"]: e for e in res["entries"]}
        self.assertTrue(by_name["link.py"]["is_symlink"])
        self.assertEqual(by_name["link.py"]["kind"], "file")
        self.assertTrue(by_name["photo.png"]["is_image"])
        self.assertEqual(by_name["main.py"]["size"], len("print('ok')\n"))
        self.assertGreater(by_name["main.py"]["mtime"], 0)

        res_hidden = await server.list_directory_entries(path=str(self.root), show_hidden=True, _token="valid")
        hidden_names = {e["name"] for e in res_hidden["entries"]}
        self.assertIn(".hidden_dir", hidden_names)
        self.assertIn(".env", hidden_names)
        self.assertEqual(res_hidden["dir_count"], 2)
        self.assertEqual(res_hidden["file_count"], 4)

    async def test_list_entries_errors(self) -> None:
        with self.assertRaises(HTTPException) as ctx_404:
            await server.list_directory_entries(path=str(self.root / "missing"), _token="valid")
        self.assertEqual(ctx_404.exception.status_code, 404)

        f = self.root / "file.txt"
        f.write_text("hi", encoding="utf-8")
        with self.assertRaises(HTTPException) as ctx_400:
            await server.list_directory_entries(path=str(f), _token="valid")
        self.assertEqual(ctx_400.exception.status_code, 400)

    async def test_list_entries_general_workdir_falls_back_to_home(self) -> None:
        orig_mgr = server.manager
        orig_home = os.environ.get("HOME")
        class _DummyMgr:
            current_workdir = config.VIBEONE_GENERAL_WORKDIR
            def get_shortcut_dirs(self):
                return []
        server.manager = _DummyMgr()
        os.environ["HOME"] = str(self.root)
        try:
            res = await server.list_directory_entries(path=None, _token="valid")
            self.assertEqual(res["current"], str(self.root))
        finally:
            server.manager = orig_mgr
            if orig_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = orig_home

    async def test_download_file_and_errors(self) -> None:
        bin_file = self.root / "报告-2026.bin"
        bin_file.write_bytes(b"\x00\x01\x02\x03hello")

        resp = await server.download_file(path=str(bin_file), workdir=str(self.root), _token="valid")
        self.assertEqual(Path(resp.path).resolve(), bin_file)
        self.assertEqual(resp.filename, "报告-2026.bin")
        self.assertEqual(resp.headers.get("cache-control"), "no-store")
        self.assertIn("attachment", resp.headers.get("content-disposition", "").lower())

        with self.assertRaises(HTTPException) as ctx_404:
            await server.download_file(path=str(self.root / "missing.bin"), workdir=str(self.root), _token="valid")
        self.assertEqual(ctx_404.exception.status_code, 404)

        with self.assertRaises(HTTPException) as ctx_dir:
            await server.download_file(path=str(self.root), workdir=str(self.root), _token="valid")
        self.assertEqual(ctx_dir.exception.status_code, 400)

    def test_frontend_templates_and_bundle_include_file_browser(self) -> None:
        html = render_index_html_from_source(config.BASE_DIR, "v1", "v1", "v1")
        self.assertIn('id="btn-files"', html)
        self.assertIn('id="file-browser-modal"', html)
        self.assertIn('id="btn-file-preview-download"', html)

        bundle_bytes, _ = build_app_js_bundle_bytes(config.BASE_DIR)
        bundle = bundle_bytes.decode("utf-8")
        self.assertIn("app-file-browser.js", bundle)
        self.assertIn("app-i18n-dict-files.js", bundle)
        self.assertIn("/api/fs/list", bundle)
        self.assertIn("/api/fs/file/download", bundle)


if __name__ == "__main__":
    unittest.main()
