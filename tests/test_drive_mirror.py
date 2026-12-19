#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_drive_mirror.py
--------------------------
Suite di test unitari 100% offline/isolati (zero chiamate reali a Google Drive,
zero modifiche al Task Scheduler di Windows, zero stampa di segreti OAuth) per:
- `tools/drive_mirror.py` (filtri PMI, blocklist anti-segreti, multi-sorgente
  `api_mirror` vs `native_drive`, comandi remoti VM Linux, fallback Zero-GCP
  `GDriveCliClient`, conflitti non distruttivi, lockfile + stale-lock recovery,
  health JSON & rotazione log).
- `tools/drive_mirror_setup.py` (`discover`, `add-source`, `remove-source`,
  `scheduler install --dry-run` e risoluzione launcher silente `pythonw`/`powershell_hidden`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

_ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(_ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_ENGINE_ROOT))

from tools import credentials_manager as cred_mgr
from tools import drive_mirror as dm
from tools import drive_mirror_setup as dms
from tools import workspace_paths as wp

_WINDOWS_ABS_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[/\\]")
_WINDOWS_ABS_PATH_IGNORE_FILE_URI_RE = re.compile(r"(?<!file:///)(?<![A-Za-z0-9_])[A-Za-z]:[/\\]")


def _sha256_md5(data: bytes) -> Tuple[str, str]:
    return hashlib.sha256(data).hexdigest(), hashlib.md5(data).hexdigest()


class FakeDriveClient(dm.DriveClient):
    """Client Google Drive in-memory 100% offline per test unitari deterministici."""

    backend_name: str = "fake_drive_client"

    def __init__(self, root_folders: Optional[Dict[str, str]] = None) -> None:
        self._id_counter = 100
        # folder_id -> {"root_id": str, "prefix": Tuple[str, ...], "name": str, "parent_id": Optional[str]}
        self.folders: Dict[str, Dict[str, Any]] = {}
        # root_id -> {rel_path: {"id": str, "content": bytes, "mtime": float, "modifiedTime": str, "mime_type": str}}
        self.files_by_root: Dict[str, Dict[str, Dict[str, Any]]] = {}
        # file_id -> (root_id, rel_path)
        self.file_index: Dict[str, Tuple[str, str]] = {}

        self.upload_calls: List[Dict[str, Any]] = []
        self.download_calls: List[Dict[str, Any]] = []
        self.list_calls: List[str] = []

        for fid, fname in (root_folders or {}).items():
            self.register_root_folder(fid, fname)

    def _next_id(self, prefix: str = "id") -> str:
        self._id_counter += 1
        return f"{prefix}_{self._id_counter}"

    def register_root_folder(self, folder_id: str, name: str = "Root") -> None:
        self.folders[folder_id] = {
            "root_id": folder_id,
            "prefix": (),
            "name": name,
            "parent_id": None,
        }
        self.files_by_root.setdefault(folder_id, {})

    def put_remote_file(
        self,
        root_folder_id: str,
        rel_path: str,
        content: bytes,
        *,
        file_id: Optional[str] = None,
        mtime: Optional[float] = None,
        mime_type: str = "application/octet-stream",
    ) -> str:
        if root_folder_id not in self.folders:
            self.register_root_folder(root_folder_id)
        norm = dm._normalize_rel_path(rel_path)
        existing = self.files_by_root[root_folder_id].get(norm)
        fid = file_id or (existing["id"] if existing else self._next_id("file"))
        ts = mtime if mtime is not None else time.time()
        mod_iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        self.files_by_root[root_folder_id][norm] = {
            "id": fid,
            "content": bytes(content),
            "mtime": ts,
            "modifiedTime": mod_iso,
            "mime_type": mime_type,
        }
        self.file_index[fid] = (root_folder_id, norm)
        return fid

    def get_remote_bytes(self, root_folder_id: str, rel_path: str) -> bytes:
        norm = dm._normalize_rel_path(rel_path)
        return self.files_by_root[root_folder_id][norm]["content"]

    def list_recursive(self, root_folder_id: str) -> Dict[str, Dict[str, Any]]:
        self.list_calls.append(root_folder_id)
        raw_map = self.files_by_root.get(root_folder_id, {})
        out: Dict[str, Dict[str, Any]] = {}
        for rel, meta in raw_map.items():
            sha_hex, md5_hex = _sha256_md5(meta["content"])
            out[rel] = {
                "rel_path": rel,
                "id": meta["id"],
                "drive_file_id": meta["id"],
                "sha256": sha_hex,
                "md5": md5_hex,
                "md5Checksum": md5_hex,
                "size": len(meta["content"]),
                "mtime": meta["mtime"],
                "modifiedTime": meta["modifiedTime"],
                "modified_time": meta["modifiedTime"],
                "mime_type": meta["mime_type"],
            }
        return out

    def find_folder(self, folder_name: str, parent_id: Optional[str] = None) -> Optional[str]:
        for fid, info in self.folders.items():
            if info["name"] == folder_name and info["parent_id"] == parent_id:
                return fid
        return None

    def create_folder(self, folder_name: str, parent_id: Optional[str] = None) -> str:
        fid = self._next_id("fld")
        if parent_id and parent_id in self.folders:
            parent_info = self.folders[parent_id]
            root_id = parent_info["root_id"]
            prefix = tuple(parent_info["prefix"]) + (folder_name,)
        else:
            root_id = fid
            prefix = ()
            self.files_by_root.setdefault(root_id, {})
        self.folders[fid] = {
            "root_id": root_id,
            "prefix": prefix,
            "name": folder_name,
            "parent_id": parent_id,
        }
        return fid

    def upload_file(
        self,
        folder_id: str,
        local_file: Path,
        *,
        filename: Optional[str] = None,
        mime_type: Optional[str] = None,
    ) -> str:
        info = self.folders.get(folder_id)
        if info is None:
            self.register_root_folder(folder_id)
            info = self.folders[folder_id]
        name = filename or Path(local_file).name
        rel_parts = tuple(info["prefix"]) + (name,)
        rel_path = "/".join(rel_parts)
        data = Path(local_file).read_bytes()
        fid = self.put_remote_file(
            info["root_id"],
            rel_path,
            data,
            mime_type=mime_type or "application/octet-stream",
        )
        self.upload_calls.append({
            "folder_id": folder_id,
            "root_id": info["root_id"],
            "rel_path": rel_path,
            "file_id": fid,
            "size": len(data),
        })
        return fid

    def download_file(self, file_id: str, dest_file: Path) -> None:
        if file_id not in self.file_index:
            raise FileNotFoundError(f"FakeDriveClient: file_id non trovato: {file_id}")
        root_id, rel_path = self.file_index[file_id]
        data = self.files_by_root[root_id][rel_path]["content"]
        dest = Path(dest_file)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        self.download_calls.append({
            "file_id": file_id,
            "root_id": root_id,
            "rel_path": rel_path,
            "dest": str(dest),
            "size": len(data),
        })


