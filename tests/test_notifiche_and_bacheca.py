#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit & integration tests for:
- tools/bacheca_manager.py (notifiche/* + --git-commit on bare repo, backend local, backend gdrive with HTTP mock)
- SYS-000 quickboot_manager.py (check-domain bacheca, set storage_e_percorsi.bacheca_agenti.*, status)
- SYS-002 sincronizza_regole.py (notifiche injection in AGENTS_REMOTE_PROJECT.md and project-agent-rules/SKILL.md,
  both Dual-Repo and ./utente/ fallback, non-empty vs all-empty)

100% isolated (temp dirs, local bare git repos, mocked urllib HTTP for Google Drive). Zero network calls.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
SYS000_DIR = REPO_ROOT / "Procedure" / "_sistema" / "SYS-000-quickboot-azienda"
SYS002_DIR = REPO_ROOT / "Procedure" / "_sistema" / "SYS-002-sincronizzazione-regole-globali"

for p in (REPO_ROOT, TOOLS_DIR, SYS000_DIR, SYS002_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import bacheca_manager as bm  # noqa: E402
import credentials_manager as cm  # noqa: E402
import quickboot_manager as qm  # noqa: E402
import sincronizza_regole as sr  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr or proc.stdout}"
        )
    return proc


def _init_bare_user_repo(base_dir: Path) -> tuple[Path, Path, Path]:
    bare = base_dir / "remote.git"
    bare.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "--bare", str(bare)], capture_output=True, check=True)

    local_repo = base_dir / "user_local"
    subprocess.run(["git", "clone", str(bare), str(local_repo)], capture_output=True, check=True)
    _git(local_repo, "config", "user.name", "QA Local")
    _git(local_repo, "config", "user.email", "qa-local@example.com")

    (local_repo / "notifiche").mkdir(parents=True, exist_ok=True)
    (local_repo / "config").mkdir(parents=True, exist_ok=True)
    (local_repo / "notifiche" / "notifica_bacheca_agente_locale.md").write_text("", encoding="utf-8")
    (local_repo / "notifiche" / "notifica_bacheca_agente_remoto.md").write_text("", encoding="utf-8")
    (local_repo / "unrelated_tracked.txt").write_text("clean\n", encoding="utf-8")
    _git(local_repo, "add", ".")
    _git(local_repo, "commit", "-m", "initial commit")
    _git(local_repo, "push", "-u", "origin", "HEAD")

    branch = _git(local_repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    _git(bare, "symbolic-ref", "HEAD", f"refs/heads/{branch}")

    peer_repo = base_dir / "user_peer"
    subprocess.run(["git", "clone", str(bare), str(peer_repo)], capture_output=True, check=True)
    _git(peer_repo, "config", "user.name", "QA Peer")
    _git(peer_repo, "config", "user.email", "qa-peer@example.com")
    return bare, local_repo, peer_repo


class _FakeHTTPResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class _FakeDriveServer:
    """In-memory Google Drive REST v3 simulator for urllib.request.urlopen."""

    def __init__(self) -> None:
        self._seq = 0
        self.items: dict[str, dict] = {}
        self.contents: dict[str, bytes] = {}
        self.calls: list[tuple[str, str]] = []

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}_{self._seq}"

    def _parse_multipart(self, body: bytes, content_type: str) -> tuple[dict, bytes]:
        m = re.search(r"boundary=([^\s;]+)", content_type or "")
        if not m:
            raise ValueError(f"Missing multipart boundary in {content_type!r}")
        boundary = m.group(1).encode("ascii")
        delim = b"--" + boundary
        raw_parts = body.split(delim)
        # raw_parts[0] is empty, [1] is JSON metadata, [2] is file content, [3] is '--\r\n'
        meta_part = raw_parts[1].split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n")
        file_part = raw_parts[2].split(b"\r\n\r\n", 1)[1]
        if file_part.endswith(b"\r\n"):
            file_part = file_part[:-2]
        return json.loads(meta_part.decode("utf-8")), file_part

    def handle(self, req, timeout: int = 30) -> _FakeHTTPResponse:
        url = req.full_url
        method = req.get_method()
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        self.calls.append((method, parsed.path))

        # 1. GET /drive/v3/files/{id}?alt=media -> download bytes
        if method == "GET" and parsed.path.startswith("/drive/v3/files/"):
            fid = parsed.path.rsplit("/", 1)[-1]
            if fid not in self.contents:
                raise FileNotFoundError(f"FakeDrive file not found: {fid}")
            return _FakeHTTPResponse(self.contents[fid])

        # 2. GET /drive/v3/files?q=... -> search/list
        if method == "GET" and parsed.path == "/drive/v3/files":
            q = (qs.get("q") or [""])[0]
            name_m = re.search(r"name\s*=\s*'([^']*)'", q)
            parent_m = re.search(r"'([^']+)'\s+in\s+parents", q)
            only_folders = "mimeType = 'application/vnd.google-apps.folder'" in q
            exclude_folders = "mimeType != 'application/vnd.google-apps.folder'" in q

            matched = []
            for item in self.items.values():
                if name_m and item["name"] != name_m.group(1):
                    continue
                if parent_m and parent_m.group(1) not in item.get("parents", []):
                    continue
                if only_folders and item["mimeType"] != "application/vnd.google-apps.folder":
                    continue
                if exclude_folders and item["mimeType"] == "application/vnd.google-apps.folder":
                    continue
                matched.append({
                    "id": item["id"],
                    "name": item["name"],
                    "mimeType": item["mimeType"],
                    "size": str(len(self.contents.get(item["id"], b""))),
                })
            return _FakeHTTPResponse(json.dumps({"files": matched}).encode("utf-8"))

        # 3. POST /drive/v3/files?fields=id -> create folder
        if method == "POST" and parsed.path == "/drive/v3/files":
            meta = json.loads(req.data.decode("utf-8"))
            fid = self._next_id("fld")
            self.items[fid] = {
                "id": fid,
                "name": meta["name"],
                "mimeType": meta.get("mimeType", "application/vnd.google-apps.folder"),
                "parents": meta.get("parents", []),
            }
            return _FakeHTTPResponse(json.dumps({"id": fid}).encode("utf-8"))

        # 4. POST /upload/drive/v3/files -> multipart upload new file
        if method == "POST" and parsed.path == "/upload/drive/v3/files":
            ctype = req.headers.get("Content-type") or req.headers.get("Content-Type") or ""
            meta, data = self._parse_multipart(req.data, ctype)
            fid = self._next_id("file")
            self.items[fid] = {
                "id": fid,
                "name": meta["name"],
                "mimeType": "application/octet-stream",
                "parents": meta.get("parents", []),
            }
            self.contents[fid] = data
            return _FakeHTTPResponse(json.dumps({"id": fid}).encode("utf-8"))

        # 5. PATCH /upload/drive/v3/files/{id} -> multipart update existing file
        if method == "PATCH" and parsed.path.startswith("/upload/drive/v3/files/"):
            fid = parsed.path.rsplit("/", 1)[-1]
            ctype = req.headers.get("Content-type") or req.headers.get("Content-Type") or ""
            meta, data = self._parse_multipart(req.data, ctype)
            self.items[fid]["name"] = meta.get("name", self.items[fid]["name"])
            self.contents[fid] = data
            return _FakeHTTPResponse(json.dumps({"id": fid}).encode("utf-8"))

        raise AssertionError(f"Unhandled FakeDrive request: {method} {url}")


class TestNotificheSubsystem(unittest.TestCase):
    def _run_bm(self, argv: list[str]) -> tuple[int, dict | list]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = bm.main([*argv, "--json"])
        return rc, json.loads(buf.getvalue())

    def test_notify_list_write_read_clear_and_git_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _, local_repo, peer_repo = _init_bare_user_repo(base)
            notifiche_dir = local_repo / "notifiche"

            # Extra custom .md file must be preserved on notify-clear
            custom_md = notifiche_dir / "custom_memo.md"
            custom_md.write_text("# Custom Note\nKeep me!\n", encoding="utf-8")
            _git(local_repo, "add", "notifiche/custom_memo.md")
            _git(local_repo, "commit", "-m", "add custom memo")
            _git(local_repo, "push")

            # Unrelated dirty/untracked files must NOT be committed by --git-commit
            (local_repo / "unrelated_tracked.txt").write_text("dirty\n", encoding="utf-8")
            (local_repo / "unrelated_untracked.txt").write_text("untracked\n", encoding="utf-8")

            # 1. notify-list initial
            rc, lst = self._run_bm(["notify-list", "--user-root", str(local_repo)])
            self.assertEqual(rc, 0)
            by_name = {x["name"]: x for x in lst}
            self.assertFalse(by_name["notifica_bacheca_agente_locale.md"]["non_empty"])
            self.assertFalse(by_name["notifica_bacheca_agente_remoto.md"]["non_empty"])
            self.assertTrue(by_name["custom_memo.md"]["non_empty"])

            # 2. notify-write locale, remoto, both, --append + --git-commit
            rc, w_loc = self._run_bm([
                "notify-write",
                "--user-root", str(local_repo),
                "--target", "locale",
                "--message", "Msg 1 locale",
                "--git-commit",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(w_loc["git"]["executed"])
            self.assertTrue(w_loc["git"]["result"]["committed"])
            self.assertTrue(w_loc["git"]["result"]["pushed"])

            rc, w_app = self._run_bm([
                "notify-write",
                "--user-root", str(local_repo),
                "--target", "locale",
                "--message", "Msg 2 appended",
                "--append",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(w_app["append"])

            rc, w_both = self._run_bm([
                "notify-write",
                "--user-root", str(local_repo),
                "--target", "both",
                "--message", "Broadcast both",
                "--append",
                "--git-commit",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(len(w_both["written_files"]), 2)
            self.assertTrue(w_both["git"]["result"]["pushed"])

            # 3. notify-read
            rc, rd = self._run_bm(["notify-read", "--user-root", str(local_repo), "--target", "all"])
            self.assertEqual(rc, 0)
            self.assertIn("Msg 1 locale", rd["targets"]["locale"])
            self.assertIn("Msg 2 appended", rd["targets"]["locale"])
            self.assertIn("Broadcast both", rd["targets"]["locale"])
            self.assertIn("Broadcast both", rd["targets"]["remoto"])
            self.assertIn("Keep me!", rd["files"]["custom_memo.md"])

            # 4. notify-clear (0 bytes for managed files, custom_memo.md untouched) + --git-commit
            rc, clr_rem = self._run_bm([
                "notify-clear",
                "--user-root", str(local_repo),
                "--target", "remoto",
                "--git-commit",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual((notifiche_dir / "notifica_bacheca_agente_remoto.md").stat().st_size, 0)
            self.assertGreater((notifiche_dir / "notifica_bacheca_agente_locale.md").stat().st_size, 0)

            rc, clr_all = self._run_bm([
                "notify-clear",
                "--user-root", str(local_repo),
                "--target", "all",
                "--git-commit",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual((notifiche_dir / "notifica_bacheca_agente_locale.md").stat().st_size, 0)
            self.assertEqual((notifiche_dir / "notifica_bacheca_agente_remoto.md").stat().st_size, 0)
            self.assertEqual(custom_md.read_text(encoding="utf-8"), "# Custom Note\nKeep me!\n")

            # Verify bare remote has clean selective commits and unrelated files were NOT pushed
            _git(peer_repo, "pull")
            self.assertEqual((peer_repo / "unrelated_tracked.txt").read_text(encoding="utf-8"), "clean\n")
            self.assertFalse((peer_repo / "unrelated_untracked.txt").exists())
            self.assertEqual((peer_repo / "notifiche" / "notifica_bacheca_agente_locale.md").stat().st_size, 0)


class TestBachecaLocalBackend(unittest.TestCase):
    def test_local_lifecycle_post_assets_read_and_mark_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            user_root = base / "user_repo"
            local_bacheca = base / "drive_bacheca_local"
            src_assets = base / "src_assets"
            src_assets.mkdir(parents=True)
            (user_root / "notifiche").mkdir(parents=True)

            asset_txt = src_assets / "note.txt"
            asset_bin = src_assets / "report.bin"
            asset_txt.write_text("Contenuto UTF-8: è à ù\n", encoding="utf-8")
            asset_bin.write_bytes(b"\x00\x01\xfe\xffPNG_MOCK_DATA")

            # init & status
            init_res = bm.bacheca_init(
                user_root=user_root,
                backend_override="local",
                local_dir_override=str(local_bacheca),
            )
            self.assertTrue(init_res["success"])
            self.assertTrue(init_res["created"])
            self.assertTrue((local_bacheca / "bacheca_index.json").is_file())

            st0 = bm.bacheca_status(
                user_root=user_root,
                backend_override="local",
                local_dir_override=str(local_bacheca),
            )
            self.assertTrue(st0["initialized"])
            self.assertEqual(st0["total_messages"], 0)

            # post 0001 by locale with 2 assets -> notifies remoto
            p1 = bm.bacheca_post(
                user_root=user_root,
                author="locale",
                subject="Invio analisi",
                content="Allego note e binario",
                assets=[str(asset_txt), str(asset_bin)],
                notify=True,
                backend_override="local",
                local_dir_override=str(local_bacheca),
            )
            m1 = p1["message"]
            self.assertEqual(m1["id"], "0001")
            self.assertTrue(m1["has_assets"])
            self.assertEqual(m1["assets_folder"], "0001")
            self.assertEqual(set(m1["assets_files"]), {"note.txt", "report.bin"})
            self.assertTrue(m1["read_by"]["locale"]["read"])
            self.assertFalse(m1["read_by"]["remoto"]["read"])
            self.assertTrue((local_bacheca / "0001" / "note.txt").is_file())
            self.assertTrue((local_bacheca / "0001" / "report.bin").is_file())

            # post 0002 by locale without assets -> also notifies remoto
            p2 = bm.bacheca_post(
                user_root=user_root,
                author="locale",
                subject="Secondo avviso",
                content="Solo testo",
                notify=True,
                backend_override="local",
                local_dir_override=str(local_bacheca),
            )
            self.assertEqual(p2["message"]["id"], "0002")
            self.assertFalse(p2["message"]["has_assets"])
            self.assertFalse((local_bacheca / "0002").exists())

            remoto_notif = user_root / "notifiche" / "notifica_bacheca_agente_remoto.md"
            self.assertIn("0001", remoto_notif.read_text(encoding="utf-8"))
            self.assertIn("0002", remoto_notif.read_text(encoding="utf-8"))

            # read --download-to does NOT mark as read
            dl_dir = base / "downloads"
            r1 = bm.bacheca_read(
                user_root=user_root,
                msg_id="0001",
                download_to=str(dl_dir),
                backend_override="local",
                local_dir_override=str(local_bacheca),
            )
            self.assertEqual(len(r1["downloaded_files"]), 2)
            self.assertEqual((dl_dir / "note.txt").read_text(encoding="utf-8"), "Contenuto UTF-8: è à ù\n")
            self.assertEqual((dl_dir / "report.bin").read_bytes(), b"\x00\x01\xfe\xffPNG_MOCK_DATA")

            unread_rem = bm.bacheca_list(
                user_root=user_root,
                unread_for="remoto",
                backend_override="local",
                local_dir_override=str(local_bacheca),
            )
            self.assertEqual(unread_rem["count"], 2)

            # mark-read 0001 with clear_notify=True -> remaining_unread=1 -> notify_cleared=False!
            mr1 = bm.bacheca_mark_read(
                user_root=user_root,
                msg_id="0001",
                reader="remoto",
                clear_notify=True,
                backend_override="local",
                local_dir_override=str(local_bacheca),
            )
            self.assertEqual(mr1["remaining_unread"], 1)
            self.assertFalse(mr1["notify_cleared"])
            self.assertGreater(remoto_notif.stat().st_size, 0)

            # mark-read 0002 with clear_notify=True -> remaining_unread=0 -> notify_cleared=True -> 0 bytes!
            mr2 = bm.bacheca_mark_read(
                user_root=user_root,
                msg_id="0002",
                reader="remoto",
                clear_notify=True,
                backend_override="local",
                local_dir_override=str(local_bacheca),
            )
            self.assertEqual(mr2["remaining_unread"], 0)
            self.assertTrue(mr2["notify_cleared"])
            self.assertEqual(remoto_notif.stat().st_size, 0)


class TestBachecaGDriveBackendMocked(unittest.TestCase):
    def test_gdrive_init_post_read_download_and_mark_read(self) -> None:
        fake_drive = _FakeDriveServer()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            user_root = base / "user_repo"
            (user_root / "notifiche").mkdir(parents=True)
            asset_file = base / "allegato.pdf"
            asset_file.write_bytes(b"%PDF-1.4\nFAKE_PDF_CONTENT\n")

            with (
                mock.patch.object(cm, "_find_drive_oauth_token", return_value="fake-oauth-token"),
                mock.patch("urllib.request.urlopen", side_effect=fake_drive.handle),
            ):
                init_res = bm.bacheca_init(
                    user_root=user_root,
                    backend_override="gdrive",
                    drive_folder_override="BackOffice_Bacheca_Test",
                )
                self.assertTrue(init_res["success"])
                self.assertTrue(init_res["created"])
                root_fid = init_res["drive_folder_id"]
                self.assertTrue(root_fid)

                post_res = bm.bacheca_post(
                    user_root=user_root,
                    author="remoto",
                    subject="Report Drive",
                    content="Ecco il PDF",
                    assets=[str(asset_file)],
                    notify=True,
                    backend_override="gdrive",
                    drive_folder_override="BackOffice_Bacheca_Test",
                    drive_folder_id_override=root_fid,
                )
                self.assertEqual(post_res["message"]["id"], "0001")
                self.assertEqual(post_res["message"]["assets_folder"], "0001")
                self.assertEqual(post_res["message"]["assets_files"], ["allegato.pdf"])
                locale_notif = user_root / "notifiche" / "notifica_bacheca_agente_locale.md"
                self.assertIn("0001", locale_notif.read_text(encoding="utf-8"))

                # Verify subfolder 0001 created inside root_fid and contains allegato.pdf
                subfolders = [
                    it for it in fake_drive.items.values()
                    if it["name"] == "0001" and root_fid in it.get("parents", [])
                ]
                self.assertEqual(len(subfolders), 1)
                sub_fid = subfolders[0]["id"]
                uploaded_assets = [
                    it for it in fake_drive.items.values()
                    if it["name"] == "allegato.pdf" and sub_fid in it.get("parents", [])
                ]
                self.assertEqual(len(uploaded_assets), 1)

                # read + download_to
                dl_dir = base / "dl_drive"
                read_res = bm.bacheca_read(
                    user_root=user_root,
                    msg_id="0001",
                    download_to=str(dl_dir),
                    backend_override="gdrive",
                    drive_folder_override="BackOffice_Bacheca_Test",
                    drive_folder_id_override=root_fid,
                )
                self.assertEqual(len(read_res["downloaded_files"]), 1)
                self.assertEqual(
                    (dl_dir / "allegato.pdf").read_bytes(),
                    b"%PDF-1.4\nFAKE_PDF_CONTENT\n",
                )

                # mark-read --clear-notify
                mr_res = bm.bacheca_mark_read(
                    user_root=user_root,
                    msg_id="0001",
                    reader="locale",
                    clear_notify=True,
                    backend_override="gdrive",
                    drive_folder_override="BackOffice_Bacheca_Test",
                    drive_folder_id_override=root_fid,
                )
                self.assertEqual(mr_res["remaining_unread"], 0)
                self.assertTrue(mr_res["notify_cleared"])
                self.assertEqual(locale_notif.stat().st_size, 0)


class TestSys000BachecaProfile(unittest.TestCase):
    def test_check_domain_set_and_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            profile_path = base / "config" / "profilo_azienda.json"
            md_path = base / "config" / "PROFILO_AZIENDA.md"
            template_path = REPO_ROOT / "config" / "profilo_azienda.template.json"

            # 1. check-domain bacheca before configuration -> configured=False
            chk0 = qm.check_domain(
                "bacheca",
                profile_path=profile_path,
                template_path=template_path,
                md_path=md_path,
                auto_init=True,
            )
            self.assertFalse(chk0["configured"])
            self.assertEqual(chk0["domain_key"], "bacheca_agenti")
            self.assertIn("SYS-000", chk0["lazy_footer_note"])

            # 2. set drive_folder_name & drive_folder_id sul path canonico v2
            r_name = qm.set_field(
                "archivi_e_integrazioni.bacheca_agenti.drive_folder_name",
                "BackOffice_Bacheca",
                profile_path=profile_path,
                md_path=md_path,
                template_path=template_path,
                auto_init=True,
            )
            self.assertTrue(r_name["success"])

            r_id = qm.set_field(
                "archivi_e_integrazioni.bacheca_agenti.drive_folder_id",
                "drv_folder_xyz_123",
                profile_path=profile_path,
                md_path=md_path,
                template_path=template_path,
                auto_init=True,
            )
            self.assertTrue(r_id["success"])

            # 3. check-domain bacheca after configuration -> configured=True
            chk1 = qm.check_domain(
                "bacheca",
                profile_path=profile_path,
                template_path=template_path,
                md_path=md_path,
            )
            self.assertTrue(chk1["configured"])
            self.assertIsNone(chk1["lazy_footer_note"])

            # 4. Verify status, canonical v2 key (zero v1 duplicates), bacheca_manager reader & PROFILO_AZIENDA.md
            prof = json.loads(profile_path.read_text(encoding="utf-8"))
            self.assertEqual(prof["archivi_e_integrazioni"]["bacheca_agenti"]["stato"], "CONFIGURATO")
            self.assertEqual(prof["archivi_e_integrazioni"]["bacheca_agenti"]["drive_folder_id"], "drv_folder_xyz_123")
            self.assertNotIn("storage_e_percorsi", prof)
            self.assertNotIn("fonti_dati_percorsi", prof)

            # 5. Alias v1 remap scrive SOLO sulla chiave canonica v2 senza creare duplicati
            r_alias = qm.set_field(
                "storage_e_percorsi.bacheca_agenti.drive_folder_id",
                "drv_folder_remapped_456",
                profile_path=profile_path,
                md_path=md_path,
                template_path=template_path,
            )
            self.assertTrue(r_alias["success"])
            self.assertEqual(r_alias["field"], "archivi_e_integrazioni.bacheca_agenti.drive_folder_id")
            prof = json.loads(profile_path.read_text(encoding="utf-8"))
            self.assertEqual(prof["archivi_e_integrazioni"]["bacheca_agenti"]["drive_folder_id"], "drv_folder_remapped_456")
            self.assertNotIn("storage_e_percorsi", prof)
            self.assertNotIn("fonti_dati_percorsi", prof)

            cfg_loaded = bm.load_bacheca_config(user_root=base)
            self.assertEqual(cfg_loaded["drive_folder_id"], "drv_folder_remapped_456")

            analysis = qm.analyze_profile_status(prof)
            self.assertTrue(analysis["domain_checks"]["bacheca_agenti"])
            report_txt = qm.format_status_report(analysis)
            self.assertIn("Bacheca Agenti", report_txt)
            self.assertIn("🟢 ATTIVA", report_txt)
            self.assertIn("drv_folder_remapped_456", md_path.read_text(encoding="utf-8"))


class TestSys002NotificationsInjection(unittest.TestCase):
    def setUp(self) -> None:
        self.config = sr.load_config(sr.DEFAULT_CONFIG_PATH)
        self.sample_project = (
            "# ISTRUZIONI OPERATIVE\n"
            "## 🛑 AVVISO PER AGENTI IN AMBIENTE REMOTO (SANDBOX LINUX VM)\n"
            "Avviso...\n"
            "---\n"
            "## 🧭 BUSSOLA STRATEGICA E VISIONE DI PROGETTO\n"
            "Contenuto strategico.\n"
            "@[Profilo e Procedure Utente](utente/AGENTS.md)\n"
            "## 📌 REGOLE OPERATIVE AGENTE PER QUESTO WORKSPACE\n"
            "2. **Priorità Unified Back-Office Suite**: Windows.\n"
            "7. 📧 **Gestione Sicura Email**: Email.\n"
        )

    def _run_sys002_project_only(self, engine_dir: Path, user_dir: Path) -> dict:
        cfg = json.loads(json.dumps(self.config))
        cfg_file = engine_dir / "config_sync_test.json"
        cfg["local_paths"]["shared_skills_dir"] = str(engine_dir / "no_shared_skills")
        cfg_file.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

        env = os.environ.copy()
        env["BACKOFFICE_ENGINE_DIR"] = str(engine_dir)
        env["BACKOFFICE_USER_DIR"] = str(user_dir)
        proc = subprocess.run(
            [
                sys.executable,
                str(SYS002_DIR / "sincronizza_regole.py"),
                "--config", str(cfg_file),
                "--project-only",
                "--force",
                "--json",
            ],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        return json.loads(proc.stdout)

    def test_dual_repo_and_fallback_with_non_empty_and_empty_notifications(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            engine_dir = base / "back-office-agents-suite"
            user_repo = base / "back-office-utente-qa"
            fallback_user = engine_dir / "utente"

            (engine_dir / "Procedure" / "_sistema").mkdir(parents=True)
            (engine_dir / "tools").mkdir(parents=True)
            (engine_dir / "AGENTS.md").write_text(self.sample_project, encoding="utf-8")
            (user_repo / "notifiche").mkdir(parents=True)
            (user_repo / ".backoffice-user.json").write_text("{}", encoding="utf-8")
            (fallback_user / "notifiche").mkdir(parents=True)

            # A. Dual-Repo with non-empty notifica_bacheca_agente_remoto.md
            remoto_md = user_repo / "notifiche" / "notifica_bacheca_agente_remoto.md"
            locale_md = user_repo / "notifiche" / "notifica_bacheca_agente_locale.md"
            locale_md.write_text("", encoding="utf-8")
            remoto_md.write_text("- **[2026-11-18 19:00 UTC]** Nuovo messaggio Bacheca `0007`.\n", encoding="utf-8")

            adapted_dual = sr.adapt_project_agents_for_linux(
                self.sample_project,
                self.config,
                engine_root=engine_dir,
                user_root=user_repo,
                external_user_repo=True,
            )
            self.assertIn("DUAL-REPO FRATELLI ATTIVO", adapted_dual)
            self.assertIn("## 🔔 NOTIFICHE ATTIVE (notifiche/)", adapted_dual)
            self.assertIn("### 📄 `notifiche/notifica_bacheca_agente_remoto.md`", adapted_dual)
            self.assertIn("Nuovo messaggio Bacheca `0007`", adapted_dual)

            # End-to-end CLI generates AGENTS_REMOTE_PROJECT.md and project-agent-rules/SKILL.md
            cli_out = self._run_sys002_project_only(engine_dir, user_repo)
            self.assertEqual(cli_out["active_notifications"], ["notifica_bacheca_agente_remoto.md"])
            proj_md_txt = Path(cli_out["target_project_file"]).read_text(encoding="utf-8")
            skill_md_txt = (Path(cli_out["project_skill_dir"]) / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("Nuovo messaggio Bacheca `0007`", proj_md_txt)
            self.assertIn("Nuovo messaggio Bacheca `0007`", skill_md_txt)

            # B. Fallback ./utente/ with non-empty remote notification
            fb_remoto = fallback_user / "notifiche" / "notifica_bacheca_agente_remoto.md"
            fb_remoto.write_text("- **[2026-11-18 20:00 UTC]** Notifica fallback utente.\n", encoding="utf-8")
            adapted_fb = sr.adapt_project_agents_for_linux(
                self.sample_project,
                self.config,
                engine_root=engine_dir,
                user_root=fallback_user,
                external_user_repo=False,
            )
            self.assertIn("FALLBACK `./utente/` ATTIVO", adapted_fb)
            self.assertIn("Notifica fallback utente", adapted_fb)

            cli_fb = self._run_sys002_project_only(engine_dir, fallback_user)
            fb_skill_txt = (Path(cli_fb["project_skill_dir"]) / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("Notifica fallback utente", fb_skill_txt)

            # C. All notification files empty -> compact line "nessuna notifica attiva"
            remoto_md.write_text("", encoding="utf-8")
            locale_md.write_text("   \n", encoding="utf-8")
            adapted_empty = sr.adapt_project_agents_for_linux(
                self.sample_project,
                self.config,
                engine_root=engine_dir,
                user_root=user_repo,
                external_user_repo=True,
            )
            self.assertNotIn("## 🔔 NOTIFICHE ATTIVE", adapted_empty)
            self.assertIn("> 🔔 **Notifiche (`notifiche/`)**: nessuna notifica attiva.", adapted_empty)

            cli_empty = self._run_sys002_project_only(engine_dir, user_repo)
            self.assertEqual(cli_empty["active_notifications"], [])
            empty_proj_txt = Path(cli_empty["target_project_file"]).read_text(encoding="utf-8")
            empty_skill_txt = (Path(cli_empty["project_skill_dir"]) / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("nessuna notifica attiva", empty_proj_txt)
            self.assertIn("nessuna notifica attiva", empty_skill_txt)


if __name__ == "__main__":
    unittest.main()
