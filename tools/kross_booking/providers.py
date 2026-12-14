#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/kross_booking/providers.py
--------------------------------
Provider intercambiabili 100% READ-ONLY per Kross Booking:
- `ApiV5ReadOnlyProvider`: client proprietario stdlib verso `https://apiapp.krossbooking.com/v5`
- `CdpFallbackProvider`: fallback Playwright CDP su `ChromeBackOffice :9223` + parser export CSV/JSON
- `MockKrossProvider`: fixture deterministiche realistiche per test E2E offline
"""

from __future__ import annotations

import abc
import csv
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from tools.workspace_paths import resolve_node_exe
except ImportError:
    from workspace_paths import resolve_node_exe  # type: ignore

_NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
_SUBPROCESS_KWARGS: Dict[str, Any] = {"creationflags": _NO_WINDOW_FLAGS} if _NO_WINDOW_FLAGS else {}


DEFAULT_V5_BASE_URL = "https://apiapp.krossbooking.com/v5"
DEFAULT_V5_APP_API_KEY = "apf6phf4eeb70da55fa972e3b7g403d4"
DEFAULT_TIMEOUT = 15

# Whitelist RIGIDA di soli endpoint di lettura / autenticazione (READ-ONLY by construction)
_ALLOWED_READ_PATHS = (
    "/auth/get-token",
    "/properties/get-list",
    "/app/dashboard-totals",
    "/app/dashboard-arrivals",
    "/app/dashboard-departures",
    "/app/dashboard-stays",
    "/app/dashboard-booked",
    "/app/search-reservation",
    "/app/get-reservation",
    "/app/get-params-for-reservation",
    "/app/get-room-for-reservation-params",
    "/app/get-guests",
    "/app/get-charges-payments-docs",
    "/app/get-contracts-for-reservation",
    "/app/preview-contract",
    "/app/get-checklists-for-reservation",
    "/app/get-checklist",
    "/app/get-planner",
)


class KrossProviderError(RuntimeError):
    """Errore generico del provider Kross Booking."""


class KrossAuthRequiredError(KrossProviderError):
    """Sollevata quando serve autenticazione iniziale o verifica 2FA/OTP."""

    def __init__(self, message: str, challenge: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.challenge = challenge or {}


@dataclass
class SyncBundle:
    properties: List[Dict[str, Any]] = field(default_factory=list)
    reservations: List[Dict[str, Any]] = field(default_factory=list)
    guests: List[Dict[str, Any]] = field(default_factory=list)
    charges_payments: List[Dict[str, Any]] = field(default_factory=list)
    checklists_contracts: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "properties": self.properties,
            "reservations": self.reservations,
            "guests": self.guests,
            "charges_payments": self.charges_payments,
            "checklists_contracts": self.checklists_contracts,
        }


class KrossProvider(abc.ABC):
    """Interfaccia astratta READ-ONLY per qualsiasi sorgente dati Kross Booking."""

    name: str = "base"

    @abc.abstractmethod
    def fetch_bundle(
        self,
        days_back: int = 30,
        days_forward: int = 90,
        mode: str = "incremental",
    ) -> Dict[str, Any]:
        """Recupera i dati normalizzati pronti per `db.upsert_sync_bundle`."""


def _is_allowed_read_path(path: str) -> bool:
    clean = path.split("?", 1)[0].strip()
    if not clean.startswith("/"):
        clean = "/" + clean
    return clean in _ALLOWED_READ_PATHS


class ApiV5ReadOnlyProvider(KrossProvider):
    """Client Python proprietario 100% READ-ONLY sul backend JSON `/v5` di Kross Booking."""

    name = "api_v5"

    def __init__(
        self,
        hotel_id: str,
        username: str = "",
        password: str = "",
        auth_token: str = "",
        device_id: str = "",
        api_key: str = "",
        base_url: str = DEFAULT_V5_BASE_URL,
        timeout: int = DEFAULT_TIMEOUT,
        lang: str = "it",
        on_token_refresh: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.hotel_id = str(hotel_id or "").strip()
        self.username = str(username or "").strip()
        self.password = str(password or "")
        self.auth_token = str(auth_token or "").strip()
        self.device_id = str(device_id or "backoffice-suite-device").strip()
        self.api_key = str(api_key or DEFAULT_V5_APP_API_KEY).strip()
        self.base_url = str(base_url or DEFAULT_V5_BASE_URL).rstrip("/")
        self.timeout = int(timeout or DEFAULT_TIMEOUT)
        self.lang = str(lang or "it")
        self.on_token_refresh = on_token_refresh

    def _post_read(
        self,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        *,
        use_auth: bool = True,
        retry_on_401: bool = True,
    ) -> Dict[str, Any]:
        if not _is_allowed_read_path(path):
            raise PermissionError(
                f"BLOCCO READ-ONLY Kross Booking: endpoint '{path}' non consentito nella whitelist di sola lettura."
            )

        url = f"{self.base_url}{path if path.startswith('/') else '/' + path}"
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "BackOfficeSuite-KrossReadOnly/1.0",
        }
        if use_auth and self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"

        data_bytes = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass

            if exc.code == 401 and use_auth and retry_on_401 and self.username and self.password:
                auth_res = self.authenticate()
                if auth_res.get("needs_2fa"):
                    raise KrossAuthRequiredError(
                        "Sessione scaduta: richiesta verifica 2FA/OTP su Kross Booking.",
                        challenge=auth_res,
                    ) from exc
                return self._post_read(path, body, use_auth=True, retry_on_401=False)

            raise KrossProviderError(
                f"Errore HTTP {exc.code} su {path}: {err_body[:300]}"
            ) from exc
        except urllib.error.URLError as exc:
            raise KrossProviderError(f"Errore di rete verso Kross Booking ({path}): {exc}") from exc
        except json.JSONDecodeError as exc:
            raise KrossProviderError(f"Risposta JSON non valida da Kross Booking ({path}): {exc}") from exc

    def authenticate(
        self,
        *,
        otp: Optional[str] = None,
        id_otp: Optional[str] = None,
        otp_gen_code: Optional[str] = None,
        otp_channel: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Esegue login `/auth/get-token` gestendo eventuale challenge 2FA (email/WhatsApp)."""
        if not self.hotel_id or not self.username:
            raise KrossAuthRequiredError("Credenziali mancanti: specifica hotel_id e username.")
        if not self.password and not (otp or id_otp or otp_gen_code):
            raise KrossAuthRequiredError("Password mancante per il login Kross Booking.")

        body: Dict[str, Any] = {
            "hotel_id": self.hotel_id,
            "username": self.username,
            "api_key": self.api_key,
            "with_priv": True,
            "app": "krossapp",
            "device_id": self.device_id,
            "deviceName": "BackOffice Suite",
            "deviceSystem": "Windows",
            "type": "FCM",
        }
        if self.password:
            body["password"] = self.password
        if otp:
            body["otp"] = str(otp).strip()
        if id_otp:
            body["id_otp"] = str(id_otp).strip()
        if otp_gen_code:
            body["otp_gen_code"] = str(otp_gen_code).strip()
        if otp_channel:
            body["2fa_type"] = str(otp_channel).strip()

        payload = self._post_read("/auth/get-token", body, use_auth=False, retry_on_401=False)
        token = str(payload.get("auth_token") or "").strip()
        if token:
            self.auth_token = token
            if self.on_token_refresh:
                try:
                    self.on_token_refresh(token)
                except Exception:
                    pass
            return {"ok": True, "needs_2fa": False, "auth_token": token}

        # Rilevamento challenge 2FA/OTP
        lower_keys = {k.lower() for k in payload.keys()}
        if any(k in lower_keys for k in ("id_otp", "otp", "otp_channels", "2fa", "two_factor", "otp_gen_code")):
            return {
                "ok": False,
                "needs_2fa": True,
                "id_otp": payload.get("id_otp"),
                "channels": payload.get("otp_channels") or payload.get("channels") or ["email", "whatsapp"],
                "message": payload.get("message") or "Verifica 2FA richiesta (inserisci codice ricevuto via email o WhatsApp).",
            }

        raise KrossAuthRequiredError(
            str(payload.get("message") or payload.get("error") or "Login Kross Booking non riuscito.")
        )

    def fetch_bundle(
        self,
        days_back: int = 30,
        days_forward: int = 90,
        mode: str = "incremental",
    ) -> Dict[str, Any]:
        if not self.auth_token:
            auth_res = self.authenticate()
            if auth_res.get("needs_2fa"):
                raise KrossAuthRequiredError(
                    "Autenticazione 2FA richiesta prima del sync.",
                    challenge=auth_res,
                )

        today = date.today()
        d_from = (today - timedelta(days=max(1, int(days_back)))).isoformat()
        d_to = (today + timedelta(days=max(1, int(days_forward)))).isoformat()

        bundle = SyncBundle()

        # 1. Proprietà / unità
        props_resp = self._post_read("/properties/get-list", {"with_app_flags": True})
        props_data = props_resp.get("data", props_resp)
        raw_props = props_data.get("properties") if isinstance(props_data, dict) else props_data
        if not isinstance(raw_props, list):
            raw_props = []

        prop_ids: List[int] = []
        for p in raw_props:
            if not isinstance(p, dict):
                continue
            pid = int(p.get("id_property") or p.get("id") or 0)
            if pid <= 0:
                continue
            prop_ids.append(pid)
            bundle.properties.append(
                {
                    "id_property": pid,
                    "code": str(p.get("code") or p.get("cod_property") or f"P{pid}"),
                    "name": str(p.get("name") or p.get("name_property") or f"Struttura {pid}"),
                    "unit_type": str(p.get("type") or p.get("property_type") or ""),
                    "address": str(p.get("address") or ""),
                    "owner_name": str(p.get("owner_name") or ""),
                    "active": bool(p.get("active", True)),
                    "raw_json": p,
                }
            )

        # 2. Ricerca prenotazioni nell'intervallo
        search_resp = self._post_read(
            "/app/search-reservation",
            {
                "date_from": d_from,
                "date_to": d_to,
                "lang": self.lang,
            },
        )
        s_data = search_resp.get("data", search_resp)
        raw_res_list = s_data.get("reservations") if isinstance(s_data, dict) else s_data
        if not isinstance(raw_res_list, list):
            raw_res_list = []

        for r in raw_res_list:
            if not isinstance(r, dict):
                continue
            rid = int(r.get("id_reservation") or r.get("id") or 0)
            if rid <= 0:
                continue
            pid = int(r.get("id_property") or (prop_ids[0] if prop_ids else 0))

            # Dettaglio prenotazione se mancano campi chiave
            detail = r
            if mode == "full" or not r.get("guest_name"):
                try:
                    det_resp = self._post_read(
                        "/app/get-reservation",
                        {"id_reservation": rid, "lang": self.lang},
                    )
                    det_obj = det_resp.get("data", {}).get("reservation")
                    if isinstance(det_obj, dict) and det_obj:
                        detail = {**r, **det_obj}
                except KrossProviderError:
                    pass

            arrival = str(detail.get("arrival") or detail.get("date_from") or "")[:10]
            departure = str(detail.get("departure") or detail.get("date_to") or "")[:10]
            nights = int(detail.get("nights") or 0)
            if not nights and arrival and departure:
                try:
                    nights = max(0, (date.fromisoformat(departure) - date.fromisoformat(arrival)).days)
                except ValueError:
                    nights = 0

            guest_name = str(
                detail.get("guest_name")
                or detail.get("label")
                or f"{detail.get('name', '')} {detail.get('surname', '')}".strip()
            )
            total_amt = float(detail.get("charge_total_amount") or detail.get("total_amount") or 0.0)
            paid_amt = float(detail.get("payment_total_amount") or detail.get("paid_amount") or 0.0)
            city_tax = float(detail.get("city_tax_amount") or detail.get("city_tax") or 0.0)

            bundle.reservations.append(
                {
                    "id_reservation": rid,
                    "id_property": pid or None,
                    "cod_reservation": str(detail.get("cod_reservation") or f"KR-{rid}"),
                    "ota_id": str(detail.get("ota_id") or detail.get("cod_ota") or ""),
                    "channel": str(detail.get("cod_channel") or detail.get("channel") or "Diretta"),
                    "status": str(detail.get("cod_reservation_status") or detail.get("status") or "CONF"),
                    "arrival": arrival,
                    "departure": departure,
                    "nights": nights,
                    "adults": int(detail.get("qt_adults") or detail.get("adults") or 0),
                    "children": int(detail.get("qt_children") or detail.get("children") or 0),
                    "guest_name": guest_name,
                    "guest_email": str(detail.get("email") or detail.get("guest_email") or ""),
                    "guest_phone": str(detail.get("phone") or detail.get("guest_phone") or ""),
                    "room_label": str(detail.get("room_label") or detail.get("name_room") or ""),
                    "total_amount": total_amt,
                    "paid_amount": paid_amt,
                    "balance_due": round(max(0.0, total_amt - paid_amt), 2),
                    "city_tax": city_tax,
                    "currency": str(detail.get("currency") or "EUR"),
                    "notes": str(detail.get("note") or detail.get("notes") or ""),
                    "updated_at": str(detail.get("last_update") or ""),
                    "raw_json": detail,
                }
            )

            # 3. Ospiti, addebiti/pagamenti, checklist e contratti (best-effort)
            if pid > 0:
                try:
                    cp_resp = self._post_read(
                        "/app/get-charges-payments-docs",
                        {"id_property": pid, "id_reservation": rid, "lang": self.lang},
                    )
                    cp_data = cp_resp.get("data", {}) if isinstance(cp_resp, dict) else {}
                    for kind_key, etype in (("charges", "charge"), ("payments", "payment"), ("documents", "document")):
                        for idx, item in enumerate(cp_data.get(kind_key) or []):
                            if not isinstance(item, dict):
                                continue
                            eid = str(item.get("id") or f"{rid}_{etype}_{idx}")
                            bundle.charges_payments.append(
                                {
                                    "id_entry": f"{etype}:{eid}",
                                    "id_reservation": rid,
                                    "id_property": pid,
                                    "entry_type": etype,
                                    "category": str(item.get("category") or item.get("type") or etype),
                                    "description": str(item.get("description") or item.get("name") or ""),
                                    "amount": float(item.get("amount") or item.get("total") or 0.0),
                                    "currency": str(item.get("currency") or "EUR"),
                                    "payment_method": str(item.get("payment_method") or item.get("method") or ""),
                                    "entry_date": str(item.get("date") or item.get("entry_date") or arrival)[:10],
                                    "doc_number": str(item.get("doc_number") or item.get("number") or ""),
                                    "status": str(item.get("status") or ""),
                                    "raw_json": item,
                                }
                            )
                except KrossProviderError:
                    pass

                try:
                    g_resp = self._post_read("/app/get-guests", {"id_reservation": rid, "lang": self.lang})
                    g_data = g_resp.get("data", {}) if isinstance(g_resp, dict) else {}
                    g_list = g_data.get("guests") if isinstance(g_data, dict) else g_data
                    for idx, g in enumerate(g_list or []):
                        if not isinstance(g, dict):
                            continue
                        gid = str(g.get("id_guest") or g.get("id") or f"{rid}_g_{idx}")
                        bundle.guests.append(
                            {
                                "id_guest": gid,
                                "id_reservation": rid,
                                "full_name": str(
                                    g.get("full_name") or f"{g.get('name', '')} {g.get('surname', '')}".strip()
                                ),
                                "email": str(g.get("email") or ""),
                                "phone": str(g.get("phone") or ""),
                                "nationality": str(g.get("nationality") or ""),
                                "document_type": str(g.get("document_type") or ""),
                                "document_number": str(g.get("document_number") or ""),
                                "checkin_status": str(g.get("checkin_status") or ""),
                                "raw_json": g,
                            }
                        )
                except KrossProviderError:
                    pass

                try:
                    cl_resp = self._post_read("/app/get-checklists-for-reservation", {"id_reservation": rid})
                    for idx, cl in enumerate(cl_resp.get("data") or []):
                        if not isinstance(cl, dict):
                            continue
                        cid = str(cl.get("id_checklist") or cl.get("id") or f"{rid}_cl_{idx}")
                        bundle.checklists_contracts.append(
                            {
                                "id_item": f"checklist:{cid}",
                                "id_reservation": rid,
                                "id_property": pid,
                                "item_type": "checklist",
                                "title": str(cl.get("title") or cl.get("name") or "Checklist"),
                                "status": str(cl.get("status") or "pending"),
                                "completed_at": str(cl.get("completed_at") or ""),
                                "summary_text": str(cl.get("summary") or ""),
                                "raw_json": cl,
                            }
                        )
                except KrossProviderError:
                    pass

        return bundle.to_dict()


