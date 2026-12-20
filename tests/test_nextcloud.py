#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_nextcloud.py
-----------------------
Suite di test unitari e CLI E2E 100% isolati in directory temporanea per Nextcloud
(WebDAV + OCS Share API mockati, zero rete, zero scritture nel profilo reale utente).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import credentials_manager, nextcloud_tool  # noqa: E402
from tools.nextcloud import (  # noqa: E402
    NextcloudAuthError,
    NextcloudClient,
    NextcloudConflictError,
    NextcloudNotFoundError,
    normalize_remote_path,
)


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        *,
        content: bytes = b"",
        json_data=None,
        headers=None,
    ) -> None:
        self.status_code = status_code
        self.content = content if content else (json.dumps(json_data).encode("utf-8") if json_data is not None else b"")
        self._json_data = json_data
        self.headers = dict(headers or {})

    def json(self):
        if self._json_data is not None:
            return self._json_data
        return json.loads(self.content.decode("utf-8"))

    def iter_content(self, chunk_size: int = 65536):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i : i + chunk_size]

    def close(self) -> None:
        return None


def _multistatus_xml(entries) -> bytes:
    blocks = []
    for e in entries:
        col_tag = "<d:collection/>" if e.get("is_dir") else ""
        size_tag = "" if e.get("is_dir") else f"<d:getcontentlength>{e.get('size', 0)}</d:getcontentlength>"
        blocks.append(
            f"""
            <d:response>
              <d:href>{e['href']}</d:href>
              <d:propstat>
                <d:prop>
                  <d:displayname>{e.get('name', '')}</d:displayname>
                  {size_tag}
                  <d:getcontenttype>{e.get('ctype', '')}</d:getcontenttype>
                  <d:getlastmodified>{e.get('mtime', 'Sun, 20 Dec 2026 10:00:00 GMT')}</d:getlastmodified>
                  <d:getetag>"{e.get('etag', 'abc123')}"</d:getetag>
                  <d:resourcetype>{col_tag}</d:resourcetype>
                  <oc:fileid>{e.get('file_id', '42')}</oc:fileid>
                </d:prop>
                <d:status>HTTP/1.1 200 OK</d:status>
              </d:propstat>
            </d:response>
            """
        )
    xml = (
        '<?xml version="1.0"?>'
        '<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" xmlns:nc="http://nextcloud.org/ns">'
        + "".join(blocks)
        + "</d:multistatus>"
    )
    return xml.encode("utf-8")


class _FakeSession:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.auth = None
        self.verify = True
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self._handler(method, url, **kwargs)


