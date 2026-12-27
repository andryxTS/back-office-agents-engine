#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gcloud_sync_engine.py - Motore Python Google Cloud Sync per Google Docs & Google Sheets
Integrato nella Unified Back-Office Suite (:3016)

Funzionalità principali:
- Graceful Degradation: se su un PC cliente mancano token Google (token.json) o librerie
  (google-api-python-client, google-auth, beautifulsoup4), NON blocca l'avvio di :3016
  e restituisce JSON puliti {"ok": false, "error": "..."} solo quando viene chiamato un endpoint Cloud.
- Multi-Token Resilient OAuth2 Loader (supporta plugin_data/gdocs, plugin_data/gsheets,
  plugin_data/gcalendar e token.json locale senza mai mischiare gli scope).
- Google Docs (gdoc):
  * pull_gdoc(doc_id): HTML ad alta fedeltà via Drive API v3 + metadati Docs API v1.
  * push_gdoc(doc_id, html_content, title=None): Blocco Salvavita (< 10 char) + update in-place.
- Google Sheets (gsheet):
  * pull_gsheet(sheet_id): fogli, valori, formule, stili e larghezze colonne via Sheets API v4.
  * push_gsheet(sheet_id, payload): Blocco Salvavita + batchUpdate USER_ENTERED + stili.
- Creazione e Discovery:
  * create_gdoc(title), create_gsheet(title), list_cloud_files(), check_metadata(file_id).