class CdpFallbackProvider(KrossProvider):
    """
    Fallback READ-ONLY tramite `ChromeBackOffice :9223` (R14 + REM-003)
    e parser automatico di export CSV/JSON depositati in `<USER_ROOT>/runtime/kross_exports/`.
    """

    name = "cdp_fallback"

    def __init__(
        self,
        exports_dir: Path | str,
        portal_url: str = "https://app.krossbooking.com",
        engine_root: Optional[Path] = None,
        offline_parse_only: bool = False,
    ) -> None:
        self.exports_dir = Path(exports_dir).expanduser().resolve()
        self.portal_url = str(portal_url or "https://app.krossbooking.com")
        self.engine_root = engine_root or Path(__file__).resolve().parent.parent.parent
        self.offline_parse_only = bool(offline_parse_only)

    @staticmethod
    def parse_exports_dir(exports_dir: Path | str) -> Dict[str, Any]:
        """Converte eventuali CSV/JSON esportati da Kross Booking in `SyncBundle`."""
        base = Path(exports_dir).expanduser().resolve()
        bundle = SyncBundle()
        if not base.is_dir():
            return bundle.to_dict()

        seen_props: Dict[str, int] = {}
        next_pid = 1000
        next_rid = 900000

        # 1. File JSON catturati via CDP
        for jf in sorted(base.glob("*.json")):
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(data, dict):
                for key in ("properties", "reservations", "guests", "charges_payments", "checklists_contracts"):
                    if isinstance(data.get(key), list):
                        getattr(bundle, key).extend(data[key])

        # 2. File CSV esportati (prenotazioni / prima nota)
        for cf in sorted(base.glob("*.csv")):
            try:
                raw_text = cf.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                raw_text = cf.read_text(encoding="cp1252", errors="replace")
            if not raw_text.strip():
                continue
            delimiter = ";" if raw_text.splitlines()[0].count(";") >= raw_text.splitlines()[0].count(",") else ","
            reader = csv.DictReader(raw_text.splitlines(), delimiter=delimiter)
            for row in reader:
                norm = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
                prop_name = (
                    norm.get("property")
                    or norm.get("struttura")
                    or norm.get("appartamento")
                    or norm.get("unit")
                    or "Struttura Kross"
                )
                if prop_name not in seen_props:
                    next_pid += 1
                    seen_props[prop_name] = next_pid
                    bundle.properties.append(
                        {
                            "id_property": next_pid,
                            "code": f"CSV-{next_pid}",
                            "name": prop_name,
                            "unit_type": "Appartamento",
                            "address": "",
                            "owner_name": norm.get("proprietario") or norm.get("owner") or "",
                            "active": True,
                            "raw_json": {"source": cf.name},
                        }
                    )
                pid = seen_props[prop_name]
                raw_id = norm.get("id_reservation") or norm.get("id") or ""
                rid = int(raw_id) if raw_id.isdigit() else (next_rid := next_rid + 1)
                arrival = (norm.get("arrival") or norm.get("arrivo") or norm.get("check-in") or "")[:10]
                departure = (norm.get("departure") or norm.get("partenza") or norm.get("check-out") or "")[:10]
                total_amt = float((norm.get("total_amount") or norm.get("totale") or norm.get("importo") or "0").replace(",", ".") or 0)
                paid_amt = float((norm.get("paid_amount") or norm.get("incassato") or norm.get("pagato") or "0").replace(",", ".") or 0)
                bundle.reservations.append(
                    {
                        "id_reservation": rid,
                        "id_property": pid,
                        "cod_reservation": norm.get("cod_reservation") or norm.get("codice") or f"CSV-{rid}",
                        "ota_id": norm.get("ota_id") or norm.get("codice_ota") or "",
                        "channel": norm.get("channel") or norm.get("canale") or "CSV",
                        "status": norm.get("status") or norm.get("stato") or "CONF",
                        "arrival": arrival,
                        "departure": departure,
                        "nights": int(norm.get("nights") or norm.get("notti") or 0),
                        "adults": int(norm.get("adults") or norm.get("adulti") or 0),
                        "children": int(norm.get("children") or norm.get("bambini") or 0),
                        "guest_name": norm.get("guest_name") or norm.get("ospite") or norm.get("cliente") or "",
                        "guest_email": norm.get("guest_email") or norm.get("email") or "",
                        "guest_phone": norm.get("guest_phone") or norm.get("telefono") or "",
                        "room_label": norm.get("room_label") or norm.get("camera") or prop_name,
                        "total_amount": total_amt,
                        "paid_amount": paid_amt,
                        "balance_due": round(max(0.0, total_amt - paid_amt), 2),
                        "city_tax": float((norm.get("city_tax") or norm.get("imposta_soggiorno") or "0").replace(",", ".") or 0),
                        "currency": norm.get("currency") or "EUR",
                        "notes": norm.get("notes") or norm.get("note") or "",
                        "raw_json": row,
                    }
                )

        return bundle.to_dict()

    def fetch_bundle(
        self,
        days_back: int = 30,
        days_forward: int = 90,
        mode: str = "incremental",
    ) -> Dict[str, Any]:
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        if not self.offline_parse_only:
            chrome_tool = self.engine_root / "tools" / "chrome_backoffice.py"
            cdp_script = Path(__file__).resolve().parent / "kross_cdp.cjs"
            try:
                if chrome_tool.is_file():
                    subprocess.run(
                        [sys.executable, str(chrome_tool), "start", "--hidden", "--url", self.portal_url],
                        check=False,
                        capture_output=True,
                        text=True,
                        timeout=20,
                        **_SUBPROCESS_KWARGS,
                    )
                if cdp_script.is_file():
                    node_exe = resolve_node_exe("node") or "node"
                    res = subprocess.run(
                        [
                            node_exe,
                            str(cdp_script),
                            "--url",
                            self.portal_url,
                            "--out-dir",
                            str(self.exports_dir),
                        ],
                        check=False,
                        capture_output=True,
                        text=True,
                        timeout=45,
                        **_SUBPROCESS_KWARGS,
                    )
                    if res.stdout.strip():
                        try:
                            out_obj = json.loads(res.stdout.strip().splitlines()[-1])
                            if out_obj.get("needs_login"):
                                raise KrossAuthRequiredError(
                                    "Accesso al portale Kross Booking richiesto: esegui `auth-setup --provider cdp_fallback --login-browser`."
                                )
                        except json.JSONDecodeError:
                            pass
            finally:
                if chrome_tool.is_file():
                    subprocess.run(
                        [sys.executable, str(chrome_tool), "idle-stop", "--minutes", "10"],
                        check=False,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
        return self.parse_exports_dir(self.exports_dir)


class MockKrossProvider(KrossProvider):
    """Provider deterministico con dati realistici (date relative a oggi) per test E2E."""

    name = "mock"

    def fetch_bundle(
        self,
        days_back: int = 30,
        days_forward: int = 90,
        mode: str = "incremental",
    ) -> Dict[str, Any]:
        today = date.today()
        d = lambda offset: (today + timedelta(days=offset)).isoformat()

        properties = [
            {
                "id_property": 101,
                "code": "LAG-01",
                "name": "Appartamento Laguna",
                "unit_type": "Bilocale",
                "address": "Via Garibaldi 14, Venezia",
                "owner_name": "Eredi Bianchi",
                "active": True,
            },
            {
                "id_property": 102,
                "code": "SMK-02",
                "name": "Attico San Marco",
                "unit_type": "Trilocale",
                "address": "Calle Larga 22, Venezia",
                "owner_name": "Famiglia Moretti",
                "active": True,
            },
            {
                "id_property": 103,
                "code": "GRD-03",
                "name": "Suite Giardino",
                "unit_type": "Monolocale",
                "address": "Riviera del Brenta 8, Mira",
                "owner_name": "Eredi Bianchi",
                "active": True,
            },
        ]

        reservations = [
            {
                "id_reservation": 5001,
                "id_property": 101,
                "cod_reservation": "KR-2026-5001",
                "ota_id": "BDC-9981201",
                "channel": "Booking.com",
                "status": "CONF",
                "arrival": d(0),
                "departure": d(3),
                "nights": 3,
                "adults": 2,
                "children": 0,
                "guest_name": "Lukas Weber",
                "guest_email": "lukas.weber@example.de",
                "guest_phone": "+49 170 5550101",
                "room_label": "Laguna Vista Canale",
                "total_amount": 480.0,
                "paid_amount": 480.0,
                "balance_due": 0.0,
                "city_tax": 18.0,
                "currency": "EUR",
                "notes": "Arrivo previsto ore 15:30, richiesta culla",
            },
            {
                "id_reservation": 5002,
                "id_property": 102,
                "cod_reservation": "KR-2026-5002",
                "ota_id": "ABB-HM4419X",
                "channel": "Airbnb",
                "status": "CONF",
                "arrival": d(-3),
                "departure": d(0),
                "nights": 3,
                "adults": 4,
                "children": 1,
                "guest_name": "Claire Moreau",
                "guest_email": "claire.moreau@example.fr",
                "guest_phone": "+33 6 12345678",
                "room_label": "Attico Terrazza",
                "total_amount": 720.0,
                "paid_amount": 520.0,
                "balance_due": 200.0,
                "city_tax": 36.0,
                "currency": "EUR",
                "notes": "Saldo pulizie + tassa soggiorno al check-out",
            },
            {
                "id_reservation": 5003,
                "id_property": 103,
                "cod_reservation": "KR-2026-5003",
                "ota_id": "",
                "channel": "Diretta",
                "status": "CONF",
                "arrival": d(1),
                "departure": d(5),
                "nights": 4,
                "adults": 2,
                "children": 0,
                "guest_name": "Giulia Ferretti",
                "guest_email": "giulia.ferretti@example.it",
                "guest_phone": "+39 347 8899001",
                "room_label": "Suite Giardino",
                "total_amount": 560.0,
                "paid_amount": 200.0,
                "balance_due": 360.0,
                "city_tax": 24.0,
                "currency": "EUR",
                "notes": "Cliente abituale, fattura richiesta a P.IVA",
            },
            {
                "id_reservation": 5004,
                "id_property": 101,
                "cod_reservation": "KR-2026-5004",
                "ota_id": "BDC-9984410",
                "channel": "Booking.com",
                "status": "CONF",
                "arrival": d(-10),
                "departure": d(-6),
                "nights": 4,
                "adults": 2,
                "children": 1,
                "guest_name": "Marco De Santis",
                "guest_email": "m.desantis@example.it",
                "guest_phone": "+39 333 4455667",
                "room_label": "Laguna Vista Canale",
                "total_amount": 600.0,
                "paid_amount": 600.0,
                "balance_due": 0.0,
                "city_tax": 24.0,
                "currency": "EUR",
                "notes": "Soggiorno completato",
            },
            {
                "id_reservation": 5005,
                "id_property": 102,
                "cod_reservation": "KR-2026-5005",
                "ota_id": "ABB-HM9921Z",
                "channel": "Airbnb",
                "status": "CONF",
                "arrival": d(0),
                "departure": d(2),
                "nights": 2,
                "adults": 2,
                "children": 0,
                "guest_name": "Sarah Jenkins",
                "guest_email": "sarah.jenkins@example.co.uk",
                "guest_phone": "+44 7700 900123",
                "room_label": "Attico Terrazza",
                "total_amount": 500.0,
                "paid_amount": 500.0,
                "balance_due": 0.0,
                "city_tax": 12.0,
                "currency": "EUR",
                "notes": "Check-in autonomo con tastierino",
            },
            {
                "id_reservation": 5006,
                "id_property": 103,
                "cod_reservation": "KR-2026-5006",
                "ota_id": "BDC-9990001",
                "channel": "Booking.com",
                "status": "CANC",
                "arrival": d(2),
                "departure": d(4),
                "nights": 2,
                "adults": 2,
                "children": 0,
                "guest_name": "Paolo Conti",
                "guest_email": "paolo.conti@example.it",
                "guest_phone": "+39 320 1112233",
                "room_label": "Suite Giardino",
                "total_amount": 280.0,
                "paid_amount": 0.0,
                "balance_due": 0.0,
                "city_tax": 0.0,
                "currency": "EUR",
                "notes": "Cancellata gratuitamente entro termini",
            },
        ]

        guests = [
            {
                "id_guest": "G-5001-1",
                "id_reservation": 5001,
                "full_name": "Lukas Weber",
                "email": "lukas.weber@example.de",
                "phone": "+49 170 5550101",
                "nationality": "DE",
                "document_type": "Passaporto",
                "document_number": "C01X00T47",
                "checkin_status": "online_completed",
            },
            {
                "id_guest": "G-5002-1",
                "id_reservation": 5002,
                "full_name": "Claire Moreau",
                "email": "claire.moreau@example.fr",
                "phone": "+33 6 12345678",
                "nationality": "FR",
                "document_type": "Carta Identità",
                "document_number": "FR998122",
                "checkin_status": "checked_in",
            },
            {
                "id_guest": "G-5003-1",
                "id_reservation": 5003,
                "full_name": "Giulia Ferretti",
                "email": "giulia.ferretti@example.it",
                "phone": "+39 347 8899001",
                "nationality": "IT",
                "document_type": "Carta Identità",
                "document_number": "CA12345AA",
                "checkin_status": "pending",
            },
        ]

        charges_payments = [
            {
                "id_entry": "charge:5001-1",
                "id_reservation": 5001,
                "id_property": 101,
                "entry_type": "charge",
                "category": "Soggiorno",
                "description": "Soggiorno 3 notti Appartamento Laguna",
                "amount": 480.0,
                "currency": "EUR",
                "payment_method": "Booking Virtual Card",
                "entry_date": d(0),
                "doc_number": "RIC-2026-101",
                "status": "paid",
            },
            {
                "id_entry": "charge:5002-1",
                "id_reservation": 5002,
                "id_property": 102,
                "entry_type": "charge",
                "category": "Pulizie & Extra",
                "description": "Saldo pulizie finali + imposta di soggiorno",
                "amount": 200.0,
                "currency": "EUR",
                "payment_method": "POS",
                "entry_date": d(0),
                "doc_number": "",
                "status": "unpaid",
            },
            {
                "id_entry": "payment:5003-1",
                "id_reservation": 5003,
                "id_property": 103,
                "entry_type": "payment",
                "category": "Caparra",
                "description": "Caparra confirmatoria bonifico",
                "amount": 200.0,
                "currency": "EUR",
                "payment_method": "Bonifico",
                "entry_date": d(-5),
                "doc_number": "BON-2026-09",
                "status": "paid",
            },
            {
                "id_entry": "charge:5003-2",
                "id_reservation": 5003,
                "id_property": 103,
                "entry_type": "charge",
                "category": "Saldo Soggiorno",
                "description": "Saldo soggiorno Suite Giardino",
                "amount": 360.0,
                "currency": "EUR",
                "payment_method": "Bonifico",
                "entry_date": d(1),
                "doc_number": "",
                "status": "unpaid",
            },
        ]

        checklists_contracts = [
            {
                "id_item": "checklist:5001-clean",
                "id_reservation": 5001,
                "id_property": 101,
                "item_type": "checklist",
                "title": "Preparazione appartamento + culla",
                "status": "completed",
                "completed_at": d(0),
                "summary_text": "Pulizia completata e culla posizionata",
            },
            {
                "id_item": "checklist:5002-clean",
                "id_reservation": 5002,
                "id_property": 102,
                "item_type": "checklist",
                "title": "Pulizia cambio ospite Attico San Marco",
                "status": "pending",
                "completed_at": "",
                "summary_text": "Cambio rapido tra partenza ore 10:30 e arrivo ore 15:00",
            },
            {
                "id_item": "contract:5003-loc",
                "id_reservation": 5003,
                "id_property": 103,
                "item_type": "contract",
                "title": "Contratto locazione turistica breve",
                "status": "pending",
                "completed_at": "",
                "summary_text": "In attesa di firma ospite prima del check-in",
            },
        ]

        return SyncBundle(
            properties=properties,
            reservations=reservations,
            guests=guests,
            charges_payments=charges_payments,
            checklists_contracts=checklists_contracts,
        ).to_dict()


def get_provider(
    provider_name: str,
    *,
    config: Optional[Dict[str, Any]] = None,
    secrets: Optional[Dict[str, str]] = None,
    exports_dir: Optional[Path] = None,
    on_token_refresh: Optional[Callable[[str], None]] = None,
    offline_parse_only: bool = False,
) -> KrossProvider:
    """Factory per i provider Kross Booking READ-ONLY."""
    name = str(provider_name or "api_v5").strip().lower()
    cfg = config or {}
    sec = secrets or {}

    if name == "mock":
        return MockKrossProvider()

    if name == "api_v5":
        return ApiV5ReadOnlyProvider(
            hotel_id=sec.get("KROSS_HOTEL_ID", ""),
            username=sec.get("KROSS_USERNAME", ""),
            password=sec.get("KROSS_PASSWORD", ""),
            auth_token=sec.get("KROSS_AUTH_TOKEN", ""),
            device_id=sec.get("KROSS_DEVICE_ID", ""),
            api_key=sec.get("KROSS_API_KEY", ""),
            base_url=str(cfg.get("base_url") or DEFAULT_V5_BASE_URL),
            on_token_refresh=on_token_refresh,
        )

    if name == "cdp_fallback":
        return CdpFallbackProvider(
            exports_dir=exports_dir or Path.cwd(),
            portal_url=str(cfg.get("portal_url") or "https://app.krossbooking.com"),
            offline_parse_only=offline_parse_only,
        )

    raise KrossProviderError(
        f"Provider Kross Booking non supportato: '{provider_name}'. Valori ammessi: api_v5, cdp_fallback, mock."
    )