class TestNextcloudClient(unittest.TestCase):
    def test_normalize_remote_path_and_traversal(self) -> None:
        self.assertEqual(normalize_remote_path("/"), "/")
        self.assertEqual(normalize_remote_path(r"\Documenti\\Fatture\2026/"), "/Documenti/Fatture/2026")
        self.assertEqual(normalize_remote_path("Preventivi/a.pdf", base_path="/BackOffice"), "/BackOffice/Preventivi/a.pdf")
        self.assertEqual(normalize_remote_path("/BackOffice/Preventivi/a.pdf", base_path="/BackOffice"), "/BackOffice/Preventivi/a.pdf")
        with self.assertRaises(ValueError):
            normalize_remote_path("/Documenti/../segreti.txt")

    def test_list_dir_and_stat_sorting(self) -> None:
        def handler(method, url, **kwargs):
            if method == "PROPFIND" and kwargs["headers"]["Depth"] == "1":
                return _FakeResponse(
                    207,
                    content=_multistatus_xml(
                        [
                            {"href": "/remote.php/dav/files/mario/Documenti/", "name": "Documenti", "is_dir": True},
                            {"href": "/remote.php/dav/files/mario/Documenti/zeta.pdf", "name": "zeta.pdf", "is_dir": False, "size": 1200},
                            {"href": "/remote.php/dav/files/mario/Documenti/Alfa%202026/", "name": "Alfa 2026", "is_dir": True},
                            {"href": "/remote.php/dav/files/mario/Documenti/appunti.docx", "name": "appunti.docx", "is_dir": False, "size": 512},
                        ]
                    ),
                )
            if method == "PROPFIND" and kwargs["headers"]["Depth"] == "0":
                return _FakeResponse(
                    207,
                    content=_multistatus_xml(
                        [{"href": "/remote.php/dav/files/mario/Documenti/appunti.docx", "name": "appunti.docx", "is_dir": False, "size": 512}]
                    ),
                )
            return _FakeResponse(404)

        client = NextcloudClient("https://cloud.test", "mario", "app-pass", session=_FakeSession(handler))
        items = client.list_dir("/Documenti")
        self.assertEqual([i["name"] for i in items], ["Alfa 2026", "appunti.docx", "zeta.pdf"])
        self.assertTrue(items[0]["is_dir"])
        self.assertEqual(items[0]["path"], "/Documenti/Alfa 2026")

        st = client.stat("/Documenti/appunti.docx")
        self.assertEqual(st["size"], 512)
        self.assertFalse(st["is_dir"])

    def test_search_report_and_fallback_405(self) -> None:
        # 1) REPORT supportato
        def handler_ok(method, url, **kwargs):
            self.assertEqual(method, "REPORT")
            return _FakeResponse(
                207,
                content=_multistatus_xml(
                    [{"href": "/remote.php/dav/files/mario/Documenti/Fattura_01.pdf", "name": "Fattura_01.pdf", "is_dir": False, "size": 999}]
                ),
            )

        client_ok = NextcloudClient("https://cloud.test", "mario", "app-pass", session=_FakeSession(handler_ok))
        res_ok = client_ok.search("Fattura")
        self.assertEqual(len(res_ok), 1)
        self.assertEqual(res_ok[0]["name"], "Fattura_01.pdf")

        # 2) REPORT 405 -> fallback PROPFIND ricorsivo
        def handler_405(method, url, **kwargs):
            if method == "REPORT":
                return _FakeResponse(405)
            if url.endswith("/files/mario/"):
                return _FakeResponse(
                    207,
                    content=_multistatus_xml(
                        [
                            {"href": "/remote.php/dav/files/mario/", "name": "mario", "is_dir": True},
                            {"href": "/remote.php/dav/files/mario/Archivio/", "name": "Archivio", "is_dir": True},
                        ]
                    ),
                )
            if url.rstrip("/").endswith("/files/mario/Archivio"):
                return _FakeResponse(
                    207,
                    content=_multistatus_xml(
                        [
                            {"href": "/remote.php/dav/files/mario/Archivio/", "name": "Archivio", "is_dir": True},
                            {"href": "/remote.php/dav/files/mario/Archivio/fattura_rossi.pdf", "name": "fattura_rossi.pdf", "is_dir": False, "size": 300},
                        ]
                    ),
                )
            return _FakeResponse(404)

        client_fb = NextcloudClient("https://cloud.test", "mario", "app-pass", session=_FakeSession(handler_405))
        res_fb = client_fb.search("fattura")
        self.assertEqual([r["path"] for r in res_fb], ["/Archivio/fattura_rossi.pdf"])

    def test_download_upload_mkdir_move_copy_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            local_src = tmp_path / "src.txt"
            local_src.write_bytes(b"hello nextcloud")
            local_dst = tmp_path / "out" / "downloaded.txt"

            existing = {"/docs/exists.txt"}

            def handler(method, url, **kwargs):
                if method == "GET":
                    return _FakeResponse(200, content=b"remote payload")
                if method == "PROPFIND":
                    if url.endswith("/docs/exists.txt"):
                        return _FakeResponse(
                            207,
                            content=_multistatus_xml(
                                [{"href": "/remote.php/dav/files/mario/docs/exists.txt", "name": "exists.txt", "is_dir": False, "size": 10}]
                            ),
                        )
                    return _FakeResponse(404)
                if method == "PUT":
                    return _FakeResponse(201, headers={"ETag": '"etag-new"'})
                if method == "MKCOL":
                    return _FakeResponse(405 if url.endswith("/a") else 201)
                if method in ("MOVE", "COPY"):
                    return _FakeResponse(201)
                if method == "DELETE":
                    return _FakeResponse(204)
                return _FakeResponse(500)

            sess = _FakeSession(handler)
            client = NextcloudClient("https://cloud.test", "mario", "app-pass", session=sess)

            saved = client.download("/docs/file.txt", local_dst)
            self.assertEqual(saved.read_bytes(), b"remote payload")

            with self.assertRaises(NextcloudConflictError):
                client.upload(local_src, "/docs/exists.txt", overwrite=False)

            up = client.upload(local_src, "/docs/exists.txt", overwrite=True)
            self.assertTrue(up["ok"])
            self.assertEqual(up["etag"], "etag-new")

            mk = client.mkdir("/a/b/c", parents=True)
            self.assertTrue(mk["created"])
            self.assertTrue(client.move("/docs/a.txt", "/docs/b.txt")["ok"])
            self.assertTrue(client.copy("/docs/b.txt", "/docs/c.txt", overwrite=True)["ok"])
            self.assertTrue(client.delete("/docs/c.txt")["ok"])
            self.assertIn("/docs/exists.txt", existing)

    def test_ocs_connection_and_shares(self) -> None:
        def handler(method, url, **kwargs):
            if "cloud/user" in url:
                return _FakeResponse(
                    200,
                    json_data={
                        "ocs": {
                            "meta": {"status": "ok", "statuscode": 200},
                            "data": {
                                "id": "mario",
                                "display-name": "Mario Rossi",
                                "email": "mario@example.it",
                                "quota": {"used": 1000, "free": 9000, "total": 10000, "relative": 10},
                            },
                        }
                    },
                )
            if "cloud/capabilities" in url:
                return _FakeResponse(
                    200,
                    json_data={"ocs": {"meta": {"status": "ok", "statuscode": 200}, "data": {"version": {"string": "30.0.1"}}}},
                )
            if method == "PROPFIND":
                return _FakeResponse(
                    207,
                    content=_multistatus_xml([{"href": "/remote.php/dav/files/mario/", "name": "mario", "is_dir": True}]),
                )
            if "apps/files_sharing/api/v1/shares" in url:
                if method == "GET":
                    return _FakeResponse(
                        200,
                        json_data={"ocs": {"meta": {"status": "ok", "statuscode": 200}, "data": [{"id": "7", "path": "/a.pdf", "url": "https://cloud.test/s/xyz"}]}},
                    )
                if method == "POST":
                    return _FakeResponse(
                        200,
                        json_data={
                            "ocs": {
                                "meta": {"status": "ok", "statuscode": 200},
                                "data": {"id": "8", "path": "/a.pdf", "url": "https://cloud.test/s/new", "token": "new", "permissions": 1},
                            }
                        },
                    )
                if method == "DELETE":
                    return _FakeResponse(200, json_data={"ocs": {"meta": {"status": "ok", "statuscode": 200}, "data": []}})
            return _FakeResponse(404)

        client = NextcloudClient("https://cloud.test", "mario", "app-pass", session=_FakeSession(handler))
        info = client.test_connection()
        self.assertTrue(info["ok"])
        self.assertEqual(info["user_id"], "mario")
        self.assertEqual(info["version"], "30.0.1")

        shares = client.list_shares("/a.pdf")
        self.assertEqual(shares[0]["id"], "7")
        created = client.create_public_link("/a.pdf", permissions=1, expire_date="2026-12-31")
        self.assertEqual(created["url"], "https://cloud.test/s/new")
        self.assertTrue(client.delete_share("8")["ok"])

    def test_auth_and_not_found_errors(self) -> None:
        client_401 = NextcloudClient("https://cloud.test", "mario", "bad-secret", session=_FakeSession(lambda m, u, **k: _FakeResponse(401)))
        with self.assertRaises(NextcloudAuthError) as ctx:
            client_401.list_dir("/")
        self.assertNotIn("bad-secret", str(ctx.exception))

        client_404 = NextcloudClient("https://cloud.test", "mario", "ok", session=_FakeSession(lambda m, u, **k: _FakeResponse(404)))
        with self.assertRaises(NextcloudNotFoundError):
            client_404.stat("/inesistente.pdf")


class TestNextcloudCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name) / "user_repo"
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "runtime").mkdir(parents=True, exist_ok=True)
        self.secrets_cache = Path(self._tmp.name) / "secrets_cache.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["BACKOFFICE_SECRETS_CACHE"] = str(self.secrets_cache)
        return subprocess.run(
            [sys.executable, str(ENGINE_ROOT / "tools" / "nextcloud_tool.py"), *args, "--user-root", str(self.user_root)],
            cwd=str(ENGINE_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_setup_status_and_confirm_guardrails(self) -> None:
        # setup salva config pulita e segreto nella cache isolata
        fake_cache = {"env": {}}

        def fake_load_cache():
            return dict(fake_cache)

        def fake_save_cache(payload):
            fake_cache.clear()
            fake_cache.update(payload)
            self.secrets_cache.write_text(json.dumps(payload), encoding="utf-8")
            return [self.secrets_cache]

        with (
            mock.patch.object(credentials_manager, "resolve_passphrase", return_value=None),
            mock.patch.object(credentials_manager, "load_secrets_cache", side_effect=fake_load_cache),
            mock.patch.object(credentials_manager, "save_secrets_cache", side_effect=fake_save_cache),
        ):
            res = nextcloud_tool._save_nextcloud_secrets({"NEXTCLOUD_APP_PASSWORD": "super-secret-value"}, self.user_root)
            self.assertTrue(res["saved"])
            self.assertEqual(res["storage"], "cache_only")
            self.assertEqual(json.loads(self.secrets_cache.read_text(encoding="utf-8"))["env"]["NEXTCLOUD_APP_PASSWORD"], "super-secret-value")

        proc_setup = self._run_cli(
            "setup",
            "--url",
            "https://cloud.esempio.it/",
            "--username",
            "anna",
            "--base-path",
            "/Studio",
            "--enable",
            "--json",
        )
        self.assertEqual(proc_setup.returncode, 0, proc_setup.stderr)
        cfg_file = self.user_root / "config" / "nextcloud.json"
        cfg_data = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(cfg_data["base_url"], "https://cloud.esempio.it")
        self.assertEqual(cfg_data["username"], "anna")
        self.assertEqual(cfg_data["base_path"], "/Studio")
        self.assertNotIn("app_password", json.dumps(cfg_data).lower())

        proc_st = self._run_cli("status", "--json")
        self.assertEqual(proc_st.returncode, 0, proc_st.stderr)
        st_data = json.loads(proc_st.stdout)
        self.assertTrue(st_data["enabled"])
        self.assertEqual(st_data["base_url"], "https://cloud.esempio.it")

        # Guardrail senza --confirm -> exit 2
        proc_del = self._run_cli("delete", "/Studio/vecchio.pdf", "--json")
        self.assertEqual(proc_del.returncode, 2)
        proc_sdel = self._run_cli("share-delete", "123", "--json")
        self.assertEqual(proc_sdel.returncode, 2)

    def test_sidecar_link_helper(self) -> None:
        pdf = self.user_root / "contratto test.pdf"
        pdf.write_bytes(b"%PDF")
        link = nextcloud_tool._sidecar_link(pdf)
        self.assertIsNotNone(link)
        self.assertIn("sidecar://backoffice-suite/docx_preview/?file=", link)
        self.assertIn("contratto%20test.pdf", link)
        self.assertIsNone(nextcloud_tool._sidecar_link(self.user_root / "binario.bin"))


if __name__ == "__main__":
    unittest.main()