"""

import os
import io
import re
import sys
import json
import time
import random
import hashlib
import argparse
from typing import Optional, Dict, Any, List, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

_IMPORT_ERROR: Optional[str] = None
try:
    from bs4 import BeautifulSoup
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseUpload
    from googleapiclient.errors import HttpError
except ImportError as _imp_err:
    _IMPORT_ERROR = str(_imp_err)
    BeautifulSoup = None  # type: ignore
    Credentials = None  # type: ignore
    Request = None  # type: ignore
    build = None  # type: ignore
    MediaIoBaseUpload = None  # type: ignore

    class HttpError(Exception):  # type: ignore
        pass

SUITE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.abspath(os.path.join(SUITE_DIR, ".."))
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)
from tools.workspace_paths import get_oauth_dir as _get_oauth_dir

OAUTH_DIR = str(_get_oauth_dir())
CONFIG_PATH = os.path.join(SUITE_DIR, "cloud_config.json")

DEFAULT_DOC_ID = ""
DEFAULT_SHEET_ID = ""

# Percorsi Token OAuth2 isolati per servizio (fuori dall'Engine)
PLUGIN_DATA_DIR = os.path.expanduser(r"~\.gemini\antigravity\plugin_data")
TOKEN_CANDIDATES = {
    "docs": [
        os.path.join(PLUGIN_DATA_DIR, "gdocs", "token.json"),
        os.path.join(OAUTH_DIR, "token.json"),
    ],
    "sheets": [
        os.path.join(PLUGIN_DATA_DIR, "gsheets", "token.json"),
        os.path.join(OAUTH_DIR, "sheets_token.json"),
        os.path.join(OAUTH_DIR, "token.json"),
    ],
    "drive": [
        os.path.join(PLUGIN_DATA_DIR, "gdocs", "token.json"),
        os.path.join(OAUTH_DIR, "token.json"),
        os.path.join(PLUGIN_DATA_DIR, "gsheets", "token.json"),
        os.path.join(PLUGIN_DATA_DIR, "gcalendar", "token.json"),
    ],
}

REQUIRED_SCOPES = {
    "docs": "https://www.googleapis.com/auth/documents",
    "sheets": "https://www.googleapis.com/auth/spreadsheets",
    "drive": "https://www.googleapis.com/auth/drive",
}


def _require_google_deps() -> None:
    if _IMPORT_ERROR:
        raise RuntimeError(
            f"Dipendenze Google Cloud non disponibili ({_IMPORT_ERROR}). "
            "Installare google-api-python-client, google-auth e beautifulsoup4."
        )


def _is_quota_http_error(err: Exception) -> bool:
    if not isinstance(err, HttpError):
        return False
    status_code = None
    try:
        raw_status = getattr(getattr(err, "resp", None), "status", None)
        if raw_status is not None:
            status_code = int(raw_status)
    except (ValueError, TypeError):
        status_code = None
    text = str(err).lower()
    if status_code == 429:
        return True
    if status_code == 403 and any(k in text for k in ("quota", "ratelimit", "userratelimit", "rate limit")):
        return True
    return any(k in text for k in ("quota exceeded", "rate limit exceeded", "userratelimitexceeded", "ratelimitexceeded"))


def _execute_with_backoff(fn, max_retries: int = 3):
    delays = [1.0, 2.5, 5.0]
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except Exception as err:
            if attempt >= max_retries or not _is_quota_http_error(err):
                raise
            delay = delays[min(attempt, len(delays) - 1)] + random.uniform(0, 0.3)
            time.sleep(delay)


def load_cloud_config() -> Dict[str, Any]:
    """Carica la configurazione da docx_preview_sidecar/cloud_config.json con fallback sicuro."""
    defaults: Dict[str, Any] = {
        "port": 3016,
        "poll_interval_ms": 8000,
        "default_doc_id": DEFAULT_DOC_ID,
        "default_doc_title": "Documento Google Docs",
        "default_sheet_id": DEFAULT_SHEET_ID,
        "default_sheet_title": "Prospetto Cloud Coworking Antigravity",
        "pinned_files": [],
    }
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                merged = dict(defaults)
                merged.update(loaded)
                return merged
        except Exception:
            pass
    return defaults


def _load_single_token_file(path: str, required_scope: Optional[str] = None) -> Tuple[Optional[Any], Optional[str]]:
    """
    Carica e aggiorna (se scaduto) un file token OAuth2 (sia formato plugin Antigravity sia formato standard Google).
    Restituisce (Credentials, email_or_account).
    """
    _require_google_deps()
    if not os.path.exists(path):
        return None, None

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    scopes = data.get("scopes") or data.get("scope") or []
    if isinstance(scopes, str):
        scopes = scopes.split()

    if required_scope and scopes:
        if not any(required_scope in s for s in scopes):
            return None, None

    is_plugin_format = isinstance(data.get("token"), dict)
    email = data.get("email") or data.get("account") or ""

    if is_plugin_format:
        tok = data["token"]
        creds = Credentials(
            token=tok.get("access_token"),
            refresh_token=tok.get("refresh_token"),
            token_uri=data.get("token_uri", "https://oauth2.googleapis.com/token"),
            client_id=data.get("client_id"),
            client_secret=data.get("client_secret"),
            scopes=scopes if scopes else None,
        )
        if not creds.valid or creds.expired:
            if creds.refresh_token:
                creds.refresh(Request())
                data["token"]["access_token"] = creds.token
                if creds.expiry:
                    data["token"]["expiry"] = creds.expiry.isoformat()
                try:
                    with open(path, "w", encoding="utf-8") as fw:
                        json.dump(data, fw, indent=2)
                except Exception:
                    pass
            else:
                return None, None
        return creds, email
    else:
        creds = Credentials.from_authorized_user_file(path, scopes if scopes else None)
        if not creds.valid or creds.expired:
            if creds.refresh_token:
                creds.refresh(Request())
                try:
                    with open(path, "w", encoding="utf-8") as fw:
                        fw.write(creds.to_json())
                except Exception:
                    pass
            else:
                return None, None
        return creds, email


def get_credentials_for(service_type: str) -> Tuple[Any, str, str]:
    """
    Seleziona il primo token valido per il servizio richiesto ('docs', 'sheets', 'drive').
    Restituisce (creds, token_path, email).
    """
    _require_google_deps()
    candidates = TOKEN_CANDIDATES.get(service_type, TOKEN_CANDIDATES["drive"])
    req_scope = REQUIRED_SCOPES.get(service_type)

    last_err = None
    for path in candidates:
        try:
            creds, email = _load_single_token_file(path, required_scope=req_scope)
            if creds and creds.valid:
                return creds, path, email
        except Exception as e:
            last_err = e
            continue

    raise RuntimeError(
        f"Nessun token OAuth2 valido trovato per il servizio '{service_type}' "
        f"(scope richiesto: {req_scope}). Ultimo errore: {last_err}"
    )


def get_docs_service():
    creds, _, _ = get_credentials_for("docs")
    return build("docs", "v1", credentials=creds, cache_discovery=False)


def get_sheets_service():
    creds, _, _ = get_credentials_for("sheets")
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def get_drive_service(prefer_for: str = "drive"):
    creds, _, _ = get_credentials_for(prefer_for)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


# ==============================================================================
# UTILITY CONVERSIONE COORDINATE & COLORI
# ==============================================================================

def col_index_to_letter(col_idx_1based: int) -> str:
    """Converte indice colonna 1-based (1 -> A, 26 -> Z, 27 -> AA) in lettera."""
    result = ""
    n = max(1, int(col_idx_1based))
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def col_letter_to_index(col_str: str) -> int:
    """Converte lettera colonna (A -> 1, Z -> 26, AA -> 27) in indice 1-based."""
    col_str = col_str.strip().upper()
    res = 0
    for ch in col_str:
        if "A" <= ch <= "Z":
            res = res * 26 + (ord(ch) - ord("A") + 1)
    return max(1, res)


def parse_a1_coord(coord: str) -> Optional[Tuple[int, int]]:
    """Converte 'B4' in (row_1based=4, col_1based=2)."""
    m = re.match(r"^([A-Za-z]+)(\d+)$", str(coord).strip())
    if not m:
        return None
    col_idx = col_letter_to_index(m.group(1))
    row_idx = int(m.group(2))
    return row_idx, col_idx


def rgb_float_to_hex(color_dict: Optional[Dict[str, float]]) -> Optional[str]:
    """Converte un oggetto colore Google Sheets {'red': 0.1, 'green': 0.5, 'blue': 0.8} in stringa RRGGBB."""
    if not color_dict or not isinstance(color_dict, dict):
        return None
    if "red" not in color_dict and "green" not in color_dict and "blue" not in color_dict:
        return None
    r = int(round(float(color_dict.get("red", 0.0)) * 255))
    g = int(round(float(color_dict.get("green", 0.0)) * 255))
    b = int(round(float(color_dict.get("blue", 0.0)) * 255))
    return f"{max(0, min(255, r)):02X}{max(0, min(255, g)):02X}{max(0, min(255, b)):02X}"


def hex_to_rgb_float(hex_str: Optional[str]) -> Optional[Dict[str, float]]:
    """Converte '#107C41' o '107C41' in {'red': ..., 'green': ..., 'blue': ...}."""
    if not hex_str or not isinstance(hex_str, str):
        return None
    clean = hex_str.strip().lstrip("#").upper()
    if len(clean) == 3:
        clean = "".join(c * 2 for c in clean)
    if len(clean) != 6 or not re.match(r"^[0-9A-F]{6}$", clean):
        return None
    return {
        "red": round(int(clean[0:2], 16) / 255.0, 4),
        "green": round(int(clean[2:4], 16) / 255.0, 4),
        "blue": round(int(clean[4:6], 16) / 255.0, 4),
    }


# ==============================================================================
# 1. HEALTH & STATO TOKEN OAUTH
# ==============================================================================

def check_health() -> Dict[str, Any]:
    """Verifica lo stato dei token OAuth per Docs, Sheets e Drive e restituisce la config."""
    cfg = load_cloud_config()
    if _IMPORT_ERROR:
        return {
            "ok": False,
            "success": False,
            "cloudAvailable": False,
            "port": cfg.get("port", 3016),
            "defaultDocId": cfg.get("default_doc_id", DEFAULT_DOC_ID),
            "defaultDocTitle": cfg.get("default_doc_title", "Documento Google Docs"),
            "defaultSheetId": cfg.get("default_sheet_id", DEFAULT_SHEET_ID),
            "defaultSheetTitle": cfg.get("default_sheet_title", "Prospetto Cloud Coworking Antigravity"),
            "error": f"Dipendenze Google Cloud non disponibili: {_IMPORT_ERROR}",
            "oauth": {},
        }

    status = {}
    for svc in ["docs", "sheets", "drive"]:
        try:
            creds, path, email = get_credentials_for(svc)
            status[svc] = {
                "ok": True,
                "valid": bool(creds.valid),
                "token_source": os.path.basename(os.path.dirname(path)) + "/" + os.path.basename(path),
                "email": email,
            }
        except Exception as e:
            status[svc] = {"ok": False, "valid": False, "error": str(e)}

    all_ok = all(status[k]["ok"] for k in ["docs", "sheets"])
    return {
        "ok": all_ok,
        "success": all_ok,
        "cloudAvailable": all_ok,
        "port": cfg.get("port", 3016),
        "defaultDocId": cfg.get("default_doc_id", DEFAULT_DOC_ID),
        "defaultDocTitle": cfg.get("default_doc_title", "Documento Google Docs"),
        "defaultSheetId": cfg.get("default_sheet_id", DEFAULT_SHEET_ID),
        "defaultSheetTitle": cfg.get("default_sheet_title", "Prospetto Cloud Coworking Antigravity"),
        "oauth": status,
    }


# ==============================================================================
# 2. GOOGLE DOCS SYNC: PULL & PUSH
# ==============================================================================

def _clean_exported_gdoc_css(raw_css: str) -> str:
    """
    Pulisce il CSS esportato da Google Docs così che le regole tipografiche e le liste
    siano preservate dentro #gdocEditor senza alterare il body o la topbar dell'app.
    """
    if not raw_css:
        return ""
    cleaned = re.sub(r"\bbody\s*\{[^}]*\}", "", raw_css)
    return cleaned.strip()


def _extract_drive_folder_info(drive_svc, meta: Dict[str, Any], default_web_link: str, fallback_title: str = "") -> Dict[str, str]:
    """
    Estrae fileName, folderId, folderName, folderUrl e webViewLink dai metadati Google Drive API v3.
    """
    parents = meta.get("parents") or []
    parent_id = str(parents[0]).strip() if parents else ""
    folder_name = "Il mio Drive"

    if parent_id:
        folder_url = f"https://drive.google.com/drive/folders/{parent_id}"
        try:
            p_meta = drive_svc.files().get(fileId=parent_id, fields="id,name").execute()
            if p_meta and p_meta.get("name"):
                folder_name = p_meta["name"]
        except Exception:
            pass
    else:
        folder_url = "https://drive.google.com/drive/my-drive"

    file_name = meta.get("name") or fallback_title or ""
    web_view_link = meta.get("webViewLink") or default_web_link

    return {
        "fileName": file_name,
        "folderId": parent_id,
        "folderName": folder_name,
        "folderUrl": folder_url,
        "webViewLink": web_view_link,
    }


def pull_gdoc(doc_id: str) -> Dict[str, Any]:
    """
    Scarica un documento Google Docs reale dal Cloud.
    Combina Drive API v3 export ('text/html') e Docs API v1 per metadati precisi.
    """
    _require_google_deps()
    cfg = load_cloud_config()
    doc_id = (doc_id or cfg.get("default_doc_id") or DEFAULT_DOC_ID).strip()
    drive = get_drive_service(prefer_for="docs")
    docs = get_docs_service()

    meta = _execute_with_backoff(lambda: drive.files().get(
        fileId=doc_id,
        fields="id, name, mimeType, modifiedTime, version, parents, webViewLink"
    ).execute())

    rev_id = str(meta.get("version", ""))
    title = meta.get("name", "Documento Google Docs")
    doc_style: Dict[str, Any] = {}
    try:
        doc_info = _execute_with_backoff(lambda: docs.documents().get(
            documentId=doc_id,
            fields="documentId,title,revisionId,documentStyle"
        ).execute())
        title = doc_info.get("title") or title
        rev_id = doc_info.get("revisionId") or rev_id
        if isinstance(doc_info.get("documentStyle"), dict):
            doc_style = doc_info["documentStyle"]
    except Exception:
        pass

    def _extract_dim_px(dim_obj: Any, default_px: float) -> float:
        if isinstance(dim_obj, dict) and "magnitude" in dim_obj:
            try:
                pt_val = float(dim_obj["magnitude"])
                return round(pt_val * 96.0 / 72.0, 2)
            except (ValueError, TypeError):
                pass
        elif isinstance(dim_obj, (int, float)):
            try:
                return round(float(dim_obj) * 96.0 / 72.0, 2)
            except (ValueError, TypeError):
                pass
        return default_px

    doc_format = doc_style.get("documentFormat") if isinstance(doc_style.get("documentFormat"), dict) else {}
    document_mode = str(doc_format.get("documentMode") or "PAGES").upper()

    page_size_obj = doc_style.get("pageSize") if isinstance(doc_style.get("pageSize"), dict) else {}
    page_style = {
        "documentMode": document_mode,
        "widthPx": _extract_dim_px(page_size_obj.get("width"), 794),
        "heightPx": _extract_dim_px(page_size_obj.get("height"), 1123),
        "marginTopPx": _extract_dim_px(doc_style.get("marginTop"), 72),
        "marginBottomPx": _extract_dim_px(doc_style.get("marginBottom"), 72),
        "marginLeftPx": _extract_dim_px(doc_style.get("marginLeft"), 72),
        "marginRightPx": _extract_dim_px(doc_style.get("marginRight"), 72),
    }

    folder_info = _extract_drive_folder_info(
        drive,
        meta,
        default_web_link=f"https://docs.google.com/document/d/{doc_id}/edit",
        fallback_title=title,
    )

    html_bytes = _execute_with_backoff(lambda: drive.files().export(fileId=doc_id, mimeType="text/html").execute())
    raw_html = html_bytes.decode("utf-8", errors="replace")

    soup = BeautifulSoup(raw_html, "html.parser")
    raw_styles = "\n".join(s.get_text() for s in soup.find_all("style"))
    cleaned_css = _clean_exported_gdoc_css(raw_styles)

    # Normalizzazione Hard Page Breaks: trovi tutti hr, p, div, span con break-before/after
    break_patterns = [
        "page-break-before:always",
        "page-break-after:always",
        "break-before:page",
        "break-after:page",
    ]
    for el in soup.find_all(["hr", "p", "div", "span"]):
        raw_style = el.get("style", "")
        if not raw_style or not isinstance(raw_style, str):
            continue
        style_compact = raw_style.lower().replace(" ", "").replace('"', '').replace("'", "")
        if any(bp in style_compact for bp in break_patterns):
            # Rimuovi display:none dallo style preservando page-break
            new_style = re.sub(r'(?i)\bdisplay\s*:\s*none\s*;?', '', raw_style).strip()
            if new_style and not new_style.endswith(";"):
                new_style += ";"
            el["style"] = new_style

            cls_attr = el.get("class", [])
            if isinstance(cls_attr, str):
                cls_list = cls_attr.split()
            elif isinstance(cls_attr, list):
                cls_list = list(cls_attr)
            else:
                cls_list = []
            if "gdoc-hard-page-break" not in cls_list:
                cls_list.append("gdoc-hard-page-break")
            el["class"] = cls_list

    body_el = soup.body
    if body_el:
        body_inner = body_el.decode_contents()
    else:
        body_inner = raw_html

    combined_html = ""
    if cleaned_css:
        combined_html += f'<style class="gdoc-cloud-styles">{cleaned_css}</style>\n'
    combined_html += f'<div class="gdoc-cloud-content doc-content">{body_inner}</div>'

    text_only = (body_el.get_text(" ", strip=True) if body_el else soup.get_text(" ", strip=True)).strip()
    words_count = len(text_only.split()) if text_only else 0
    paragraphs_count = len(soup.find_all(["p", "h1", "h2", "h3", "h4", "li"]))
    tables_count = len(soup.find_all("table"))

    return {
        "ok": True,
        "success": True,
        "docId": doc_id,
        "id": doc_id,
        "title": title,
        "name": title,
        "fileName": folder_info["fileName"] or title,
        "folderId": folder_info["folderId"],
        "folderName": folder_info["folderName"],
        "folderUrl": folder_info["folderUrl"],
        "webViewLink": folder_info["webViewLink"],
        "revisionId": rev_id,
        "version": str(meta.get("version", "")),
        "modifiedTime": meta.get("modifiedTime", ""),
        "documentMode": document_mode,
        "pageStyle": page_style,
        "html": combined_html,
        "bodyHtml": body_inner,
        "css": cleaned_css,
        "stats": {
            "words": words_count,
            "chars": len(text_only),
            "paragraphs": paragraphs_count,
            "tables": tables_count,
        },
    }


def push_gdoc(doc_id: str, html_content: str, title: Optional[str] = None) -> Dict[str, Any]:
    """
    Sincronizza le modifiche HTML dell'editor A4 direttamente sul vero Google Doc nel Cloud.
    Include il BLOCCO SALVAVITA ANTI-SVUOTAMENTO (< 10 caratteri).
    """
    _require_google_deps()
    cfg = load_cloud_config()
    doc_id = (doc_id or cfg.get("default_doc_id") or DEFAULT_DOC_ID).strip()
    if not html_content or not isinstance(html_content, str):
        raise ValueError(
            "BLOCCO DI SICUREZZA SALVAVITA: Contenuto HTML assente o vuoto. "
            "Salvataggio Cloud abortito per prevenire lo svuotamento del Google Doc!"
        )

    soup = BeautifulSoup(html_content, "html.parser")
    text_only = soup.get_text(" ", strip=True)
    has_media = bool(soup.find(["table", "img", "hr"]))

    if len(text_only) < 10 and not has_media:
        raise ValueError(
            f"BLOCCO DI SICUREZZA SALVAVITA: Il testo estratto contiene solo {len(text_only)} caratteri (< 10 minimi richiesti). "
            "Sincronizzazione su Google Docs rifiutata per proteggere il documento originale!"
        )

    extracted_styles = []
    for st in soup.find_all("style"):
        if st.get_text():
            extracted_styles.append(st.get_text())
        st.decompose()

    wrapper = soup.find("div", class_="gdoc-cloud-content") or soup.body
    if wrapper:
        inner_body_html = wrapper.decode_contents()
    else:
        inner_body_html = soup.decode_contents()

    base_css = """
    body { font-family: Arial, sans-serif; font-size: 11pt; line-height: 1.4; color: #1f1f1f; }
    h1 { font-size: 20pt; font-weight: bold; color: #111827; margin-top: 14pt; margin-bottom: 6pt; }
    h2 { font-size: 15pt; font-weight: bold; color: #1a73e8; margin-top: 12pt; margin-bottom: 4pt; }
    h3 { font-size: 12.5pt; font-weight: bold; color: #374151; margin-top: 10pt; margin-bottom: 4pt; }
    p { margin-top: 0pt; margin-bottom: 6pt; }
    table { border-collapse: collapse; width: 100%; margin: 10pt 0; }
    th, td { border: 1px solid #cbd5e1; padding: 6pt 8pt; vertical-align: top; }
    th { background-color: #f1f5f9; font-weight: bold; }
    blockquote { border-left: 3pt solid #1a73e8; padding-left: 10pt; color: #4b5563; font-style: italic; }
    """
    full_css = base_css + "\n" + "\n".join(extracted_styles)

    full_html_doc = (
        "<!DOCTYPE html>\n<html>\n<head>\n"
        '<meta content="text/html; charset=UTF-8" http-equiv="content-type">\n'
        f"<style type=\"text/css\">\n{full_css}\n</style>\n"
        "</head>\n<body class=\"doc-content\">\n"
        f"{inner_body_html}\n"
        "</body>\n</html>"
    )

    drive = get_drive_service(prefer_for="docs")
    docs = get_docs_service()

    body_metadata: Dict[str, Any] = {}
    if title and title.strip():
        body_metadata["name"] = title.strip()

    media = MediaIoBaseUpload(
        io.BytesIO(full_html_doc.encode("utf-8")),
        mimetype="text/html",
        resumable=False,
    )

    updated = drive.files().update(
        fileId=doc_id,
        body=body_metadata if body_metadata else None,
        media_body=media,
        fields="id,name,modifiedTime,version",
    ).execute()

    rev_id = str(updated.get("version", ""))
    final_title = updated.get("name", title or "Documento Google Docs")
    try:
        doc_info = docs.documents().get(
            documentId=doc_id,
            fields="documentId,title,revisionId"
        ).execute()
        rev_id = doc_info.get("revisionId") or rev_id
        final_title = doc_info.get("title") or final_title
    except Exception:
        pass

    return {
        "ok": True,
        "success": True,
        "docId": doc_id,
        "id": doc_id,
        "title": final_title,
        "revisionId": rev_id,
        "version": str(updated.get("version", "")),
        "modifiedTime": updated.get("modifiedTime", ""),
        "charsSynced": len(text_only),
    }


# ==============================================================================
# 3. GOOGLE SHEETS SYNC: PULL & PUSH
# ==============================================================================

def _compute_gsheet_content_hash(sp: Dict[str, Any]) -> str:
    """Fingerprint deterministico SHA-1 (16 hex) di titolo, fogli e valori/formule non vuoti."""
    title = str((sp.get("properties") or {}).get("title") or "")
    sheets_sig = []
    for sh in sp.get("sheets") or []:
        props = sh.get("properties") or {}
        sh_name = str(props.get("title") or "")
        sh_gid = props.get("sheetId", 0)
        grid_list = sh.get("data") or []
        row_data = (grid_list[0].get("rowData") or []) if grid_list else []
        cell_entries = []
        for r_idx, r_obj in enumerate(row_data):
            vals = (r_obj or {}).get("values") or []
            for c_idx, cell in enumerate(vals):
                if not isinstance(cell, dict) or not cell:
                    continue
                uv = cell.get("userEnteredValue")
                has_uv = isinstance(uv, dict) and len(uv) > 0
                fv = cell.get("formattedValue")
                has_fv = fv is not None and str(fv) != ""
                if has_uv or has_fv:
                    cell_entries.append([r_idx, c_idx, uv if has_uv else None, str(fv) if has_fv else ""])
        sheets_sig.append([sh_gid, sh_name, cell_entries])
    raw = json.dumps({"title": title, "sheets": sheets_sig}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _fetch_gsheet_content_hash(sheet_id: str, sheets_svc=None) -> str:
    svc = sheets_svc or get_sheets_service()
    sp = _execute_with_backoff(lambda: svc.spreadsheets().get(
        spreadsheetId=sheet_id,
        fields="properties.title,sheets(properties(sheetId,title),data.rowData.values(userEnteredValue,formattedValue))"
    ).execute())
    return _compute_gsheet_content_hash(sp)


def pull_gsheet(sheet_id: str) -> Dict[str, Any]:
    """
    Legge un intero foglio di calcolo Google Sheets via Google Sheets API v4 (includeGridData=True).
    """
    _require_google_deps()
    cfg = load_cloud_config()
    sheet_id = (sheet_id or cfg.get("default_sheet_id") or DEFAULT_SHEET_ID).strip()

    sheets_svc = get_sheets_service()
    drive_svc = None
    try:
        drive_svc = get_drive_service(prefer_for="drive")
    except Exception:
        try:
            drive_svc = get_drive_service(prefer_for="sheets")
        except Exception:
            drive_svc = None

    modified_time = ""
    version_str = ""
    meta: Dict[str, Any] = {}
    if drive_svc:
        try:
            meta = drive_svc.files().get(
                fileId=sheet_id,
                fields="id, name, mimeType, modifiedTime, version, parents, webViewLink"
            ).execute()
            modified_time = meta.get("modifiedTime", "")
            version_str = str(meta.get("version", ""))
        except Exception:
            try:
                drive_fallback = get_drive_service(prefer_for="sheets")
                meta = drive_fallback.files().get(
                    fileId=sheet_id,
                    fields="id, name, mimeType, modifiedTime, version, parents, webViewLink"
                ).execute()
                modified_time = meta.get("modifiedTime", "")
                version_str = str(meta.get("version", ""))
                drive_svc = drive_fallback
            except Exception:
                pass

    sp = sheets_svc.spreadsheets().get(
        spreadsheetId=sheet_id,
        includeGridData=True
    ).execute()
    content_hash = _compute_gsheet_content_hash(sp)

    title = sp.get("properties", {}).get("title") or meta.get("name") or "Foglio Google Sheets"
    if drive_svc:
        folder_info = _extract_drive_folder_info(
            drive_svc,
            meta,
            default_web_link=f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit",
            fallback_title=title,
        )
    else:
        folder_info = {
            "fileName": title,
            "folderId": "",
            "folderName": "Il mio Drive",
            "folderUrl": "https://drive.google.com/drive/my-drive",
            "webViewLink": f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit",
        }

    raw_sheets = sp.get("sheets", [])
    sheets_out = []

    for sh in raw_sheets:
        props = sh.get("properties", {})
        sh_name = props.get("title", "Sheet1")
        sh_gid = props.get("sheetId", 0)
        grid_props = props.get("gridProperties", {})

        grid_data_list = sh.get("data", [])
        grid_data = grid_data_list[0] if grid_data_list else {}

        col_meta = grid_data.get("columnMetadata", [])
        col_widths_px: List[int] = []
        col_widths_map: Dict[str, float] = {}
        for c_idx0, cm in enumerate(col_meta):
            px = int(cm.get("pixelSize", 100))
            col_widths_px.append(px)
            letter = col_index_to_letter(c_idx0 + 1)
            col_widths_map[letter] = round(max(6.0, px / 8.5), 1)

        row_data = grid_data.get("rowData", [])
        max_r = 1
        max_c = 1
        cells_map: Dict[str, Dict[str, Any]] = {}

        for r_idx0, r_obj in enumerate(row_data):
            values_list = r_obj.get("values", [])
            for c_idx0, cell_obj in enumerate(values_list):
                if not cell_obj:
                    continue

                formatted_val = cell_obj.get("formattedValue")
                user_val = cell_obj.get("userEnteredValue", {})
                eff_val = cell_obj.get("effectiveValue", {})
                eff_fmt = cell_obj.get("effectiveFormat", {})
                user_fmt = cell_obj.get("userEnteredFormat", {})

                formula = user_val.get("formulaValue")
                raw_v = None
                cell_type = "s"

                if "numberValue" in eff_val:
                    raw_v = eff_val["numberValue"]
                    if isinstance(raw_v, float) and raw_v.is_integer():
                        raw_v = int(raw_v)
                    cell_type = "n"
                elif "boolValue" in eff_val:
                    raw_v = eff_val["boolValue"]
                    cell_type = "b"
                elif "stringValue" in eff_val:
                    raw_v = eff_val["stringValue"]
                    cell_type = "s"
                elif formatted_val is not None:
                    raw_v = formatted_val
                    cell_type = "s"

                txt_fmt = user_fmt.get("textFormat") or eff_fmt.get("textFormat") or {}
                bold = bool(txt_fmt.get("bold", False))
                italic = bool(txt_fmt.get("italic", False))
                underline = bool(txt_fmt.get("underline", False))

                fg_hex = rgb_float_to_hex(txt_fmt.get("foregroundColor"))
                if fg_hex == "000000":
                    fg_hex = None

                bg_hex = rgb_float_to_hex(user_fmt.get("backgroundColor") or eff_fmt.get("backgroundColor"))
                if bg_hex == "FFFFFF":
                    bg_hex = None

                h_align = (user_fmt.get("horizontalAlignment") or eff_fmt.get("horizontalAlignment") or "").lower()
                if h_align not in ["left", "center", "right"]:
                    h_align = "right" if cell_type == "n" else "left"

                num_fmt_obj = user_fmt.get("numberFormat") or eff_fmt.get("numberFormat") or {}
                num_fmt_pattern = num_fmt_obj.get("pattern")
                num_fmt_type = num_fmt_obj.get("type", "")
                if not num_fmt_pattern and formatted_val and "€" in str(formatted_val):
                    num_fmt_pattern = "€ #,##0.00"
                elif not num_fmt_pattern and num_fmt_type == "PERCENT":
                    num_fmt_pattern = "0.0%"

                has_content = (raw_v is not None and str(raw_v) != "") or bool(formula)
                has_style = bold or italic or bool(fg_hex) or bool(bg_hex)

                if not has_content and not has_style:
                    continue

                r1 = r_idx0 + 1
                c1 = c_idx0 + 1
                if r1 > max_r:
                    max_r = r1
                if c1 > max_c:
                    max_c = c1

                coord = f"{col_index_to_letter(c1)}{r1}"
                c_entry: Dict[str, Any] = {
                    "v": raw_v if raw_v is not None else "",
                    "formatted": formatted_val if formatted_val is not None else (str(raw_v) if raw_v is not None else ""),
                    "t": cell_type,
                    "bold": bold,
                    "italic": italic,
                    "underline": underline,
                    "align": h_align,
                }
                if formula:
                    c_entry["f"] = formula
                if fg_hex:
                    c_entry["color"] = fg_hex
                if bg_hex:
                    c_entry["bg"] = bg_hex
                if num_fmt_pattern:
                    c_entry["num_format"] = num_fmt_pattern

                cells_map[coord] = c_entry

        data_2d: List[List[Any]] = []
        formulas_2d: List[List[str]] = []
        styles_2d: List[List[Dict[str, Any]]] = []

        for r1 in range(1, max_r + 1):
            row_vals = []
            row_forms = []
            row_styles = []
            for c1 in range(1, max_c + 1):
                coord = f"{col_index_to_letter(c1)}{r1}"
                c_info = cells_map.get(coord)
                if c_info:
                    row_vals.append(c_info.get("v", ""))
                    row_forms.append(c_info.get("f", ""))
                    st_item = {}
                    for k in ["bold", "italic", "underline", "align", "color", "bg", "num_format"]:
                        if c_info.get(k):
                            st_item[k] = c_info[k]
                    row_styles.append(st_item)
                else:
                    row_vals.append("")
                    row_forms.append("")
                    row_styles.append({})
            data_2d.append(row_vals)
            formulas_2d.append(row_forms)
            styles_2d.append(row_styles)

        sheets_out.append({
            "name": sh_name,
            "sheetId": sh_gid,
            "gid": sh_gid,
            "rows": max_r,
            "cols": max_c,
            "max_row": max_r,
            "max_col": max_c,
            "frozenRows": grid_props.get("frozenRowCount", 0),
            "frozenCols": grid_props.get("frozenColumnCount", 0),
            "data": data_2d,
            "formulas": formulas_2d,
            "styles": styles_2d,
            "cells": cells_map,
            "colWidths": col_widths_px[:max(max_c, 15)],
            "col_widths": col_widths_map,
        })

    return {
        "ok": True,
        "success": True,
        "sheetId": sheet_id,
        "id": sheet_id,
        "title": title,
        "name": title,
        "fileName": folder_info["fileName"] or title,
        "folderId": folder_info["folderId"],
        "folderName": folder_info["folderName"],
        "folderUrl": folder_info["folderUrl"],
        "webViewLink": folder_info["webViewLink"],
        "modifiedTime": modified_time,
        "revisionId": version_str,
        "version": version_str,
        "contentHash": content_hash,
        "sheets": sheets_out,
    }


def _infer_gsheet_number_format(pattern: str) -> Dict[str, str]:
    p = str(pattern or "").strip()
    if any(sym in p for sym in ("€", "$", "£", "¥")):
        return {"type": "CURRENCY", "pattern": p}
    if "%" in p:
        return {"type": "PERCENT", "pattern": p}
    return {"type": "NUMBER", "pattern": p}


def _normalize_cell_value_for_push(c_info: Dict[str, Any]) -> Any:
    if not c_info:
        return ""
    f_str = c_info.get("f")
    v_raw = c_info.get("v")
    if f_str and str(f_str).strip().startswith("="):
        return str(f_str).strip()
    if v_raw is not None and str(v_raw) != "":
        if isinstance(v_raw, (int, float, bool)):
            return v_raw
        s_val = str(v_raw).strip()
        if re.match(r"^-?\d+(\.\d+)?$", s_val):
            return float(s_val) if "." in s_val else int(s_val)
        return s_val
    return ""


def _build_granular_style_request(sh_gid: int, r1: int, c1: int, c_info: Dict[str, Any], base_info: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Costruisce una repeatCell chirurgica solo per gli attributi modificati (o presenti senza baseline)."""
    cell_fmt: Dict[str, Any] = {}
    fields_list: List[str] = []
    use_diff = base_info is not None
    b = base_info or {}

    def _norm_hex(v: Any) -> Optional[str]:
        if v is None or str(v).strip() == "":
            return None
        clean = str(v).strip().lstrip("#").upper()
        if len(clean) == 3:
            clean = "".join(ch * 2 for ch in clean)
        return clean if len(clean) == 6 else None

    txt_fmt: Dict[str, Any] = {}
    for prop in ("bold", "italic", "underline"):
        if prop in c_info or (use_diff and prop in b):
            cur_v = bool(c_info.get(prop, False))
            if not use_diff or cur_v != bool(b.get(prop, False)):
                txt_fmt[prop] = cur_v
                fields_list.append(f"userEnteredFormat.textFormat.{prop}")

    cur_fg = _norm_hex(c_info.get("color"))
    base_fg = _norm_hex(b.get("color"))
    if (cur_fg is not None and not use_diff) or (use_diff and cur_fg != base_fg):
        rgb_fg = hex_to_rgb_float(cur_fg or "000000")
        if rgb_fg:
            txt_fmt["foregroundColor"] = rgb_fg
            fields_list.append("userEnteredFormat.textFormat.foregroundColor")

    if txt_fmt:
        cell_fmt["textFormat"] = txt_fmt

    cur_bg = _norm_hex(c_info.get("bg"))
    base_bg = _norm_hex(b.get("bg"))
    if (cur_bg is not None and not use_diff) or (use_diff and cur_bg != base_bg):
        rgb_bg = hex_to_rgb_float(cur_bg or "FFFFFF")
        if rgb_bg:
            cell_fmt["backgroundColor"] = rgb_bg
            fields_list.append("userEnteredFormat.backgroundColor")

    cur_align = str(c_info.get("align") or "").lower()
    base_align = str(b.get("align") or "").lower()
    if (cur_align in ("left", "center", "right") and not use_diff) or (use_diff and cur_align != base_align and cur_align in ("left", "center", "right")):
        cell_fmt["horizontalAlignment"] = cur_align.upper()
        fields_list.append("userEnteredFormat.horizontalAlignment")

    cur_nf = str(c_info.get("num_format") or "").strip()
    base_nf = str(b.get("num_format") or "").strip()
    if (cur_nf and not use_diff) or (use_diff and cur_nf != base_nf):
        if cur_nf:
            cell_fmt["numberFormat"] = _infer_gsheet_number_format(cur_nf)
        else:
            cell_fmt["numberFormat"] = {"type": "NUMBER_FORMAT_TYPE_UNSPECIFIED"}
        fields_list.append("userEnteredFormat.numberFormat")

    if not cell_fmt or not fields_list:
        return None
    return {
        "repeatCell": {
            "range": {
                "sheetId": sh_gid,
                "startRowIndex": r1 - 1,
                "endRowIndex": r1,
                "startColumnIndex": c1 - 1,
                "endColumnIndex": c1,
            },
            "cell": {"userEnteredFormat": cell_fmt},
            "fields": ",".join(fields_list),
        }
    }


def _normalize_baseline_sheets(baseline: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    if not baseline or not isinstance(baseline, dict):
        return {}
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for sh in baseline.get("sheets") or []:
        if not isinstance(sh, dict):
            continue
        sh_name = (sh.get("name") or sh.get("title") or "").strip()
        if not sh_name:
            continue
        cells_map: Dict[str, Dict[str, Any]] = {}
        if isinstance(sh.get("cells"), dict):
            for coord, c_obj in sh["cells"].items():
                if isinstance(c_obj, dict):
                    cells_map[str(coord).upper()] = c_obj
                else:
                    cells_map[str(coord).upper()] = {"v": c_obj}
        out[sh_name] = cells_map
    return out


def push_gsheet(sheet_id: str, payload: Dict[str, Any], baseline: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Sincronizza le modifiche della griglia web direttamente sul Google Sheet nel Cloud.
    Con 'baseline' esegue push chirurgico (diff cella-per-cella saltando i fogli invariati).
    Integra il BLOCCO SALVAVITA ANTI-SVUOTAMENTO.
    """
    _require_google_deps()
    cfg = load_cloud_config()
    if isinstance(payload, dict):
        sheet_id = (sheet_id or payload.get("sheetId") or payload.get("id") or cfg.get("default_sheet_id") or DEFAULT_SHEET_ID).strip()
    else:
        sheet_id = (sheet_id or cfg.get("default_sheet_id") or DEFAULT_SHEET_ID).strip()

    if isinstance(payload, dict):
        sheets_payload = payload.get("sheets")
        if not sheets_payload and (payload.get("cells") or payload.get("data") or payload.get("values")):
            sheets_payload = [{
                "name": payload.get("sheetName") or payload.get("name") or "Foglio1",
                "cells": payload.get("cells"),
                "data": payload.get("data"),
                "values": payload.get("values"),
                "formulas": payload.get("formulas"),
                "styles": payload.get("styles"),
                "col_widths": payload.get("col_widths") or {},
                "colWidths": payload.get("colWidths") or [],
            }]
    else:
        sheets_payload = payload

    if not sheets_payload or not isinstance(sheets_payload, list):
        raise ValueError(
            "BLOCCO DI SICUREZZA SALVAVITA: Nessun foglio presente nel payload. "
            "Sincronizzazione Google Sheets abortita!"
        )

    normalized_sheets = []
    total_non_empty_cells = 0

    for sh in sheets_payload:
        sh_name = (sh.get("name") or sh.get("title") or "Sheet1").strip()
        cells_dict: Dict[str, Dict[str, Any]] = {}

        if isinstance(sh.get("cells"), dict) and len(sh["cells"]) > 0:
            for coord, c_obj in sh["cells"].items():
                if not isinstance(c_obj, dict):
                    c_obj = {"v": c_obj}
                v = c_obj.get("v")
                f = c_obj.get("f")
                if (v is not None and str(v).strip() != "") or (f is not None and str(f).strip() != ""):
                    total_non_empty_cells += 1
                cells_dict[coord.upper()] = c_obj

        data_matrix = sh.get("data") or sh.get("values")
        formulas_matrix = sh.get("formulas") or []
        styles_matrix = sh.get("styles") or []
        if isinstance(data_matrix, list) and len(data_matrix) > 0 and len(cells_dict) == 0:
            for r_idx0, row_list in enumerate(data_matrix):
                if not isinstance(row_list, list):
                    continue
                for c_idx0, val in enumerate(row_list):
                    form_val = ""
                    if r_idx0 < len(formulas_matrix) and isinstance(formulas_matrix[r_idx0], list) and c_idx0 < len(formulas_matrix[r_idx0]):
                        form_val = formulas_matrix[r_idx0][c_idx0] or ""
                    st_val = {}
                    if r_idx0 < len(styles_matrix) and isinstance(styles_matrix[r_idx0], list) and c_idx0 < len(styles_matrix[r_idx0]):
                        if isinstance(styles_matrix[r_idx0][c_idx0], dict):
                            st_val = styles_matrix[r_idx0][c_idx0]

                    has_val = (val is not None and str(val).strip() != "") or (form_val and str(form_val).strip() != "")
                    if has_val or st_val:
                        coord = f"{col_index_to_letter(c_idx0 + 1)}{r_idx0 + 1}"
                        entry = dict(st_val)
                        entry["v"] = val if val is not None else ""
                        if form_val and str(form_val).strip().startswith("="):
                            entry["f"] = str(form_val).strip()
                        elif isinstance(val, str) and val.strip().startswith("="):
                            entry["f"] = val.strip()
                        cells_dict[coord] = entry
                        if has_val:
                            total_non_empty_cells += 1

        normalized_sheets.append({
            "name": sh_name,
            "cells": cells_dict,
            "col_widths": sh.get("col_widths") or {},
            "colWidths": sh.get("colWidths") or [],
        })

    if total_non_empty_cells == 0:
        raise ValueError(
            "BLOCCO DI SICUREZZA SALVAVITA: Il payload contiene 0 celle valorizzate. "
            "Sincronizzazione su Google Sheets rifiutata per prevenire lo svuotamento del foglio!"
        )

    sheets_svc = get_sheets_service()
    drive_svc = get_drive_service(prefer_for="sheets")

    sp_meta = sheets_svc.spreadsheets().get(
        spreadsheetId=sheet_id,
        fields="properties.title,sheets.properties"
    ).execute()

    existing_tabs: Dict[str, Dict[str, Any]] = {}
    for s_item in sp_meta.get("sheets", []):
        p = s_item.get("properties", {})
        existing_tabs[p.get("title", "")] = p

    structural_requests = []
    new_title = payload.get("title") if isinstance(payload, dict) else None
    if new_title and new_title.strip() and new_title.strip() != sp_meta.get("properties", {}).get("title"):
        structural_requests.append({
            "updateSpreadsheetProperties": {
                "properties": {"title": new_title.strip()},
                "fields": "title",
            }
        })

    for n_sh in normalized_sheets:
        if n_sh["name"] not in existing_tabs:
            structural_requests.append({
                "addSheet": {
                    "properties": {
                        "title": n_sh["name"],
                        "gridProperties": {"rowCount": 50, "columnCount": 20},
                    }
                }
            })

    if structural_requests:
        sheets_svc.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id,
            body={"requests": structural_requests}
        ).execute()
        sp_meta = sheets_svc.spreadsheets().get(
            spreadsheetId=sheet_id,
            fields="properties.title,sheets.properties"
        ).execute()
        existing_tabs = {
            s_item["properties"]["title"]: s_item["properties"]
            for s_item in sp_meta.get("sheets", [])
        }

    value_ranges = []
    format_requests = []
    touched_sheets: List[str] = []
    baseline_by_name = _normalize_baseline_sheets(baseline)

    for n_sh in normalized_sheets:
        sh_name = n_sh["name"]
        cells_map = n_sh["cells"]
        tab_props = existing_tabs.get(sh_name, {})
        sh_gid = tab_props.get("sheetId", 0)
        has_base = (sh_name in baseline_by_name) and (sh_name in existing_tabs)

        if has_base:
            base_cells = baseline_by_name[sh_name]
            all_coords = set(cells_map.keys()) | set(base_cells.keys())
            changed_val_cells: List[Tuple[str, Any]] = []
            sheet_format_reqs: List[Dict[str, Any]] = []
            max_r, max_c = 1, 1

            for coord in sorted(all_coords):
                rc = parse_a1_coord(coord)
                if not rc:
                    continue
                r1, c1 = rc
                if r1 > max_r:
                    max_r = r1
                if c1 > max_c:
                    max_c = c1
                cur_info = cells_map.get(coord) or {}
                base_info = base_cells.get(coord) or {}

                cur_val = _normalize_cell_value_for_push(cur_info)
                base_val = _normalize_cell_value_for_push(base_info)
                if cur_val != base_val or (type(cur_val) is not type(base_val) and not (isinstance(cur_val, (int, float)) and isinstance(base_val, (int, float)) and float(cur_val) == float(base_val))):
                    changed_val_cells.append((coord, cur_val))

                fmt_req = _build_granular_style_request(sh_gid, r1, c1, cur_info, base_info=base_info)
                if fmt_req:
                    sheet_format_reqs.append(fmt_req)

            # Foglio completamente invariato rispetto alla baseline -> salta al 100%!
            if not changed_val_cells and not sheet_format_reqs:
                continue

            touched_sheets.append(sh_name)
            format_requests.extend(sheet_format_reqs)

            if 1 <= len(changed_val_cells) <= 250:
                for coord, val in changed_val_cells:
                    value_ranges.append({"range": f"'{sh_name}'!{coord}", "values": [[val]]})
            elif len(changed_val_cells) > 250:
                parsed_all: Dict[Tuple[int, int], Dict[str, Any]] = {}
                for coord, c_info in cells_map.items():
                    rc = parse_a1_coord(coord)
                    if rc:
                        parsed_all[rc] = c_info
                bound_r = max_r + 2
                bound_c = max_c + 2
                matrix_vals = [
                    [_normalize_cell_value_for_push(parsed_all.get((r1, c1)) or {}) for c1 in range(1, bound_c + 1)]
                    for r1 in range(1, bound_r + 1)
                ]
                end_col_letter = col_index_to_letter(bound_c)
                value_ranges.append({"range": f"'{sh_name}'!A1:{end_col_letter}{bound_r}", "values": matrix_vals})
            continue

        touched_sheets.append(sh_name)
        max_r = 1
        max_c = 1
        parsed_cells: Dict[Tuple[int, int], Dict[str, Any]] = {}

        for coord, c_info in cells_map.items():
            rc = parse_a1_coord(coord)
            if not rc:
                continue
            r1, c1 = rc
            if r1 > max_r:
                max_r = r1
            if c1 > max_c:
                max_c = c1
            parsed_cells[(r1, c1)] = c_info

        bound_r = max_r + 2
        bound_c = max_c + 2
        matrix_vals: List[List[Any]] = []

        for r1 in range(1, bound_r + 1):
            row_arr = []
            for c1 in range(1, bound_c + 1):
                c_info = parsed_cells.get((r1, c1))
                if not c_info:
                    row_arr.append("")
                    continue
                row_arr.append(_normalize_cell_value_for_push(c_info))
                fmt_req = _build_granular_style_request(sh_gid, r1, c1, c_info, base_info=None)
                if fmt_req:
                    format_requests.append(fmt_req)
            matrix_vals.append(row_arr)

        end_col_letter = col_index_to_letter(bound_c)
        range_a1 = f"'{sh_name}'!A1:{end_col_letter}{bound_r}"
        value_ranges.append({"range": range_a1, "values": matrix_vals})

    if value_ranges:
        sheets_svc.spreadsheets().values().batchUpdate(
            spreadsheetId=sheet_id,
            body={
                "valueInputOption": "USER_ENTERED",
                "data": value_ranges,
            }
        ).execute()

    if format_requests:
        for i in range(0, len(format_requests), 400):
            chunk = format_requests[i:i + 400]
            sheets_svc.spreadsheets().batchUpdate(
                spreadsheetId=sheet_id,
                body={"requests": chunk}
            ).execute()

    modified_time = ""
    version_str = ""
    head_rev_str: Optional[str] = None
    content_hash = ""
    try:
        meta = drive_svc.files().get(
            fileId=sheet_id,
            fields="id,name,modifiedTime,version,headRevisionId"
        ).execute()
        modified_time = meta.get("modifiedTime", "")
        version_str = str(meta.get("version", ""))
        if meta.get("headRevisionId") is not None:
            head_rev_str = str(meta["headRevisionId"])
    except Exception:
        pass
    try:
        content_hash = _fetch_gsheet_content_hash(sheet_id, sheets_svc=sheets_svc)
    except Exception:
        pass

    res: Dict[str, Any] = {
        "ok": True,
        "success": True,
        "sheetId": sheet_id,
        "id": sheet_id,
        "title": new_title or sp_meta.get("properties", {}).get("title", "Foglio Google Sheets"),
        "updatedCells": total_non_empty_cells,
        "sheetsCount": len(normalized_sheets),
        "touchedSheets": touched_sheets,
        "modifiedTime": modified_time,
        "revisionId": version_str,
        "version": version_str,
    }
    if head_rev_str is not None:
        res["headRevisionId"] = head_rev_str
    if content_hash:
        res["contentHash"] = content_hash
    return res


# ==============================================================================
# 4. CREAZIONE NUOVI DOCUMENTI & FOGLI CLOUD + DISCOVERY
# ==============================================================================

def create_gdoc(title: str) -> Dict[str, Any]:
    """Crea un nuovo Google Doc nel Cloud e lo inizializza con un contenuto strutturato."""
    _require_google_deps()
    title = (title or "Nuovo Documento Cloud Antigravity").strip()
    docs = get_docs_service()
    drive = get_drive_service(prefer_for="docs")

    created = docs.documents().create(body={"title": title}).execute()
    doc_id = created["documentId"]

    starter_html = f"""<!DOCTYPE html><html><head><meta charset="UTF-8"></head><body>
    <h1>{title}</h1>
    <p>Documento Google Docs creato tramite <b>Antigravity Back-Office Suite</b>.</p>
    <p>Modifica liberamente questo testo e premi <b>Ctrl+S</b> per sincronizzare in tempo reale sul Cloud.</p>
    </body></html>"""

    media = MediaIoBaseUpload(io.BytesIO(starter_html.encode("utf-8")), mimetype="text/html", resumable=False)
    updated = drive.files().update(
        fileId=doc_id,
        media_body=media,
        fields="id,name,modifiedTime,version"
    ).execute()

    return {
        "ok": True,
        "success": True,
        "id": doc_id,
        "docId": doc_id,
        "title": title,
        "type": "gdoc",
        "modifiedTime": updated.get("modifiedTime", ""),
        "url": f"https://docs.google.com/document/d/{doc_id}/edit",
    }


def create_gsheet(title: str) -> Dict[str, Any]:
    """Crea un nuovo Google Sheet nel Cloud con intestazione iniziale pronta all'uso."""
    _require_google_deps()
    title = (title or "Nuovo Foglio Cloud Antigravity").strip()
    sheets = get_sheets_service()

    body = {
        "properties": {"title": title},
        "sheets": [
            {
                "properties": {
                    "sheetId": 0,
                    "title": "Foglio1",
                    "gridProperties": {"rowCount": 40, "columnCount": 15, "frozenRowCount": 1},
                }
            }
        ],
    }
    created = sheets.spreadsheets().create(body=body).execute()
    sheet_id = created["spreadsheetId"]

    starter_values = [
        ["Voce / Attività", "Categoria", "Quantità", "Valore Unitario (€)", "Totale (€)"],
        ["Servizio Cloud 1", "Operativo", 10, 85, "=C2*D2"],
        ["Servizio Cloud 2", "Sviluppo", 20, 75, "=C3*D3"],
        ["TOTALE", "", "=SUM(C2:C3)", "", "=SUM(E2:E3)"],
    ]
    sheets.spreadsheets().values().update(
        spreadsheetId=sheet_id,
        range="'Foglio1'!A1:E4",
        valueInputOption="USER_ENTERED",
        body={"values": starter_values},
    ).execute()

    return {
        "ok": True,
        "success": True,
        "id": sheet_id,
        "sheetId": sheet_id,
        "title": title,
        "type": "gsheet",
        "url": f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit",
    }


def list_cloud_files(max_results: int = 40) -> Dict[str, Any]:
    """
    Elenca i Google Docs e Google Sheets recenti dell'utente su Google Drive.
    Se mancano token o librerie Google, ritorna JSON pulito {"ok": false, "error": "..."}.
    """
    cfg = load_cloud_config()
    if _IMPORT_ERROR:
        return {
            "ok": False,
            "success": False,
            "cloudAvailable": False,
            "defaultDocId": cfg.get("default_doc_id", DEFAULT_DOC_ID),
            "defaultSheetId": cfg.get("default_sheet_id", DEFAULT_SHEET_ID),
            "items": [],
            "docs": [],
            "sheets": [],
            "error": f"Dipendenze Google Cloud non disponibili: {_IMPORT_ERROR}",
        }

    try:
        drive = get_drive_service(prefer_for="drive")
    except Exception as auth_err:
        return {
            "ok": False,
            "success": False,
            "cloudAvailable": False,
            "defaultDocId": cfg.get("default_doc_id", DEFAULT_DOC_ID),
            "defaultSheetId": cfg.get("default_sheet_id", DEFAULT_SHEET_ID),
            "items": [],
            "docs": [],
            "sheets": [],
            "error": str(auth_err),
        }

    pinned = cfg.get("pinned_files", [])
    items_by_id: Dict[str, Dict[str, Any]] = {}
    ordered_ids: List[str] = []

    for p in pinned:
        pid = p.get("id")
        if pid:
            ptype = p.get("type", "gdoc")
            ptitle = p.get("title", pid)
            default_link = (
                f"https://docs.google.com/spreadsheets/d/{pid}/edit"
                if ptype == "gsheet"
                else f"https://docs.google.com/document/d/{pid}/edit"
            )
            items_by_id[pid] = {
                "id": pid,
                "title": ptitle,
                "name": ptitle,
                "fileName": ptitle,
                "type": ptype,
                "folderId": "",
                "folderName": "Il mio Drive",
                "folderUrl": "https://drive.google.com/drive/my-drive",
                "webViewLink": default_link,
                "pinned": True,
            }
            ordered_ids.append(pid)

    q = (
        "(mimeType='application/vnd.google-apps.document' or "
        "mimeType='application/vnd.google-apps.spreadsheet') and trashed=false"
    )
    res = drive.files().list(
        q=q,
        pageSize=max_results,
        orderBy="modifiedTime desc",
        fields="files(id, name, mimeType, modifiedTime, version, parents, webViewLink)",
    ).execute()

    for f in res.get("files", []):
        fid = f.get("id")
        if not fid:
            continue
        mime = f.get("mimeType", "")
        ftype = "gsheet" if "spreadsheet" in mime else "gdoc"
        fname = f.get("name", fid)
        parents = f.get("parents") or []
        parent_id = str(parents[0]).strip() if parents else ""
        folder_url = (
            f"https://drive.google.com/drive/folders/{parent_id}"
            if parent_id
            else "https://drive.google.com/drive/my-drive"
        )
        default_link = (
            f"https://docs.google.com/spreadsheets/d/{fid}/edit"
            if ftype == "gsheet"
            else f"https://docs.google.com/document/d/{fid}/edit"
        )
        entry = {
            "id": fid,
            "title": fname,
            "name": fname,
            "fileName": fname,
            "type": ftype,
            "mimeType": mime,
            "modifiedTime": f.get("modifiedTime", ""),
            "version": str(f.get("version", "")),
            "folderId": parent_id,
            "folderName": "Il mio Drive",
            "folderUrl": folder_url,
            "webViewLink": f.get("webViewLink") or default_link,
            "pinned": fid in items_by_id,
        }
        items_by_id[fid] = entry
        if fid not in ordered_ids:
            ordered_ids.append(fid)

    all_items = [items_by_id[i] for i in ordered_ids if i in items_by_id]
    docs_list = [x for x in all_items if x.get("type") == "gdoc"]
    sheets_list = [x for x in all_items if x.get("type") == "gsheet"]

    return {
        "ok": True,
        "success": True,
        "cloudAvailable": True,
        "defaultDocId": cfg.get("default_doc_id", DEFAULT_DOC_ID),
        "defaultSheetId": cfg.get("default_sheet_id", DEFAULT_SHEET_ID),
        "items": all_items,
        "docs": docs_list,
        "sheets": sheets_list,
    }


def check_metadata(file_id: str, file_type: Optional[str] = None, fast: bool = False) -> Dict[str, Any]:
    """
    Controllo rapido di version/revisionId/modifiedTime su Google Drive API (e Docs API per gdoc se non fast)
    per rilevamento conflitti push e poller SSE in background.
    """
    _require_google_deps()
    file_id = (file_id or "").strip()
    if not file_id:
        raise ValueError("file_id mancante")

    prefer = "docs" if file_type == "gdoc" else ("sheets" if file_type == "gsheet" else "drive")
    try:
        drive = get_drive_service(prefer_for=prefer)
    except Exception:
        drive = get_drive_service(prefer_for="drive")

    meta = _execute_with_backoff(lambda: drive.files().get(
        fileId=file_id,
        fields="id,name,mimeType,modifiedTime,version,headRevisionId"
    ).execute())

    mime = meta.get("mimeType", "")
    ftype = file_type or ("gsheet" if "spreadsheet" in mime else "gdoc")
    drive_version = str(meta.get("version", ""))
    rev_id = drive_version
    title = meta.get("name", "")

    if not fast and ftype == "gdoc":
        try:
            docs = get_docs_service()
            doc_info = _execute_with_backoff(lambda: docs.documents().get(
                documentId=file_id,
                fields="documentId,title,revisionId"
            ).execute())
            rev_id = doc_info.get("revisionId") or rev_id
            title = doc_info.get("title") or title
        except Exception:
            pass

    out: Dict[str, Any] = {
        "ok": True,
        "success": True,
        "id": meta.get("id", file_id),
        "title": title,
        "type": ftype,
        "modifiedTime": meta.get("modifiedTime", ""),
        "version": drive_version,
        "revisionId": rev_id,
    }
    if meta.get("headRevisionId") is not None:
        out["headRevisionId"] = str(meta["headRevisionId"])

    if ftype == "gsheet":
        try:
            content_hash = _fetch_gsheet_content_hash(file_id)
            if content_hash:
                out["contentHash"] = content_hash
        except Exception as sh_err:
            if _is_quota_http_error(sh_err):
                out["isQuotaError"] = True
                raise

    return out


# ==============================================================================
# CLI ENTRYPOINT
# ==============================================================================

def main():
    parser = argparse.ArgumentParser(description="Google Workspace Cloud Sync Engine (:3016)")
    subparsers = parser.add_subparsers(dest="command", help="Comando da eseguire")

    subparsers.add_parser("health", help="Stato server e token OAuth")
    subparsers.add_parser("list-cloud", aliases=["list"], help="Lista Google Docs e Google Sheets nel Cloud")

    p_pull_doc = subparsers.add_parser("pull-gdoc", aliases=["pull_gdoc"], help="Scarica Google Doc dal Cloud")
    p_pull_doc.add_argument("doc_id", nargs="?", default=DEFAULT_DOC_ID)

    p_push_doc = subparsers.add_parser("push-gdoc", aliases=["push_gdoc"], help="Salva HTML su Google Doc nel Cloud")
    p_push_doc.add_argument("doc_id", help="ID del Google Doc")
    p_push_doc.add_argument("--payload-file", help="File JSON o HTML con il payload")
    p_push_doc.add_argument("--title", help="Titolo opzionale del documento")

    p_pull_sheet = subparsers.add_parser("pull-gsheet", aliases=["pull_gsheet"], help="Scarica Google Sheet dal Cloud")
    p_pull_sheet.add_argument("sheet_id", nargs="?", default=DEFAULT_SHEET_ID)

    p_push_sheet = subparsers.add_parser("push-gsheet", aliases=["push_gsheet"], help="Salva modifiche su Google Sheet nel Cloud")
    p_push_sheet.add_argument("sheet_id", help="ID del Google Sheet")
    p_push_sheet.add_argument("--payload-file", help="File JSON con il payload dei fogli")
    p_push_sheet.add_argument("--baseline-file", dest="baseline_file", default=None, help="File JSON baseline per push chirurgico")

    p_create = subparsers.add_parser("create", help="Crea un nuovo Google Doc o Google Sheet")
    p_create.add_argument("--type", choices=["gdoc", "gsheet"], default="gdoc")
    p_create.add_argument("--title", required=True)

    p_meta = subparsers.add_parser("meta", help="Controlla modifiedTime e version/revisionId di un file Cloud")
    p_meta.add_argument("file_id", help="ID del file su Google Drive")
    p_meta.add_argument("--type", choices=["gdoc", "gsheet"], default=None)
    p_meta.add_argument("--fast", action="store_true", default=False, help="Esegui solo chiamata leggera a Drive API")

    args = parser.parse_args()
    cmd = (args.command or "health").replace("_", "-")
    if cmd == "list":
        cmd = "list-cloud"

    try:
        if cmd == "health":
            res = check_health()
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)

        elif cmd == "list-cloud":
            res = list_cloud_files()
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)

        elif cmd == "pull-gdoc":
            res = pull_gdoc(args.doc_id)
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)

        elif cmd == "push-gdoc":
            html_content = ""
            title = args.title
            if args.payload_file and os.path.exists(args.payload_file):
                with open(args.payload_file, "r", encoding="utf-8") as f:
                    raw = f.read()
                if args.payload_file.endswith(".json"):
                    data = json.loads(raw)
                    html_content = data.get("bodyHtml") or data.get("html") or data.get("content") or ""
                    title = title or data.get("title")
                else:
                    html_content = raw
            else:
                raw = sys.stdin.read()
                try:
                    data = json.loads(raw)
                    html_content = data.get("bodyHtml") or data.get("html") or data.get("content") or ""
                    title = title or data.get("title")
                except Exception:
                    html_content = raw

            res = push_gdoc(args.doc_id, html_content, title=title)
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)

        elif cmd == "pull-gsheet":
            res = pull_gsheet(args.sheet_id)
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)

        elif cmd == "push-gsheet":
            if args.payload_file and os.path.exists(args.payload_file):
                with open(args.payload_file, "r", encoding="utf-8") as f:
                    payload = json.load(f)
            else:
                payload = json.loads(sys.stdin.read())
            baseline_data = None
            if getattr(args, "baseline_file", None) and os.path.exists(args.baseline_file):
                try:
                    with open(args.baseline_file, "r", encoding="utf-8") as bf:
                        baseline_data = json.load(bf)
                except Exception:
                    baseline_data = None
            res = push_gsheet(args.sheet_id, payload, baseline=baseline_data)
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)

        elif cmd == "create":
            if args.type == "gsheet":
                res = create_gsheet(args.title)
            else:
                res = create_gdoc(args.title)
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)

        elif cmd == "meta":
            res = check_metadata(args.file_id, file_type=args.type, fast=args.fast)
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)

    except HttpError as he:
        err_msg = str(he)
        status_code = None
        try:
            raw_status = getattr(getattr(he, "resp", None), "status", None)
            if raw_status is not None:
                status_code = int(raw_status)
        except (ValueError, TypeError):
            status_code = None
        try:
            err_json = json.loads(he.content.decode("utf-8"))
            err_msg = err_json.get("error", {}).get("message", str(he))
        except Exception:
            pass
        print(json.dumps({
            "ok": False,
            "success": False,
            "status": status_code,
            "isQuotaError": _is_quota_http_error(he),
            "error": f"Google API Error: {err_msg}",
        }, ensure_ascii=False))
        sys.exit(1)
    except Exception as e:
        print(json.dumps({"ok": False, "success": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
