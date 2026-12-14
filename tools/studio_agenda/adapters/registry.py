#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/studio_agenda/adapters/registry.py
----------------------------------------
Registry degli adapter pluggabili per `studio_agenda`:
- `miodottore`: adapter CDP read-only su `pro.miodottore.it` + import export CSV/XLSX/ZIP
- `import_files`: importazione pura da file locali / cartella export
- `local_only`: modalità post-migrazione 100% locale nella Suite
- `mock`: fixture deterministiche realistiche per test E2E offline

Tutti gli override utente vivono in `<USER_ROOT>/config/studio_agenda_adapters/<adapter>.json`,
permettendo all'agente sul PC cliente di calibrare endpoint XHR e colonne CSV senza mai toccare `<ENGINE_ROOT>`.
"""

from __future__ import annotations

import abc
import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from tools import workspace_paths
from tools.studio_agenda.importers import import_paths_to_bundle


_ENGINE_ROOT = Path(__file__).resolve().parent.parent.parent.parent


class StudioAdapterError(RuntimeError):
    """Errore generico di un adapter studio_agenda."""


class StudioAuthRequiredError(StudioAdapterError):
    """Sollevata quando il portale web richiede login o 2FA in ChromeBackOffice."""

    def __init__(self, message: str, url: str = "") -> None:
        super().__init__(message)
        self.url = url


BUILTIN_ADAPTER_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "miodottore": {
        "adapter": "miodottore",
        "label": "MioDottore (Docplanner)",
        "portal_url": "https://pro.miodottore.it",
        "allowed_domains": ["miodottore.it", "docplanner.com", "docplanner.it"],
        "read_only": True,
        "default_duration_min": 30,
        "probe_paths": [],
        "capture_paths": [],
        "csv_column_aliases": {},
        "json_capture_rules": [],
        "user_cdp_script": "",
    },
    "import_files": {
        "adapter": "import_files",
        "label": "Importazione File (CSV/XLSX/ICS/ZIP)",
        "read_only": True,
        "default_duration_min": 30,
        "csv_column_aliases": {},
        "json_capture_rules": [],
    },
    "local_only": {
        "adapter": "local_only",
        "label": "Archivio Locale Suite (Post-Migrazione)",
        "read_only": False,
        "default_duration_min": 30,
    },
    "mock": {
        "adapter": "mock",
        "label": "Dataset Simulato Offline (Mock)",
        "read_only": True,
        "default_duration_min": 30,
    },
}


def get_adapter_override_path(adapter_name: str, user_root: Optional[Path | str] = None) -> Path:
    adapters_dir = workspace_paths.get_studio_agenda_adapters_dir(user_root=user_root)
    return adapters_dir / f"{adapter_name.strip().lower()}.json"


def load_adapter_config(adapter_name: str, user_root: Optional[Path | str] = None) -> Dict[str, Any]:
    name = (adapter_name or "miodottore").strip().lower()
    base = dict(BUILTIN_ADAPTER_DEFAULTS.get(name, BUILTIN_ADAPTER_DEFAULTS["import_files"]))
    base["adapter"] = name
    override_path = get_adapter_override_path(name, user_root=user_root)
    if override_path.is_file():
        try:
            raw = json.loads(override_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                base.update(raw)
                base["_override_path"] = str(override_path)
                base["_has_override"] = True
        except Exception:
            base["_has_override"] = False
    else:
        base["_has_override"] = False
    return base


def write_starter_adapter_override(
    adapter_name: str,
    user_root: Optional[Path | str] = None,
    overwrite: bool = False,
) -> Path:
    name = (adapter_name or "miodottore").strip().lower()
    target = get_adapter_override_path(name, user_root=user_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and not overwrite:
        return target
    starter = dict(BUILTIN_ADAPTER_DEFAULTS.get(name, BUILTIN_ADAPTER_DEFAULTS["miodottore"]))
    starter.setdefault("portal_url", "https://pro.miodottore.it")
    starter.setdefault("allowed_domains", ["miodottore.it", "docplanner.com", "docplanner.it"])
    starter.setdefault("probe_paths", [])
    starter.setdefault("capture_paths", [])
    starter.setdefault("csv_column_aliases", {})
    starter.setdefault("json_capture_rules", [])
    starter.setdefault("user_cdp_script", "")
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(starter, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return target


class StudioAdapter(abc.ABC):
    name: str = "base"

    @abc.abstractmethod
    def fetch_bundle(
        self,
        mode: str = "incremental",
        exports_dir: Optional[Path | str] = None,
        offline_parse_only: bool = False,
    ) -> Dict[str, Any]:
        """Restituisce un bundle canonico `{patients, appointments, clinical_records, attachments, billing_records}`."""


class MockStudioAdapter(StudioAdapter):
    """Dataset sintetico deterministico per collaudi E2E offline."""

    name = "mock"

    def __init__(self, user_root: Path) -> None:
        self.user_root = user_root

    def fetch_bundle(
        self,
        mode: str = "incremental",
        exports_dir: Optional[Path | str] = None,
        offline_parse_only: bool = False,
    ) -> Dict[str, Any]:
        today = date.today()
        d_past = (today - timedelta(days=10)).isoformat()
        d_today = today.isoformat()
        d_tom = (today + timedelta(days=1)).isoformat()
        d_next = (today + timedelta(days=5)).isoformat()
        d_next2 = (today + timedelta(days=12)).isoformat()

        att_dir = workspace_paths.get_studio_agenda_attachments_dir(user_root=self.user_root)
        att_dir.mkdir(parents=True, exist_ok=True)
        sample_pdf = att_dir / "referto_mock_rossi.pdf"
        if not sample_pdf.is_file():
            sample_pdf.write_bytes(b"%PDF-1.4\n% Mock Referto Studio Agenda\n%%EOF\n")

        return {
            "patients": [
                {
                    "external_id": "MD-P001",
                    "first_name": "Mario",
                    "last_name": "Rossi",
                    "full_name": "Mario Rossi",
                    "fiscal_code": "RSSMRA80A01H501U",
                    "birth_date": "1980-01-01",
                    "phone": "+393331112233",
                    "email": "mario.rossi@example.it",
                    "address": "Via Roma 10, Milano",
                    "consent_privacy": True,
                },
                {
                    "external_id": "MD-P002",
                    "first_name": "Giulia",
                    "last_name": "Bianchi",
                    "full_name": "Giulia Bianchi",
                    "fiscal_code": "BNCGLI85B42F205K",
                    "birth_date": "1985-02-02",
                    "phone": "+393334445566",
                    "email": "giulia.bianchi@example.it",
                    "address": "Corso Italia 25, Milano",
                    "consent_privacy": True,
                },
                {
                    "external_id": "MD-P003",
                    "first_name": "Luca",
                    "last_name": "Verdi",
                    "full_name": "Luca Verdi",
                    "fiscal_code": "VRDLUC75C15L219X",
                    "birth_date": "1975-03-15",
                    "phone": "+393337778899",
                    "email": "luca.verdi@example.it",
                    "consent_privacy": True,
                },
                {
                    "external_id": "MD-P004",
                    "first_name": "Elena",
                    "last_name": "Conti",
                    "full_name": "Elena Conti",
                    "fiscal_code": "CNTLNE90D50H501Z",
                    "birth_date": "1990-04-10",
                    "phone": "+393339990011",
                    "email": "elena.conti@example.it",
                    "consent_privacy": True,
                },
                {
                    "external_id": "MD-P005",
                    "first_name": "Paolo",
                    "last_name": "Ferri",
                    "full_name": "Paolo Ferri",
                    "fiscal_code": "FRRPLA72E20F205W",
                    "birth_date": "1972-05-20",
                    "phone": "+393332223344",
                    "email": "paolo.ferri@example.it",
                    "consent_privacy": False,
                },
            ],
            "appointments": [
                {
                    "external_id": "MD-A001",
                    "patient_external_id": "MD-P001",
                    "patient_name": "Mario Rossi",
                    "start_at": f"{d_past}T09:30:00",
                    "end_at": f"{d_past}T10:00:00",
                    "duration_min": 30,
                    "service_type": "Prima visita",
                    "location": "Studio Centrale",
                    "status": "completed",
                    "logistics_notes": "Portare esami precedenti",
                },
                {
                    "external_id": "MD-A002",
                    "patient_external_id": "MD-P002",
                    "patient_name": "Giulia Bianchi",
                    "start_at": f"{d_today}T10:00:00",
                    "end_at": f"{d_today}T10:45:00",
                    "duration_min": 45,
                    "service_type": "Controllo",
                    "location": "Studio Centrale",
                    "status": "confirmed",
                    "logistics_notes": "Citofono interno 4",
                },
                {
                    "external_id": "MD-A003",
                    "patient_external_id": "MD-P003",
                    "patient_name": "Luca Verdi",
                    "start_at": f"{d_today}T15:00:00",
                    "end_at": f"{d_today}T15:30:00",
                    "duration_min": 30,
                    "service_type": "Visita specialistica",
                    "location": "Studio Centrale",
                    "status": "booked",
                    "logistics_notes": "",
                },
                {
                    "external_id": "MD-A004",
                    "patient_external_id": "MD-P001",
                    "patient_name": "Mario Rossi",
                    "start_at": f"{d_tom}T11:00:00",
                    "end_at": f"{d_tom}T11:30:00",
                    "duration_min": 30,
                    "service_type": "Controllo post-terapia",
                    "location": "Studio Centrale",
                    "status": "booked",
                    "logistics_notes": "Confermato via telefono",
                },
                {
                    "external_id": "MD-A005",
                    "patient_external_id": "MD-P004",
                    "patient_name": "Elena Conti",
                    "start_at": f"{d_next}T09:00:00",
                    "end_at": f"{d_next}T09:30:00",
                    "duration_min": 30,
                    "service_type": "Prima visita",
                    "location": "Ambulatorio Nord",
                    "status": "booked",
                    "logistics_notes": "",
                },
                {
                    "external_id": "MD-A006",
                    "patient_external_id": "MD-P005",
                    "patient_name": "Paolo Ferri",
                    "start_at": f"{d_next2}T16:30:00",
                    "end_at": f"{d_next2}T17:00:00",
                    "duration_min": 30,
                    "service_type": "Controllo",
                    "location": "Studio Centrale",
                    "status": "cancelled",
                    "logistics_notes": "Rinviata dal paziente",
                },
                {
                    "external_id": "MD-A007",
                    "patient_external_id": "MD-P002",
                    "patient_name": "Giulia Bianchi",
                    "start_at": f"{d_next2}T17:30:00",
                    "end_at": f"{d_next2}T18:00:00",
                    "duration_min": 30,
                    "service_type": "Follow-up",
                    "location": "Studio Centrale",
                    "status": "booked",
                    "logistics_notes": "",
                },
            ],
            "clinical_records": [
                {
                    "external_id": "MD-C001",
                    "patient_external_id": "MD-P001",
                    "record_date": d_past,
                    "category": "diagnosis",
                    "title": "Diagnosi riservata iniziale",
                    "content": "DIAGNOSI_CONFIDENZIALE_NON_IN_GCAL: ipertensione lieve monitorata.",
                },
                {
                    "external_id": "MD-C002",
                    "patient_external_id": "MD-P002",
                    "record_date": d_today,
                    "category": "episode",
                    "title": "Diario clinico controllo",
                    "content": "ANAMNESI_RISERVATA: parametri stabili, proseguire terapia.",
                },
                {
                    "external_id": "MD-C003",
                    "patient_external_id": "MD-P003",
                    "record_date": d_today,
                    "category": "prescription",
                    "title": "Prescrizione integratori",
                    "content": "Vitamina D 1000 UI/die per 60 giorni.",
                },
            ],
            "attachments": [
                {
                    "external_id": "MD-ATT001",
                    "patient_external_id": "MD-P001",
                    "file_name": sample_pdf.name,
                    "local_path": str(sample_pdf.resolve()),
                    "mime_type": "application/pdf",
                }
            ],
            "billing_records": [
                {
                    "external_id": "MD-B001",
                    "patient_external_id": "MD-P001",
                    "doc_number": "FAT-2026-001",
                    "doc_date": d_past,
                    "description": "Prima visita specialistica",
                    "amount": 120.0,
                    "paid_amount": 120.0,
                    "status": "paid",
                },
                {
                    "external_id": "MD-B002",
                    "patient_external_id": "MD-P002",
                    "doc_number": "FAT-2026-002",
                    "doc_date": d_today,
                    "description": "Visita di controllo",
                    "amount": 80.0,
                    "paid_amount": 0.0,
                    "status": "unpaid",
                },
                {
                    "external_id": "MD-B003",
                    "patient_external_id": "MD-P003",
                    "doc_number": "FAT-2026-003",
                    "doc_date": d_today,
                    "description": "Visita specialistica",
                    "amount": 100.0,
                    "paid_amount": 50.0,
                    "status": "partial",
                },
            ],
        }


class ImportFilesAdapter(StudioAdapter):
    """Importa tutti i file presenti nella cartella export utente."""

    name = "import_files"

    def __init__(self, user_root: Path, adapter_config: Dict[str, Any]) -> None:
        self.user_root = user_root
        self.adapter_config = adapter_config

    def fetch_bundle(
        self,
        mode: str = "incremental",
        exports_dir: Optional[Path | str] = None,
        offline_parse_only: bool = False,
    ) -> Dict[str, Any]:
        exp_dir = Path(exports_dir).expanduser().resolve() if exports_dir else workspace_paths.get_studio_agenda_exports_dir(user_root=self.user_root)
        att_dir = workspace_paths.get_studio_agenda_attachments_dir(user_root=self.user_root)
        if not exp_dir.exists():
            return {"patients": [], "appointments": [], "clinical_records": [], "attachments": [], "billing_records": []}
        res = import_paths_to_bundle(
            [exp_dir],
            entity_hint="auto",
            adapter_config=self.adapter_config,
            attachments_dir=att_dir,
            copy_attachments=True,
        )
        return res["bundle"]


class LocalOnlyAdapter(StudioAdapter):
    """Modalità post-migrazione: l'archivio vive al 100% in locale nella Suite."""

    name = "local_only"

    def fetch_bundle(
        self,
        mode: str = "incremental",
        exports_dir: Optional[Path | str] = None,
        offline_parse_only: bool = False,
    ) -> Dict[str, Any]:
        return {"patients": [], "appointments": [], "clinical_records": [], "attachments": [], "billing_records": []}