def _write_sparse_file(path: Path, size_bytes: int) -> Path:
    """Crea rapidamente un file della dimensione esatta richiesta senza allocazioni lente."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        if size_bytes > 0:
            f.seek(size_bytes - 1)
            f.write(b"\x00")
    return path


def _init_temp_user_root(
    base_dir: Path,
    work_sources: List[Dict[str, Any]],
    local_sources: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Path:
    """Prepara una user_root isolata con profilo_azienda.json e (opzionalmente) local_machine.json."""
    user_root = base_dir / "user_root"
    cfg_dir = user_root / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (user_root / "runtime").mkdir(parents=True, exist_ok=True)

    template_path = wp.get_engine_profile_template(engine_root=_ENGINE_ROOT)
    if template_path.is_file():
        profilo = json.loads(template_path.read_text(encoding="utf-8"))
        profilo.setdefault("identita_azienda", {})["ragione_sociale"] = "Azienda Test S.r.l."
        profilo.setdefault("archivi_e_integrazioni", {})["work_sources"] = work_sources
    else:
        profilo = {
            "schema_version": "2.0",
            "identita_azienda": {
                "ragione_sociale": "Azienda Test S.r.l.",
            },
            "archivi_e_integrazioni": {
                "work_sources": work_sources,
            },
        }
    (cfg_dir / "profilo_azienda.json").write_text(
        json.dumps(profilo, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    if local_sources is not None:
        local_cfg = {
            "schema_version": "1.0",
            "paths": {},
            "drive_mirror": {
                "enabled": True,
                "mode": "multi_source",
                "sources": local_sources,
            },
        }
        (cfg_dir / "local_machine.json").write_text(
            json.dumps(local_cfg, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    return user_root


class TestDriveMirrorFiltersAndEligibility(unittest.TestCase):
    """1. Filtri PMI (`evaluate_file_eligibility` & `plan`): dimensione, profili estensioni, blocklist."""

    def test_max_file_mb_25_and_extensions_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # File ammessi dal profilo office
            for fname in ("contratto.docx", "bilancio.pdf", "scadenze.xlsx"):
                p = root / fname
                p.write_bytes(b"contenuto-office")
                ok, cat, reason = dm.evaluate_file_eligibility(
                    p, fname, max_file_mb=25, extensions_profile="office"
                )
                self.assertTrue(ok, f"{fname} dovrebbe essere ammesso in profile=office")
                self.assertEqual(cat, "eligible")
                self.assertEqual(reason, "ok")

            # File esclusi per estensione dal profilo office
            for fname in ("video.mp4", "installer.exe", "archivio.zip"):
                p = root / fname
                p.write_bytes(b"binario")
                ok, cat, reason = dm.evaluate_file_eligibility(
                    p, fname, max_file_mb=25, extensions_profile="office"
                )
                self.assertFalse(ok)
                self.assertEqual(cat, "skipped_extension")
                self.assertIn("office", reason)

                # Con profile="all" diventano ammessi
                ok_all, cat_all, _ = dm.evaluate_file_eligibility(
                    p, fname, max_file_mb=25, extensions_profile="all"
                )
                self.assertTrue(ok_all)
                self.assertEqual(cat_all, "eligible")

            # Profilo custom: ammette solo .pdf e .dwg
            dwg = root / "pianta.dwg"
            dwg.write_bytes(b"cad")
            ok_c1, cat_c1, _ = dm.evaluate_file_eligibility(
                dwg, "pianta.dwg", max_file_mb=25, extensions_profile="custom", allowed_extensions=[".dwg", "pdf"]
            )
            self.assertTrue(ok_c1)
            self.assertEqual(cat_c1, "eligible")

            docx = root / "contratto.docx"
            ok_c2, cat_c2, reason_c2 = dm.evaluate_file_eligibility(
                docx, "contratto.docx", max_file_mb=25, extensions_profile="custom", allowed_extensions=[".dwg", ".pdf"]
            )
            self.assertFalse(ok_c2)
            self.assertEqual(cat_c2, "skipped_extension")
            self.assertIn("custom", reason_c2)

            # Soglia dimensione > 25 MB -> skipped_too_large (anche su .pdf valido)
            big_pdf = _write_sparse_file(root / "enorme.pdf", 26 * 1024 * 1024)
            ok_big, cat_big, reason_big = dm.evaluate_file_eligibility(
                big_pdf, "enorme.pdf", max_file_mb=25, extensions_profile="office"
            )
            self.assertFalse(ok_big)
            self.assertEqual(cat_big, "skipped_too_large")
            self.assertEqual(reason_big, "size_mb>25")

    def test_blocklist_priority_even_with_profile_all_and_plan_counters(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work_dir = root / "work"
            work_dir.mkdir()

            # File eligibili
            (work_dir / "fattura.pdf").write_bytes(b"%PDF-1.4 ok")
            (work_dir / "verbale.docx").write_bytes(b"PK-docx")

            # File > 25 MB
            _write_sparse_file(work_dir / "scansione_pesante.pdf", 26 * 1024 * 1024)

            # File estensioni escluse in office
            (work_dir / "clip.mp4").write_bytes(b"mp4")
            (work_dir / "setup.exe").write_bytes(b"exe")
            (work_dir / "pack.zip").write_bytes(b"zip")

            # File/cartelle in blocklist anti-segreti
            blocked_rel_paths = [
                ".env",
                "token.json",
                "client_secret.json",
                "secrets.enc",
                "local_machine.json",
                "report.docx.bak",
                ".git/config",
            ]
            for rel in blocked_rel_paths:
                fp = work_dir / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_bytes(b"SENSITIVE")
                ok, cat, _ = dm.evaluate_file_eligibility(
                    fp, rel, max_file_mb=25, extensions_profile="all"
                )
                self.assertFalse(ok, f"{rel} deve essere bloccato anche con profile='all'")
                self.assertEqual(cat, "skipped_blocked")

            # Verifica cmd_plan (100% offline/dry-run) con conteggi distinti
            user_root = _init_temp_user_root(root, work_sources=[])
            plan = dm.cmd_plan(
                user_root=user_root,
                direction="both",
                local_dir_arg=str(work_dir),
                max_file_mb=25,
                extensions_profile="office",
                allow_network=False,
            )
            self.assertTrue(plan["ok"])
            self.assertTrue(plan["dry_run"])
            summary = plan["summary"]
            self.assertEqual(summary["upload"], 2)
            self.assertEqual(summary["skipped_too_large"], 1)
            self.assertEqual(summary["skipped_extension"], 3)
            # 6 file bloccati nella root + la directory `.git` saltata interamente (7 elementi)
            self.assertEqual(summary["skipped_blocked"], 7)
            self.assertEqual(summary["skipped_security"], 7)

            excluded_by_cat = {x["rel_path"]: x["category"] for x in plan["excluded"]}
            self.assertEqual(excluded_by_cat.get("scansione_pesante.pdf"), "skipped_too_large")
            self.assertEqual(excluded_by_cat.get("clip.mp4"), "skipped_extension")
            self.assertEqual(excluded_by_cat.get(".env"), "skipped_blocked")
            self.assertEqual(excluded_by_cat.get("token.json"), "skipped_blocked")
            self.assertEqual(excluded_by_cat.get("client_secret.json"), "skipped_blocked")
            self.assertEqual(excluded_by_cat.get("secrets.enc"), "skipped_blocked")
            self.assertEqual(excluded_by_cat.get("local_machine.json"), "skipped_blocked")
            self.assertEqual(excluded_by_cat.get("report.docx.bak"), "skipped_blocked")
            self.assertEqual(excluded_by_cat.get(".git"), "skipped_blocked")


class TestDriveMirrorMultiSourceAndRemoteCommands(unittest.TestCase):
    """2. Multi-sorgente `api_mirror` vs `native_drive` + comandi on-demand VM Linux."""

    def test_sync_apply_handles_api_mirror_and_skips_native_drive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dir_api = root / "cartella_api"
            dir_native = root / "cartella_native"
            dir_api.mkdir()
            dir_native.mkdir()

            (dir_api / "locale_nuovo.docx").write_bytes(b"nuovo-file-locale")
            (dir_native / "non_toccare.docx").write_bytes(b"gestito-da-drive-desktop")

            fake_client = FakeDriveClient({
                "fld_api": "BackOffice_API",
                "fld_native": "BackOffice_Native",
            })
            fake_client.put_remote_file("fld_api", "remoto_nuovo.pdf", b"%PDF-remoto")
            fake_client.put_remote_file("fld_native", "remoto_nativo.pdf", b"%PDF-nativo")

            work_sources = [
                {
                    "id": "ufficio_api",
                    "label": "Documenti Ufficio API",
                    "remote_folder_name": "BackOffice_API",
                    "remote_folder_id": "fld_api",
                    "max_file_mb": 25,
                    "extensions_profile": "office",
                    "allowed_extensions": [],
                    "include_sqlite": False,
                },
                {
                    "id": "archivio_nativo",
                    "label": "Archivio Drive Desktop",
                    "remote_folder_name": "BackOffice_Native",
                    "remote_folder_id": "fld_native",
                    "max_file_mb": 25,
                    "extensions_profile": "office",
                    "allowed_extensions": [],
                    "include_sqlite": False,
                },
            ]
            local_sources = {
                "ufficio_api": {"local_path": str(dir_api), "mode": "api_mirror", "enabled": True},
                "archivio_nativo": {"local_path": str(dir_native), "mode": "native_drive", "enabled": True},
            }
            user_root = _init_temp_user_root(root, work_sources, local_sources)

            res = dm.cmd_sync(user_root=user_root, apply=True, drive_client=fake_client)
            self.assertTrue(res["ok"])
            self.assertFalse(res["dry_run"])
            self.assertFalse(res["skipped_locked"])

            by_src = {s["source_id"]: s for s in res["sources"]}
            self.assertEqual(by_src["ufficio_api"]["status"], "synced")
            self.assertEqual(by_src["ufficio_api"]["summary"]["uploaded"], 1)
            self.assertEqual(by_src["ufficio_api"]["summary"]["downloaded"], 1)

            self.assertEqual(by_src["archivio_nativo"]["status"], "handled_by_native_drive")
            self.assertEqual(by_src["archivio_nativo"]["mode"], "native_drive")
            self.assertEqual(by_src["archivio_nativo"]["summary"]["uploaded"], 0)
            self.assertEqual(by_src["archivio_nativo"]["summary"]["downloaded"], 0)

            # Verifica I/O effettivo: solo fld_api sincronizzata, fld_native mai toccata
            self.assertEqual(fake_client.get_remote_bytes("fld_api", "locale_nuovo.docx"), b"nuovo-file-locale")
            self.assertEqual((dir_api / "remoto_nuovo.pdf").read_bytes(), b"%PDF-remoto")
            self.assertFalse((dir_native / "remoto_nativo.pdf").exists())
            self.assertNotIn("fld_native", fake_client.list_calls)

    def test_remote_on_demand_commands_work_without_local_machine_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Simula VM Linux remota: local_machine.json ASSENTE (local_sources=None)
            work_sources = [
                {
                    "id": "api_src",
                    "label": "Sorgente API",
                    "remote_folder_name": "Work_API",
                    "remote_folder_id": "fld_api_vm",
                    "max_file_mb": 25,
                    "extensions_profile": "office",
                    "allowed_extensions": [],
                    "include_sqlite": False,
                },
                {
                    "id": "native_src",
                    "label": "Sorgente Nativa",
                    "remote_folder_name": "Work_Native",
                    "remote_folder_id": "fld_native_vm",
                    "max_file_mb": 25,
                    "extensions_profile": "office",
                    "allowed_extensions": [],
                    "include_sqlite": False,
                },
            ]
            user_root = _init_temp_user_root(root, work_sources, local_sources=None)
            self.assertFalse((user_root / "config" / "local_machine.json").exists())

            fake_client = FakeDriveClient({
                "fld_api_vm": "Work_API",
                "fld_native_vm": "Work_Native",
            })
            fake_client.put_remote_file("fld_api_vm", "offerte/preventivo_2026.pdf", b"%PDF-api-vm")
            fake_client.put_remote_file("fld_native_vm", "contratti/contratto_alpha.docx", b"DOCX-native-vm")

            # 1. sources
            src_res = dm.cmd_sources(user_root=user_root)
            self.assertTrue(src_res["ok"])
            self.assertEqual(src_res["count"], 2)
            ids = {s["id"]: s for s in src_res["sources"]}
            self.assertTrue(ids["api_src"]["remote_ready"])
            self.assertTrue(ids["native_src"]["remote_ready"])
            self.assertEqual(ids["api_src"]["mode"], "unconfigured")
            self.assertEqual(ids["native_src"]["mode"], "unconfigured")

            # 2. remote-list + remote-get + remote-put (dry-run & apply) su ENTRAMBE le sorgenti
            for sid, rpath, expected_bytes, fld_id in (
                ("api_src", "offerte/preventivo_2026.pdf", b"%PDF-api-vm", "fld_api_vm"),
                ("native_src", "contratti/contratto_alpha.docx", b"DOCX-native-vm", "fld_native_vm"),
            ):
                lst = dm.cmd_remote_list(sid, user_root=user_root, drive_client=fake_client)
                self.assertTrue(lst["ok"])
                self.assertEqual(lst["count"], 1)
                self.assertEqual(lst["files"][0]["rel_path"], rpath)

                got = dm.cmd_remote_get(sid, rpath, user_root=user_root, drive_client=fake_client)
                self.assertTrue(got["ok"])
                downloaded_p = Path(got["local_path"])
                self.assertTrue(downloaded_p.is_file())
                self.assertEqual(downloaded_p.read_bytes(), expected_bytes)

                # remote-put dry-run & apply
                up_local = root / f"nuovo_{sid}.pdf"
                up_local.write_bytes(f"contenuto-{sid}".encode("utf-8"))

                put_dry = dm.cmd_remote_put(
                    sid,
                    str(up_local),
                    remote_path=f"out/{up_local.name}",
                    user_root=user_root,
                    apply=False,
                    drive_client=fake_client,
                )
                self.assertTrue(put_dry["ok"])
                self.assertTrue(put_dry["dry_run"])
                self.assertEqual(put_dry["operation"], "create")
                self.assertNotIn(f"out/{up_local.name}", fake_client.files_by_root[fld_id])

                put_app = dm.cmd_remote_put(
                    sid,
                    str(up_local),
                    remote_path=f"out/{up_local.name}",
                    user_root=user_root,
                    apply=True,
                    drive_client=fake_client,
                )
                self.assertTrue(put_app["ok"])
                self.assertFalse(put_app["dry_run"])
                self.assertEqual(
                    fake_client.get_remote_bytes(fld_id, f"out/{up_local.name}"),
                    f"contenuto-{sid}".encode("utf-8"),
                )

            # 3. Blocco file non eligibili su remote-put (blocklist, estensione, dimensione)
            bad_secret = root / ".env"
            bad_secret.write_text("SECRET=123", encoding="utf-8")
            with self.assertRaises(dm.FileNotEligibleError) as ctx_blk:
                dm.cmd_remote_put("api_src", str(bad_secret), user_root=user_root, apply=True, drive_client=fake_client)
            self.assertEqual(ctx_blk.exception.category, "skipped_blocked")

            bad_ext = root / "malware.exe"
            bad_ext.write_bytes(b"MZ")
            with self.assertRaises(dm.FileNotEligibleError) as ctx_ext:
                dm.cmd_remote_put("native_src", str(bad_ext), user_root=user_root, apply=True, drive_client=fake_client)
            self.assertEqual(ctx_ext.exception.category, "skipped_extension")

            bad_large = _write_sparse_file(root / "troppo_grande.pdf", 26 * 1024 * 1024)
            with self.assertRaises(dm.FileNotEligibleError) as ctx_big:
                dm.cmd_remote_put("api_src", str(bad_large), user_root=user_root, apply=True, drive_client=fake_client)
            self.assertEqual(ctx_big.exception.category, "skipped_too_large")


class TestZeroGcpGDriveCliFallback(unittest.TestCase):
    """3. Fallback Zero-GCP `GDriveCliClient` senza token.json con `shutil.which` + `subprocess.run` mockati."""

    def test_auto_selects_gdrive_cli_and_recommends_native_drive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work_sources = [
                {
                    "id": "zero_gcp_src",
                    "label": "Documenti Zero-GCP",
                    "remote_folder_name": "BackOffice_ZeroGCP",
                    "remote_folder_id": "fld_zgcp",
                    "max_file_mb": 25,
                    "extensions_profile": "office",
                    "allowed_extensions": [],
                    "include_sqlite": False,
                },
            ]
            user_root = _init_temp_user_root(root, work_sources, local_sources=None)

            cli_calls: List[List[str]] = []

            def _fake_subprocess_run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
                cli_calls.append(list(cmd))
                # cmd[0] == "/fake/bin/gdrive"
                args = cmd[1:]
                if args[:3] == ["readonly", "ls", "fld_zgcp"]:
                    payload = [
                        {
                            "id": "sub_1",
                            "name": "fatture",
                            "mimeType": "application/vnd.google-apps.folder",
                        },
                        {
                            "id": "f_root_1",
                            "name": "elenco.xlsx",
                            "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            "size": 120,
                            "md5Checksum": "abc123",
                            "modifiedTime": "2026-11-24T10:00:00Z",
                        },
                    ]
                    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

                if args[:3] == ["readonly", "ls", "sub_1"]:
                    payload = [
                        {
                            "id": "f_sub_1",
                            "name": "ft_01.pdf",
                            "mimeType": "application/pdf",
                            "size": 18,
                            "md5Checksum": "def456",
                            "modifiedTime": "2026-11-24T11:00:00Z",
                        }
                    ]
                    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

                if args[:2] == ["readonly", "download"]:
                    file_id = args[2]
                    out_idx = args.index("--out") + 1
                    out_path = Path(args[out_idx])
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_bytes(f"downloaded:{file_id}".encode("utf-8"))
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

                if args[:2] == ["readonly", "search"]:
                    # Nessun file/cartella preesistente per il nuovo upload
                    return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

                if args[:2] == ["mutate", "mkdir"]:
                    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"id": "fld_created_99"}), stderr="")

                if args[:2] == ["mutate", "upload"]:
                    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"id": "f_uploaded_77"}), stderr="")

                raise AssertionError(f"Comando gdrive CLI inatteso nei test: {cmd}")

            env_clean = {k: v for k, v in os.environ.items() if k not in ("BACKOFFICE_DRIVE_BACKEND", "GDRIVE_TOKEN_FILE")}
            with (
                mock.patch.dict(os.environ, env_clean, clear=True),
                mock.patch.object(dm, "_oauth_candidate_entries", return_value=[]),
                mock.patch.object(cred_mgr, "_find_drive_oauth_token", return_value=None),
                mock.patch.object(dm.shutil, "which", side_effect=lambda name: "/fake/bin/gdrive" if name == "gdrive" else None),
                mock.patch.object(dm.subprocess, "run", side_effect=_fake_subprocess_run),
            ):
                # 1. inspect_standalone_auth() -> recommended_pmi_mode == "native_drive"
                auth = dm.inspect_standalone_auth(user_root=user_root, verify_refresh=False)
                self.assertTrue(auth["ok"])
                self.assertFalse(auth["token_found"])
                self.assertTrue(auth["gdrive_cli_available"])
                self.assertTrue(auth["remote_ready_via_gdrive_cli"])
                self.assertEqual(auth["recommended_pmi_mode"], "native_drive")

                # 2. remote-list auto-seleziona GDriveCliClient
                lst = dm.cmd_remote_list("zero_gcp_src", user_root=user_root)
                self.assertTrue(lst["ok"])
                self.assertEqual(lst["backend"], "gdrive_cli")
                paths = [x["rel_path"] for x in lst["files"]]
                self.assertEqual(paths, ["elenco.xlsx", "fatture/ft_01.pdf"])

                # 3. remote-get auto-seleziona GDriveCliClient
                got = dm.cmd_remote_get("zero_gcp_src", "fatture/ft_01.pdf", user_root=user_root)
                self.assertTrue(got["ok"])
                self.assertEqual(got["backend"], "gdrive_cli")
                self.assertEqual(Path(got["local_path"]).read_bytes(), b"downloaded:f_sub_1")

                # 4. remote-put (--apply) auto-seleziona GDriveCliClient
                local_new = root / "nuovo_doc.pdf"
                local_new.write_bytes(b"%PDF-zero-gcp")
                put = dm.cmd_remote_put(
                    "zero_gcp_src",
                    str(local_new),
                    remote_path="nuova_dir/nuovo_doc.pdf",
                    user_root=user_root,
                    apply=True,
                )
                self.assertTrue(put["ok"])
                self.assertEqual(put["backend"], "gdrive_cli")
                self.assertEqual(put["drive_file_id"], "f_uploaded_77")
                self.assertTrue(any(c[1:3] == ["mutate", "upload"] for c in cli_calls))


class TestSyncConflictsLockHealthAndLogRotation(unittest.TestCase):
    """4. Conflitti non distruttivi, lockfile + stale-lock recovery, health JSON e log rotation."""

    def test_concurrent_edit_creates_conflict_copy_without_data_loss(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work_dir = root / "work"
            work_dir.mkdir()
            doc_path = work_dir / "preventivo.txt"
            doc_path.write_text("VERSIONE_INIZIALE", encoding="utf-8")

            fake_client = FakeDriveClient({"fld_conf": "Work_Conf"})
            work_sources = [
                {
                    "id": "conf_src",
                    "label": "Sorgente Conflitti",
                    "remote_folder_name": "Work_Conf",
                    "remote_folder_id": "fld_conf",
                    "max_file_mb": 25,
                    "extensions_profile": "office",
                    "allowed_extensions": [],
                    "include_sqlite": False,
                }
            ]
            local_sources = {"conf_src": {"local_path": str(work_dir), "mode": "api_mirror", "enabled": True}}
            user_root = _init_temp_user_root(root, work_sources, local_sources)

            # Prima sync: allinea locale -> remoto e crea baseline nello state
            res1 = dm.cmd_sync(user_root=user_root, apply=True, drive_client=fake_client)
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["totals"]["uploaded"], 1)

            # Modifica concorrente su locale E su remoto
            doc_path.write_text("MODIFICA_LOCALE_PC", encoding="utf-8")
            fake_client.put_remote_file("fld_conf", "preventivo.txt", b"MODIFICA_REMOTA_DRIVE")

            # Seconda sync: rileva conflitto, salva copia locale `.conflict-<ts>.txt`, scarica remoto
            res2 = dm.cmd_sync(user_root=user_root, apply=True, drive_client=fake_client)
            self.assertTrue(res2["ok"])
            self.assertEqual(res2["totals"]["conflicts"], 1)

            conflict_files = list(work_dir.glob("preventivo.conflict-*.txt"))
            self.assertEqual(len(conflict_files), 1)
            self.assertEqual(conflict_files[0].read_text(encoding="utf-8"), "MODIFICA_LOCALE_PC")
            self.assertEqual(doc_path.read_text(encoding="utf-8"), "MODIFICA_REMOTA_DRIVE")

            # Verifica scrittura runtime/drive_mirror_health.json
            health = dm.read_health_status(user_root=user_root)
            self.assertTrue(health["exists"])
            self.assertTrue(health["ok"])
            self.assertEqual(health["auth_status"], "ok")
            self.assertEqual(health["totals"]["conflicts"], 1)
            self.assertEqual(len(health["sources_summary"]), 1)

    def test_active_lock_skips_and_stale_lock_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work_dir = root / "work"
            work_dir.mkdir()
            (work_dir / "nota.txt").write_text("ok", encoding="utf-8")

            fake_client = FakeDriveClient({"fld_lock": "Work_Lock"})
            work_sources = [
                {
                    "id": "lock_src",
                    "label": "Sorgente Lock",
                    "remote_folder_name": "Work_Lock",
                    "remote_folder_id": "fld_lock",
                    "max_file_mb": 25,
                    "extensions_profile": "office",
                    "allowed_extensions": [],
                    "include_sqlite": False,
                }
            ]
            local_sources = {"lock_src": {"local_path": str(work_dir), "mode": "api_mirror", "enabled": True}}
            user_root = _init_temp_user_root(root, work_sources, local_sources)
            lock_path = dm.get_lock_file_path(user_root=user_root)

            # 1. Lockfile attivo (PID corrente vivo, timestamp recente) -> skipped_locked: True
            active_lock_info = {
                "pid": os.getpid(),
                "started_at": dm._now_iso(),
                "started_ts": time.time(),
                "hostname": dm.socket.gethostname(),
            }
            lock_path.write_text(json.dumps(active_lock_info), encoding="utf-8")

            res_locked = dm.cmd_sync(user_root=user_root, apply=True, drive_client=fake_client)
            self.assertTrue(res_locked["ok"])
            self.assertTrue(res_locked["skipped_locked"])
            self.assertEqual(len(fake_client.upload_calls), 0)

            # 2. Stale lock (> 30 minuti fa) -> recovery automatico + sync completato + lock rilasciato
            stale_lock_info = {
                "pid": os.getpid(),
                "started_at": "2020-01-01T00:00:00+00:00",
                "started_ts": time.time() - (dm.STALE_LOCK_SECONDS + 300),
                "hostname": dm.socket.gethostname(),
            }
            lock_path.write_text(json.dumps(stale_lock_info), encoding="utf-8")

            res_recovered = dm.cmd_sync(user_root=user_root, apply=True, drive_client=fake_client)
            self.assertTrue(res_recovered["ok"])
            self.assertFalse(res_recovered["skipped_locked"])
            self.assertTrue(res_recovered["stale_lock_recovered"])
            self.assertEqual(res_recovered["totals"]["uploaded"], 1)
            self.assertFalse(lock_path.exists())

    def test_log_rotation_creates_log_1_when_exceeding_max_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            user_root = Path(td) / "user_root"
            (user_root / "runtime").mkdir(parents=True, exist_ok=True)

            log_path = dm.get_log_file_path(user_root=user_root)
            rotated_path = log_path.with_name(log_path.name + ".1")

            # Scrive una riga oltre soglia personalizzata (256 byte) per forzare rotazione
            dm._append_mirror_log(user_root, "PRIMA_RIGA_" + ("A" * 300), max_bytes=256)
            self.assertTrue(log_path.is_file())
            self.assertFalse(rotated_path.exists())

            dm._append_mirror_log(user_root, "SECONDA_RIGA_DOPO_ROTAZIONE", max_bytes=256)
            self.assertTrue(rotated_path.is_file())
            self.assertIn("PRIMA_RIGA_", rotated_path.read_text(encoding="utf-8"))
            self.assertIn("SECONDA_RIGA_DOPO_ROTAZIONE", log_path.read_text(encoding="utf-8"))
            self.assertNotIn("PRIMA_RIGA_", log_path.read_text(encoding="utf-8"))


class TestDriveMirrorSetupWizard(unittest.TestCase):
    """5. `drive_mirror_setup.py`: discover, add-source, remove-source, scheduler install --dry-run."""

    def test_discover_extra_dir_counts_all_categories(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user_root = _init_temp_user_root(root, work_sources=[])
            fake_home = root / "empty_home"
            fake_home.mkdir()

            extra = root / "cartella_pmi"
            extra.mkdir()
            (extra / "doc1.docx").write_bytes(b"docx")
            (extra / "doc2.pdf").write_bytes(b"%PDF")
            _write_sparse_file(extra / "grosso.pdf", 26 * 1024 * 1024)
            (extra / "video.mp4").write_bytes(b"mp4")
            (extra / "archivio.zip").write_bytes(b"zip")
            (extra / ".env").write_text("KEY=1", encoding="utf-8")
            (extra / "token.json").write_text("{}", encoding="utf-8")

            fake_gdd = {"detected": False, "running": False, "mount_drive": None, "mirror_root": None}
            fake_sched = {
                "ok": True,
                "action": "scheduler-status",
                "supported": True,
                "installed": False,
                "task_name": dm.DEFAULT_SCHEDULER_TASK_NAME,
            }
            with (
                mock.patch.object(dms, "detect_google_drive_desktop", return_value=fake_gdd),
                mock.patch.object(dms, "get_scheduler_status", return_value=fake_sched),
                mock.patch.object(dms.Path, "home", return_value=fake_home),
            ):
                res = dms.cmd_discover(
                    user_root=user_root,
                    extra_dirs=[str(extra)],
                    max_file_mb=25,
                    extensions_profile="office",
                )

            self.assertTrue(res["ok"])
            self.assertEqual(res["action"], "discover")
            matched = [c for c in res["candidates"] if Path(c["path"]).resolve() == extra.resolve()]
            self.assertEqual(len(matched), 1)
            cand = matched[0]
            self.assertEqual(cand["eligible_docs_count"], 2)
            self.assertEqual(cand["skipped_large_count"], 1)
            self.assertEqual(cand["skipped_extension_count"], 2)
            self.assertEqual(cand["skipped_blocked_count"], 2)
            self.assertEqual(cand["suggested_mode"], "api_mirror")

    def test_add_source_and_remove_source_dry_run_and_apply_zero_windows_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user_root = _init_temp_user_root(root, work_sources=[])
            local_folder = root / "Documenti_Contabilita"
            local_folder.mkdir()

            prof_json_path = wp.get_profilo_azienda_json(user_root=user_root, engine_root=_ENGINE_ROOT)
            prof_md_path = wp.get_profilo_azienda_md(user_root=user_root, engine_root=_ENGINE_ROOT)
            local_cfg_path = wp.get_local_machine_config_path(user_root=user_root, engine_root=_ENGINE_ROOT)

            # 1. add-source dry-run: non modifica file
            res_dry = dms.cmd_add_source(
                source_id="contabilita",
                label="Contabilita Aziendale",
                description="Fatture e documenti amministrativi",
                local_path=str(local_folder),
                mode="native_drive",
                remote_folder_name="BackOffice_Contabilita",
                remote_folder_id="fld_contab_123",
                apply=False,
                user_root=user_root,
            )
            self.assertTrue(res_dry["ok"])
            self.assertTrue(res_dry["dry_run"])
            self.assertFalse(local_cfg_path.exists())
            prof_before = json.loads(prof_json_path.read_text(encoding="utf-8"))
            self.assertEqual(prof_before["archivi_e_integrazioni"]["work_sources"], [])

            # Guardia portabilità: blocca path Windows nei campi portabili
            with self.assertRaises(ValueError):
                dms.cmd_add_source(
                    source_id="bad_portable",
                    label="Cartella D:\\Segreta",
                    local_path=str(local_folder),
                    mode="api_mirror",
                    apply=False,
                    user_root=user_root,
                )

            # 2. add-source apply: aggiorna profilo_azienda.json, PROFILO_AZIENDA.md e local_machine.json
            res_apply = dms.cmd_add_source(
                source_id="contabilita",
                label="Contabilita Aziendale",
                description="Fatture e documenti amministrativi",
                local_path=str(local_folder),
                mode="native_drive",
                remote_folder_name="BackOffice_Contabilita",
                remote_folder_id="fld_contab_123",
                apply=True,
                user_root=user_root,
            )
            self.assertTrue(res_apply["ok"])
            self.assertFalse(res_apply["dry_run"])
            self.assertTrue(prof_md_path.is_file())
            self.assertTrue(local_cfg_path.is_file())

            prof_json_raw = prof_json_path.read_text(encoding="utf-8")
            prof_md_raw = prof_md_path.read_text(encoding="utf-8")
            self.assertIsNone(
                _WINDOWS_ABS_PATH_RE.search(prof_json_raw),
                "profilo_azienda.json non deve contenere path assoluti Windows!",
            )
            self.assertIsNone(
                _WINDOWS_ABS_PATH_IGNORE_FILE_URI_RE.search(prof_md_raw),
                "PROFILO_AZIENDA.md non deve contenere path assoluti Windows!",
            )
            self.assertNotIn(str(local_folder), prof_md_raw)
            self.assertNotIn(local_folder.as_posix(), prof_md_raw)
            self.assertIn("Contabilita Aziendale", prof_md_raw)
            self.assertIn("fld_contab_123", prof_md_raw)

            prof_after = json.loads(prof_json_raw)
            ws_list = prof_after["archivi_e_integrazioni"]["work_sources"]
            self.assertEqual(len(ws_list), 1)
            self.assertEqual(ws_list[0]["id"], "contabilita")
            self.assertEqual(ws_list[0]["remote_folder_id"], "fld_contab_123")

            local_after = json.loads(local_cfg_path.read_text(encoding="utf-8"))
            self.assertIn("contabilita", local_after["drive_mirror"]["sources"])
            self.assertEqual(
                Path(local_after["drive_mirror"]["sources"]["contabilita"]["local_path"]).resolve(),
                local_folder.resolve(),
            )
            self.assertEqual(local_after["drive_mirror"]["sources"]["contabilita"]["mode"], "native_drive")

            # 3. remove-source dry-run: non rimuove nulla
            rem_dry = dms.cmd_remove_source(source_id="contabilita", apply=False, user_root=user_root)
            self.assertTrue(rem_dry["ok"])
            self.assertTrue(rem_dry["dry_run"])
            self.assertTrue(rem_dry["found_in_profile"])
            self.assertTrue(rem_dry["found_in_local_machine"])
            self.assertEqual(len(json.loads(prof_json_path.read_text(encoding="utf-8"))["archivi_e_integrazioni"]["work_sources"]), 1)

            # 4. remove-source apply: rimuove da profilo e local_machine.json
            rem_apply = dms.cmd_remove_source(source_id="contabilita", apply=True, user_root=user_root)
            self.assertTrue(rem_apply["ok"])
            self.assertFalse(rem_apply["dry_run"])
            self.assertTrue(rem_apply["removed"])
            self.assertEqual(json.loads(prof_json_path.read_text(encoding="utf-8"))["archivi_e_integrazioni"]["work_sources"], [])
            self.assertNotIn(
                "contabilita",
                json.loads(local_cfg_path.read_text(encoding="utf-8"))["drive_mirror"]["sources"],
            )

    def test_scheduler_install_dry_run_and_silent_launcher_fallbacks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user_root = _init_temp_user_root(root, work_sources=[])

            # Verifica che schtasks NON venga MAI invocato in dry-run
            with mock.patch.object(dms.subprocess, "run", side_effect=AssertionError("schtasks non deve girare in dry-run!")):
                res = dms.cmd_scheduler_install(
                    interval_minutes=15,
                    task_name="AntigravityDriveMirrorTest",
                    apply=False,
                    user_root=user_root,
                )

            self.assertTrue(res["ok"])
            self.assertTrue(res["dry_run"])
            self.assertEqual(res["task_name"], "AntigravityDriveMirrorTest")
            self.assertEqual(res["interval_minutes"], 15)
            self.assertIn("schtasks", res["schtasks_command"])
            self.assertIn("/create", res["schtasks_command"])
            self.assertIn("AntigravityDriveMirrorTest", res["schtasks_command"])
            self.assertIn("launcher", res)
            if os.name == "nt":
                self.assertIn(res["launcher"]["launcher_type"], ("pythonw", "powershell_hidden"))
            # Nessun .vbs o .ps1 creato in dry-run
            self.assertFalse((user_root / "runtime" / "run_drive_mirror_hidden.vbs").exists())
            self.assertFalse((user_root / "runtime" / "run_drive_mirror_hidden.ps1").exists())

            # Test esplicito risoluzione launcher: 1) pythonw.exe presente, 2) fallback powershell_hidden zero-VBS
            py_dir_with_w = root / "py_with_w"
            py_dir_with_w.mkdir()
            (py_dir_with_w / "python.exe").write_bytes(b"")
            (py_dir_with_w / "pythonw.exe").write_bytes(b"")

            py_dir_no_w = root / "py_no_w"
            py_dir_no_w.mkdir()
            (py_dir_no_w / "python.exe").write_bytes(b"")

            with mock.patch.object(dms.os, "name", "nt"):
                l_pyw = dms.resolve_silent_launcher(
                    _ENGINE_ROOT, user_root, python_executable=str(py_dir_with_w / "python.exe")
                )
                self.assertTrue(l_pyw["supported"])
                self.assertEqual(l_pyw["launcher_type"], "pythonw")
                self.assertTrue(l_pyw["executable"].lower().endswith("pythonw.exe"))
                self.assertIsNone(l_pyw["vbs_path"])
                self.assertIsNone(l_pyw["ps1_path"])

                l_ps = dms.resolve_silent_launcher(
                    _ENGINE_ROOT, user_root, python_executable=str(py_dir_no_w / "python.exe")
                )
                self.assertTrue(l_ps["supported"])
                self.assertEqual(l_ps["launcher_type"], "powershell_hidden")
                self.assertIsNone(l_ps["vbs_path"])
                self.assertTrue(str(l_ps["ps1_path"]).endswith("run_drive_mirror_hidden.ps1"))
                self.assertIn("CreateNoWindow = $true", str(l_ps["ps1_content"]))
                self.assertIn("powershell", l_ps["task_run_command"].lower())
                self.assertNotIn("wscript", l_ps["task_run_command"].lower())
                self.assertNotIn(".vbs", l_ps["task_run_command"].lower())


if __name__ == "__main__":
    unittest.main()
