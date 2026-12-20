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
import ssl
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
    discover_desktop_clients,
    login_flow_poll,
    login_flow_start,
    map_local_to_remote,
    map_remote_to_local,
    normalize_remote_path,
    probe_server_status,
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

        docx = self.user_root / "lettera.docx"
        docx.write_bytes(b"PK")
        docx_link = nextcloud_tool._sidecar_link(docx)
        self.assertIn("Visualizza ed Edita lettera.docx in Word A4", docx_link)

        xlsx = self.user_root / "budget.xlsx"
        xlsx.write_bytes(b"PK")
        xlsx_link = nextcloud_tool._sidecar_link(xlsx)
        self.assertIn("Visualizza ed Edita budget.xlsx in Excel Grid", xlsx_link)

    def test_list_dir_sort_mtime_before_limit_and_filter(self) -> None:
        def handler(method, url, **kwargs):
            return _FakeResponse(
                207,
                content=_multistatus_xml(
                    [
                        {"href": "/remote.php/dav/files/mario/Download/", "name": "Download", "is_dir": True, "mtime": "Sun, 20 Dec 2026 10:00:00 GMT"},
                        {"href": "/remote.php/dav/files/mario/Download/alpha_old.pdf", "name": "alpha_old.pdf", "is_dir": False, "size": 100, "mtime": "Mon, 01 Jan 2024 10:00:00 GMT"},
                        {"href": "/remote.php/dav/files/mario/Download/sub_dir/", "name": "sub_dir", "is_dir": True, "mtime": "Sun, 20 Dec 2026 12:00:00 GMT"},
                        {"href": "/remote.php/dav/files/mario/Download/zeta_newest.pdf", "name": "zeta_newest.pdf", "is_dir": False, "size": 200, "mtime": "Wed, 15 Jan 2025 10:00:00 GMT"},
                        {"href": "/remote.php/dav/files/mario/Download/beta_mid.pdf", "name": "beta_mid.pdf", "is_dir": False, "size": 300, "mtime": "Fri, 01 Nov 2024 10:00:00 GMT"},
                    ]
                ),
            )

        client = NextcloudClient("https://cloud.test", "mario", "app-pass", session=_FakeSession(handler))
        files_recent = client.list_dir("/Download", limit=2, sort_by="mtime", desc=True, only="files")
        self.assertEqual([f["name"] for f in files_recent], ["zeta_newest.pdf", "beta_mid.pdf"])

        files_big = client.list_dir("/Download", limit=2, sort_by="size", desc=True, only="files")
        self.assertEqual([f["name"] for f in files_big], ["beta_mid.pdf", "zeta_newest.pdf"])

    def test_ls_cli_sort_compact_and_overview(self) -> None:
        sync_dir = self.user_root / "NextcloudSync"
        (sync_dir / "Download").mkdir(parents=True, exist_ok=True)
        (sync_dir / "Documents").mkdir(parents=True, exist_ok=True)
        newest_pdf = sync_dir / "Download" / "zeta_recent.pdf"
        newest_pdf.write_bytes(b"%PDF")

        cfg_data = dict(nextcloud_tool.DEFAULT_CONFIG)
        cfg_data.update(
            {
                "enabled": True,
                "base_url": "https://cloud.test",
                "username": "mario",
                "local_sync_dir": str(sync_dir),
                "local_target_path": "/",
            }
        )
        nextcloud_tool.save_nextcloud_config(cfg_data, self.user_root)

        def handler(method, url, **kwargs):
            if "cloud/user" in url:
                return _FakeResponse(
                    200,
                    json_data={
                        "ocs": {
                            "meta": {"status": "ok", "statuscode": 200},
                            "data": {
                                "id": "mario",
                                "display-name": "Mario Test",
                                "email": "mario@test.it",
                                "quota": {"used": 1024 * 1024, "free": 10 * 1024 * 1024, "total": 11 * 1024 * 1024, "relative": 9.1},
                            },
                        }
                    },
                )
            if "apps/files_sharing/api/v1/shares" in url:
                return _FakeResponse(
                    200,
                    json_data={"ocs": {"meta": {"status": "ok", "statuscode": 200}, "data": [{"id": "1", "path": "/a.pdf", "share_type": 3, "permissions": 1, "url": "https://cloud.test/s/1"}]}},
                )
            if method == "PROPFIND" and url.rstrip("/").endswith("/files/mario"):
                return _FakeResponse(
                    207,
                    content=_multistatus_xml(
                        [
                            {"href": "/remote.php/dav/files/mario/", "name": "mario", "is_dir": True},
                            {"href": "/remote.php/dav/files/mario/Documents/", "name": "Documents", "is_dir": True},
                            {"href": "/remote.php/dav/files/mario/Download/", "name": "Download", "is_dir": True},
                            {"href": "/remote.php/dav/files/mario/Readme.md", "name": "Readme.md", "is_dir": False, "size": 10},
                        ]
                    ),
                )
            if method == "PROPFIND" and url.rstrip("/").endswith("/files/mario/Documents"):
                return _FakeResponse(
                    207,
                    content=_multistatus_xml(
                        [
                            {"href": "/remote.php/dav/files/mario/Documents/", "name": "Documents", "is_dir": True},
                            {"href": "/remote.php/dav/files/mario/Documents/vecchio.docx", "name": "vecchio.docx", "is_dir": False, "size": 500, "mtime": "Mon, 01 Jan 2024 10:00:00 GMT"},
                        ]
                    ),
                )
            if method == "PROPFIND" and url.rstrip("/").endswith("/files/mario/Download"):
                return _FakeResponse(
                    207,
                    content=_multistatus_xml(
                        [
                            {"href": "/remote.php/dav/files/mario/Download/", "name": "Download", "is_dir": True},
                            {"href": "/remote.php/dav/files/mario/Download/alpha.pdf", "name": "alpha.pdf", "is_dir": False, "size": 100, "mtime": "Mon, 01 Jan 2023 10:00:00 GMT"},
                            {"href": "/remote.php/dav/files/mario/Download/beta.pdf", "name": "beta.pdf", "is_dir": False, "size": 200, "mtime": "Fri, 01 Nov 2024 10:00:00 GMT"},
                            {"href": "/remote.php/dav/files/mario/Download/zeta_recent.pdf", "name": "zeta_recent.pdf", "is_dir": False, "size": 300, "mtime": "Wed, 15 Jan 2025 10:00:00 GMT"},
                        ]
                    ),
                )
            return _FakeResponse(404)

        fake_client = NextcloudClient("https://cloud.test", "mario", "app-pass", session=_FakeSession(handler))

        import io
        from contextlib import redirect_stdout

        with mock.patch.object(nextcloud_tool, "_build_client", return_value=fake_client):
            buf_ls = io.StringIO()
            args_ls = nextcloud_tool.build_parser().parse_args(
                ["ls", "/Download", "--sort", "mtime", "--only", "files", "--limit", "2", "--compact", "--with-local", "--json", "--user-root", str(self.user_root)]
            )
            with redirect_stdout(buf_ls):
                rc_ls = nextcloud_tool.cmd_ls(args_ls)
            self.assertEqual(rc_ls, 0)
            ls_out = json.loads(buf_ls.getvalue())
            self.assertEqual(ls_out["total_count"], 3)
            self.assertTrue(ls_out["truncated"])
            self.assertEqual([i["name"] for i in ls_out["items"]], ["zeta_recent.pdf", "beta.pdf"])
            self.assertTrue(ls_out["items"][0]["local_exists"])
            self.assertIn("sidecar://backoffice-suite/docx_preview/?file=", ls_out["items"][0]["preview_link"])
            self.assertNotIn("etag", ls_out["items"][0])

            buf_ov = io.StringIO()
            args_ov = nextcloud_tool.build_parser().parse_args(
                ["overview", "--folders", "/Documents,/Download", "--recent", "5", "--json", "--user-root", str(self.user_root)]
            )
            with redirect_stdout(buf_ov):
                rc_ov = nextcloud_tool.cmd_overview(args_ov)
            self.assertEqual(rc_ov, 0)
            ov_out = json.loads(buf_ov.getvalue())
            self.assertTrue(ov_out["ok"])
            self.assertEqual(ov_out["quota_human"]["used"], "1.0 MB")
            self.assertEqual(ov_out["root_dirs"], ["Documents", "Download"])
            self.assertEqual(ov_out["shares_count"], 1)
            self.assertEqual(ov_out["suggested_preview"]["remote_path"], "/Download/zeta_recent.pdf")
            self.assertTrue(ov_out["suggested_preview"]["local_exists"])
            self.assertIn("sidecar://", ov_out["suggested_preview"]["preview_link"])

    def test_discover_desktop_clients_redacts_secrets(self) -> None:
        sync_dir = self.user_root / "NextcloudSync"
        sync_dir.mkdir(parents=True, exist_ok=True)
        cfg_file = self.user_root / "nextcloud.cfg"
        cfg_file.write_text(
            "\n".join(
                [
                    "[General]",
                    "isVfsEnabled=false",
                    "[Accounts]",
                    f"0\\Folders\\1\\localPath={sync_dir.as_posix()}/",
                    "0\\Folders\\1\\targetPath=/",
                    "0\\Folders\\1\\paused=false",
                    "0\\Folders\\1\\virtualFilesMode=off",
                    "0\\url=https://cloud.example.it/nextcloud/",
                    "0\\dav_user=MIchele",
                    "0\\webflow_user=michele",
                    "0\\displayName=Michele Test",
                    "0\\serverVersion=25.0.4.1",
                    "0\\authType=webflow2",
                    "0\\General\\CaCertificates=@ByteArray(-----BEGIN CERTIFICATE-----)",
                    "0\\networkProxyNeedsAuth=true",
                ]
            ),
            encoding="utf-8",
        )
        res = discover_desktop_clients(cfg_file)
        self.assertTrue(res["ok"])
        self.assertTrue(res["found"])
        self.assertEqual(len(res["accounts"]), 1)
        acc = res["accounts"][0]
        self.assertEqual(acc["url"], "https://cloud.example.it/nextcloud")
        self.assertEqual(acc["dav_user"], "MIchele")
        self.assertEqual(acc["webflow_user"], "michele")
        self.assertEqual(acc["username"], "MIchele")
        self.assertEqual(acc["display_name"], "Michele Test")
        self.assertEqual(acc["server_version"], "25.0.4.1")
        self.assertEqual(len(acc["folders"]), 1)
        self.assertTrue(acc["folders"][0]["exists"])
        self.assertFalse(acc["folders"][0]["paused"])
        self.assertNotIn("webflow2", json.dumps(res))
        self.assertNotIn("BEGIN CERTIFICATE", json.dumps(res))

        proc = self._run_cli("discover", "--cfg-path", str(cfg_file), "--apply", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["applied"])
        saved_cfg = json.loads((self.user_root / "config" / "nextcloud.json").read_text(encoding="utf-8"))
        self.assertEqual(saved_cfg["base_url"], "https://cloud.example.it/nextcloud")
        self.assertEqual(saved_cfg["username"], "MIchele")
        self.assertEqual(Path(saved_cfg["local_sync_dir"]).resolve(), sync_dir.resolve())

    def test_probe_and_login_flow_v2_no_secret_leak(self) -> None:
        def handler_probe(method, url, **kwargs):
            self.assertEqual(method, "GET")
            self.assertEqual(url, "https://cloud.example.it/nextcloud/status.php")
            return _FakeResponse(
                200,
                json_data={"installed": True, "maintenance": False, "version": "25.0.4.1", "versionstring": "25.0.4", "productname": "Nextcloud"},
            )

        st = probe_server_status("https://cloud.example.it/nextcloud/", session=_FakeSession(handler_probe))
        self.assertTrue(st["installed"])
        self.assertEqual(st["version"], "25.0.4.1")

        def handler_start(method, url, **kwargs):
            self.assertEqual(method, "POST")
            self.assertEqual(url, "https://cloud.example.it/nextcloud/index.php/login/v2")
            return _FakeResponse(
                200,
                json_data={
                    "login": "https://cloud.example.it/nextcloud/index.php/login/v2/flow/abc",
                    "poll": {"endpoint": "https://cloud.example.it/nextcloud/index.php/login/v2/poll", "token": "tok-1"},
                },
            )

        started = login_flow_start("https://cloud.example.it/nextcloud", session=_FakeSession(handler_start))
        self.assertTrue(started["ok"])
        self.assertEqual(started["poll_token"], "tok-1")

        # Pending (404)
        pending = login_flow_poll(started["poll_endpoint"], "tok-1", session=_FakeSession(lambda m, u, **k: _FakeResponse(404)))
        self.assertFalse(pending["ok"])
        self.assertEqual(pending["status"], "pending")

        # Granted (200)
        granted = login_flow_poll(
            started["poll_endpoint"],
            "tok-1",
            session=_FakeSession(
                lambda m, u, **k: _FakeResponse(
                    200,
                    json_data={"server": "https://cloud.example.it/nextcloud", "loginName": "MIchele", "appPassword": "super-app-password-999"},
                )
            ),
        )
        self.assertTrue(granted["ok"])
        self.assertEqual(granted["status"], "granted")

        # Verifica che _save_login_flow_result non esponga app_password
        fake_cache = {"env": {}}
        with (
            mock.patch.object(credentials_manager, "resolve_passphrase", return_value=None),
            mock.patch.object(credentials_manager, "load_secrets_cache", side_effect=lambda: dict(fake_cache)),
            mock.patch.object(credentials_manager, "save_secrets_cache", side_effect=lambda p: (fake_cache.update(p), [self.secrets_cache])[1]),
        ):
            out = nextcloud_tool._save_login_flow_result(self.user_root, dict(nextcloud_tool.DEFAULT_CONFIG), granted, False)
        self.assertTrue(out["ok"])
        self.assertNotIn("super-app-password-999", json.dumps(out))
        self.assertEqual(fake_cache["env"]["NEXTCLOUD_APP_PASSWORD"], "super-app-password-999")

    def test_map_local_and_remote_paths_and_subpath_url(self) -> None:
        sync_dir = self.user_root / "SyncRoot"
        readme = sync_dir / "Readme.md"
        sync_dir.mkdir(parents=True, exist_ok=True)
        readme.write_text("ok", encoding="utf-8")

        self.assertEqual(map_local_to_remote(readme, sync_dir), "/Readme.md")
        self.assertEqual(map_remote_to_local("/Readme.md", sync_dir), readme.resolve())
        self.assertIsNone(map_local_to_remote(self.user_root / "outside.txt", sync_dir))
        with self.assertRaises(ValueError):
            map_remote_to_local("/../outside.txt", sync_dir)

        # Subpath URL preservation in WebDAV
        sess = _FakeSession(
            lambda m, u, **k: _FakeResponse(
                207,
                content=_multistatus_xml([{"href": "/nextcloud/remote.php/dav/files/MIchele/Readme.md", "name": "Readme.md", "is_dir": False, "size": 2}]),
            )
        )
        client = NextcloudClient("https://cloud.example.it/nextcloud", "MIchele", "pw", session=sess)
        st = client.stat("/Readme.md")
        self.assertEqual(st["path"], "/Readme.md")
        self.assertEqual(sess.calls[0][1], "https://cloud.example.it/nextcloud/remote.php/dav/files/MIchele/Readme.md")

    def test_nextcloud_recipe_size_and_header(self) -> None:
        recipe = ENGINE_ROOT / ".agents" / "plugins" / "computer-use" / "recipes" / "nextcloud.md"
        self.assertTrue(recipe.is_file())
        raw = recipe.read_bytes()
        self.assertLessEqual(len(raw), 3500, f"Ricetta troppo grande: {len(raw)} B")
        txt = raw.decode("utf-8")
        self.assertIn("RECIPE_META", txt)
        self.assertIn("STATO: BOZZA", txt)
        self.assertIn("PROCESSI: nextcloud", txt)

    def test_system_trust_adapter_session(self) -> None:
        from tools.nextcloud.client import _SystemTrustHTTPAdapter, _create_default_session

        sess_verified = _create_default_session(verify_ssl=True)
        self.assertTrue(sess_verified.verify)
        adapter = sess_verified.get_adapter("https://cloud.example.it")
        self.assertIsInstance(adapter, _SystemTrustHTTPAdapter)
        self.assertEqual(adapter._ssl_context.verify_mode, ssl.CERT_REQUIRED)

        sess_unverified = _create_default_session(verify_ssl=False)
        self.assertFalse(sess_unverified.verify)
        self.assertNotIsInstance(sess_unverified.get_adapter("https://cloud.example.it"), _SystemTrustHTTPAdapter)


if __name__ == "__main__":
    unittest.main()