class CdpReadOnlyAdapter(StudioAdapter):
    """Adapter READ-ONLY via ChromeBackOffice :9223 + configurazione data-driven in `<USER_ROOT>`."""

    def __init__(self, adapter_name: str, user_root: Path, adapter_config: Dict[str, Any]) -> None:
        self.name = adapter_name
        self.user_root = user_root
        self.adapter_config = adapter_config

    def _resolve_cdp_script(self) -> Path:
        custom = str(self.adapter_config.get("user_cdp_script") or "").strip()
        if custom:
            cand = Path(custom)
            if not cand.is_absolute():
                cand = (self.user_root / cand).resolve()
            else:
                cand = cand.resolve()
            # Sicurezza: lo script custom deve vivere strettamente dentro `<USER_ROOT>`
            if not str(cand).startswith(str(self.user_root.resolve())):
                raise StudioAdapterError(f"user_cdp_script fuori da <USER_ROOT>: {cand}")
            if not cand.is_file():
                raise StudioAdapterError(f"user_cdp_script non trovato: {cand}")
            return cand
        return Path(__file__).resolve().parent / "portal_cdp.cjs"

    def _run_chrome_helper(self, action: str, url: Optional[str] = None) -> None:
        chrome_tool = _ENGINE_ROOT / "tools" / "chrome_backoffice.py"
        if not chrome_tool.is_file():
            return
        cmd = [sys.executable, str(chrome_tool), action]
        if url:
            cmd.extend(["--url", url])
        sub_kwargs: Dict[str, Any] = (
            {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
            if sys.platform == "win32" and getattr(subprocess, "CREATE_NO_WINDOW", 0)
            else {}
        )
        subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=20, **sub_kwargs)

    def _invoke_cdp(self, mode: str, out_dir: Path, url_override: Optional[str] = None, wait_ms: int = 5000) -> Dict[str, Any]:
        out_dir.mkdir(parents=True, exist_ok=True)
        script_path = self._resolve_cdp_script()
        portal_url = url_override or str(self.adapter_config.get("portal_url") or "https://pro.miodottore.it")
        override_path = get_adapter_override_path(self.name, user_root=self.user_root)

        self._run_chrome_helper("start")
        try:
            node_exe = workspace_paths.resolve_node_exe("node") or "node"
            cmd = [
                node_exe,
                str(script_path),
                "--url",
                portal_url,
                "--out-dir",
                str(out_dir),
                "--mode",
                mode,
                "--wait-ms",
                str(wait_ms),
            ]
            if override_path.is_file():
                cmd.extend(["--adapter-config", str(override_path)])
            sub_kwargs: Dict[str, Any] = (
                {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
                if sys.platform == "win32" and getattr(subprocess, "CREATE_NO_WINDOW", 0)
                else {}
            )
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=max(30, int(wait_ms / 1000) + 35),
                **sub_kwargs,
            )
            stdout = (proc.stdout or "").strip()
            last_line = stdout.splitlines()[-1] if stdout else "{}"
            try:
                data = json.loads(last_line)
            except json.JSONDecodeError as exc:
                raise StudioAdapterError(f"Output CDP non valido: {stdout or proc.stderr}") from exc
            if data.get("needs_login"):
                raise StudioAuthRequiredError(
                    data.get("message") or "Accesso al portale richiesto in ChromeBackOffice.",
                    url=data.get("url") or portal_url,
                )
            if not data.get("ok"):
                raise StudioAdapterError(data.get("error") or proc.stderr or "Errore CDP sconosciuto")
            return data
        finally:
            self._run_chrome_helper("idle-stop")

    def probe(self, url_override: Optional[str] = None, wait_ms: int = 5000) -> Dict[str, Any]:
        exp_dir = workspace_paths.get_studio_agenda_exports_dir(user_root=self.user_root)
        return self._invoke_cdp("probe", out_dir=exp_dir, url_override=url_override, wait_ms=wait_ms)

    def fetch_bundle(
        self,
        mode: str = "incremental",
        exports_dir: Optional[Path | str] = None,
        offline_parse_only: bool = False,
    ) -> Dict[str, Any]:
        exp_dir = Path(exports_dir).expanduser().resolve() if exports_dir else workspace_paths.get_studio_agenda_exports_dir(user_root=self.user_root)
        att_dir = workspace_paths.get_studio_agenda_attachments_dir(user_root=self.user_root)
        if not offline_parse_only:
            self._invoke_cdp("capture", out_dir=exp_dir)
        if not exp_dir.exists():
            return {"patients": [], "appointments": [], "clinical_records": [], "attachments": [], "billing_records": []}
        res = import_paths_to_bundle(
            [exp_dir],
            entity_hint="auto",
            adapter_config=self.adapter_config,
            attachments_dir=att_dir,
            copy_attachments=True,
        )
        return res["bundle"]


def get_adapter(
    adapter_name: str,
    user_root: Path,
    adapter_config: Optional[Dict[str, Any]] = None,
) -> StudioAdapter:
    name = (adapter_name or "miodottore").strip().lower()
    cfg = adapter_config or load_adapter_config(name, user_root=user_root)
    if name == "mock":
        return MockStudioAdapter(user_root=user_root)
    if name == "import_files":
        return ImportFilesAdapter(user_root=user_root, adapter_config=cfg)
    if name == "local_only":
        return LocalOnlyAdapter()
    return CdpReadOnlyAdapter(adapter_name=name, user_root=user_root, adapter_config=cfg)
