#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/nextcloud/client.py
-------------------------
Client Python WebDAV + OCS Share API per Nextcloud (Files & Cartelle).
Usa solo `requests` e standard library (zero dipendenze extra).
"""

from __future__ import annotations

import email.utils
import os
import posixpath
import re
import ssl
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

import requests
from requests.adapters import HTTPAdapter


DAV_NS = "DAV:"
OC_NS = "http://owncloud.org/ns"
NC_NS = "http://nextcloud.org/ns"

_NS_MAP = {
    "d": DAV_NS,
    "oc": OC_NS,
    "nc": NC_NS,
}

_PROPFIND_BODY = """<?xml version="1.0" encoding="UTF-8"?>
<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" xmlns:nc="http://nextcloud.org/ns">
  <d:prop>
    <d:displayname/>
    <d:getcontentlength/>
    <d:getcontenttype/>
    <d:getlastmodified/>
    <d:getetag/>
    <d:resourcetype/>
    <oc:id/>
    <oc:fileid/>
    <oc:size/>
    <oc:permissions/>
  </d:prop>
</d:propfind>
""".encode("utf-8")

_DEFAULT_CHUNK_SIZE = 65536


def _build_system_ssl_context() -> ssl.SSLContext:
    """Crea un SSLContext basato sul trust store nativo OS (+ certifi come integrazione)."""
    ctx = ssl.create_default_context()
    try:
        import certifi  # type: ignore

        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    return ctx


class _SystemTrustHTTPAdapter(HTTPAdapter):
    """HTTPAdapter per `requests` che usa il trust store di sistema invece del solo `certifi`."""

    def __init__(self, *args: Any, ssl_context: Optional[ssl.SSLContext] = None, **kwargs: Any) -> None:
        self._ssl_context = ssl_context or _build_system_ssl_context()
        super().__init__(*args, **kwargs)

    def init_poolmanager(self, *args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("ssl_context", self._ssl_context)
        return super().init_poolmanager(*args, **kwargs)

    def proxy_manager_for(self, *args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("ssl_context", self._ssl_context)
        return super().proxy_manager_for(*args, **kwargs)

    def cert_verify(self, conn: Any, url: str, verify: Any, cert: Any) -> None:
        if verify is True and (url or "").lower().startswith("https://"):
            conn.cert_reqs = "CERT_REQUIRED"
            conn.ca_certs = None
            conn.ca_cert_dir = None
            return
        if verify is False and (url or "").lower().startswith("https://"):
            unverified = ssl._create_unverified_context()
            if hasattr(conn, "conn_kw") and isinstance(conn.conn_kw, dict):
                conn.conn_kw["ssl_context"] = unverified
            else:
                conn.ssl_context = unverified
            super().cert_verify(conn, url, verify, cert)
            return
        super().cert_verify(conn, url, verify, cert)


def _create_default_session(verify_ssl: bool = True) -> requests.Session:
    sess = requests.Session()
    sess.verify = bool(verify_ssl)
    if verify_ssl:
        sess.mount("https://", _SystemTrustHTTPAdapter())
    return sess


class NextcloudError(Exception):
    """Errore generico di comunicazione o risposta Nextcloud."""


class NextcloudConfigError(NextcloudError):
    """Configurazione mancante o non valida."""


class NextcloudAuthError(NextcloudError):
    """Autenticazione fallita o permessi insufficienti (HTTP 401/403)."""


class NextcloudNotFoundError(NextcloudError):
    """Risorsa remota non trovata (HTTP 404)."""


class NextcloudConflictError(NextcloudError):
    """Conflitto su risorsa remota (es. file già esistente o HTTP 409/412)."""


def _clean_path_segments(raw_path: str) -> List[str]:
    text = (raw_path or "").replace("\\", "/").strip()
    if "\x00" in text:
        raise ValueError("Il percorso remoto contiene caratteri non validi.")
    segments: List[str] = []
    for part in text.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"Path traversal non consentito nel percorso remoto: {raw_path!r}")
        segments.append(part)
    return segments


def normalize_remote_path(path: str, base_path: str = "/") -> str:
    """Normalizza un percorso remoto Nextcloud impedendo traversal (`..`).

    Se `base_path` è diverso da `/`, viene applicato come prefisso quando `path`
    non inizia già con `base_path`.
    """
    base_segs = _clean_path_segments(base_path)
    path_segs = _clean_path_segments(path)

    if base_segs:
        if path_segs[: len(base_segs)] == base_segs:
            combined = path_segs
        else:
            combined = base_segs + path_segs
    else:
        combined = path_segs

    if not combined:
        return "/"
    return "/" + "/".join(combined)


def _strip_dav_prefix(href: str, username: str) -> str:
    """Estrae il percorso relativo alla root utente da un `href` WebDAV."""
    parsed = urllib.parse.urlsplit(href or "")
    decoded = urllib.parse.unquote(parsed.path)
    # Pattern standard Nextcloud: [...]/remote.php/dav/files/<username>/<path>
    markers = (
        f"/remote.php/dav/files/{username}",
        "/remote.php/dav/files/",
    )
    rel = decoded
    for idx, marker in enumerate(markers):
        pos = decoded.find(marker)
        if pos != -1:
            tail = decoded[pos + len(marker) :]
            if idx == 1:
                # Salta il segmento username se il nome utente nel path differisce per case/encoding
                tail = tail.lstrip("/")
                if "/" in tail:
                    tail = tail.split("/", 1)[1]
                else:
                    tail = ""
            rel = tail
            break
    rel = rel.replace("\\", "/")
    if not rel or rel == "/":
        return "/"
    rel = "/" + rel.strip("/")
    return rel


def _parse_int(value: Optional[str]) -> Optional[int]:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _parse_http_mtime(value: str) -> float:
    text = (value or "").strip()
    if not text:
        return 0.0
    try:
        return float(email.utils.parsedate_to_datetime(text).timestamp())
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _parse_multistatus(xml_bytes: bytes, username: str) -> List[Dict[str, Any]]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise NextcloudError(f"Risposta XML WebDAV non valida: {exc}") from exc

    items: List[Dict[str, Any]] = []
    for resp in root.findall("d:response", _NS_MAP):
        href_el = resp.find("d:href", _NS_MAP)
        href = (href_el.text or "").strip() if href_el is not None else ""
        rel_path = _strip_dav_prefix(href, username)

        # Cerca propstat con stato 2xx (default primo propstat se assente)
        chosen_prop = None
        for ps in resp.findall("d:propstat", _NS_MAP):
            status_el = ps.find("d:status", _NS_MAP)
            status_txt = (status_el.text or "") if status_el is not None else ""
            if " 2" in status_txt or not status_txt:
                chosen_prop = ps.find("d:prop", _NS_MAP)
                break
        if chosen_prop is None:
            continue

        res_type = chosen_prop.find("d:resourcetype", _NS_MAP)
        is_dir = res_type is not None and res_type.find("d:collection", _NS_MAP) is not None

        display_el = chosen_prop.find("d:displayname", _NS_MAP)
        name = (display_el.text or "").strip() if display_el is not None else ""
        if not name:
            name = posixpath.basename(rel_path.rstrip("/")) or "/"

        oc_size_el = chosen_prop.find("oc:size", _NS_MAP)
        content_len_el = chosen_prop.find("d:getcontentlength", _NS_MAP)
        size = _parse_int(content_len_el.text if content_len_el is not None else None)
        if size is None:
            size = _parse_int(oc_size_el.text if oc_size_el is not None else None)

        ctype_el = chosen_prop.find("d:getcontenttype", _NS_MAP)
        lastmod_el = chosen_prop.find("d:getlastmodified", _NS_MAP)
        etag_el = chosen_prop.find("d:getetag", _NS_MAP)
        fileid_el = chosen_prop.find("oc:fileid", _NS_MAP)
        ocid_el = chosen_prop.find("oc:id", _NS_MAP)
        perms_el = chosen_prop.find("oc:permissions", _NS_MAP)

        etag_val = (etag_el.text or "").strip().strip('"') if etag_el is not None else ""

        items.append(
            {
                "path": rel_path,
                "name": name,
                "is_dir": is_dir,
                "size": size if size is not None else 0,
                "content_type": (ctype_el.text or "").strip() if ctype_el is not None else ("httpd/unix-directory" if is_dir else ""),
                "last_modified": (lastmod_el.text or "").strip() if lastmod_el is not None else "",
                "etag": etag_val,
                "file_id": (fileid_el.text or "").strip() if fileid_el is not None else ((ocid_el.text or "").strip() if ocid_el is not None else ""),
                "permissions": (perms_el.text or "").strip() if perms_el is not None else "",
            }
        )
    return items


class NextcloudClient:
    """Client sincrono per operazioni WebDAV (Files) e OCS (User / Share) su Nextcloud."""

    def __init__(
        self,
        base_url: str,
        username: str,
        app_password: str,
        *,
        base_path: str = "/",
        verify_ssl: bool = True,
        timeout: int = 20,
        stream_timeout: int = 60,
        session: Optional[requests.Session] = None,
    ) -> None:
        cleaned_url = (base_url or "").strip().rstrip("/")
        if not cleaned_url:
            raise NextcloudConfigError("URL Nextcloud non configurato.")
        if not (cleaned_url.startswith("https://") or cleaned_url.startswith("http://")):
            raise NextcloudConfigError("L'URL Nextcloud deve iniziare con https:// o http://.")
        if not (username or "").strip():
            raise NextcloudConfigError("Username Nextcloud non configurato.")
        if not (app_password or ""):
            raise NextcloudConfigError("App Password Nextcloud non configurata.")

        self.base_url = cleaned_url
        self.username = username.strip()
        self.base_path = normalize_remote_path(base_path or "/", base_path="/")
        self.verify_ssl = bool(verify_ssl)
        self.timeout = max(1, int(timeout))
        self.stream_timeout = max(self.timeout, int(stream_timeout))

        self._session = session or _create_default_session(verify_ssl=self.verify_ssl)
        self._session.auth = (self.username, app_password)
        self._session.verify = self.verify_ssl

    # ------------------------------------------------------------------
    # Helper URL & HTTP
    # ------------------------------------------------------------------

    def _dav_root_url(self) -> str:
        return f"{self.base_url}/remote.php/dav/"

    def _dav_user_prefix(self) -> str:
        user_enc = urllib.parse.quote(self.username, safe="")
        return f"{self.base_url}/remote.php/dav/files/{user_enc}"

    def _dav_url(self, remote_path: str) -> Tuple[str, str]:
        norm = normalize_remote_path(remote_path, base_path=self.base_path)
        if norm == "/":
            return norm, f"{self._dav_user_prefix()}/"
        rel = norm.lstrip("/")
        encoded = urllib.parse.quote(rel, safe="/")
        return norm, f"{self._dav_user_prefix()}/{encoded}"

    def _ocs_headers(self) -> Dict[str, str]:
        return {
            "OCS-APIRequest": "true",
            "Accept": "application/json",
        }

    def _raise_for_status(self, resp: requests.Response, action: str, remote_path: str = "") -> None:
        code = int(resp.status_code)
        if 200 <= code < 300:
            return
        ctx = f" su '{remote_path}'" if remote_path else ""
        if code in (401, 403):
            raise NextcloudAuthError(
                f"Accesso negato durante {action}{ctx} (HTTP {code}). "
                "Verifica username e App Password di Nextcloud (Impostazioni → Sicurezza → Dispositivi e sessioni)."
            )
        if code == 404:
            raise NextcloudNotFoundError(f"Risorsa non trovata durante {action}{ctx} (HTTP 404).")
        if code in (409, 412):
            raise NextcloudConflictError(f"Conflitto durante {action}{ctx} (HTTP {code}).")
        raise NextcloudError(f"Errore Nextcloud durante {action}{ctx}: HTTP {code}.")

    def _request(
        self,
        method: str,
        url: str,
        *,
        action: str,
        remote_path: str = "",
        timeout: Optional[int] = None,
        allow_statuses: Tuple[int, ...] = (),
        **kwargs: Any,
    ) -> requests.Response:
        try:
            resp = self._session.request(
                method,
                url,
                timeout=timeout or self.timeout,
                verify=self.verify_ssl,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise NextcloudError(f"Errore di rete durante {action}: {type(exc).__name__}") from exc
        if int(resp.status_code) not in allow_statuses:
            self._raise_for_status(resp, action, remote_path=remote_path)
        return resp

    def _parse_ocs_json(self, resp: requests.Response, action: str) -> Dict[str, Any]:
        try:
            payload = resp.json()
        except ValueError as exc:
            raise NextcloudError(f"Risposta JSON OCS non valida durante {action}.") from exc
        ocs = payload.get("ocs") if isinstance(payload, dict) else None
        if not isinstance(ocs, dict):
            raise NextcloudError(f"Struttura OCS inattesa durante {action}.")
        meta = ocs.get("meta") if isinstance(ocs.get("meta"), dict) else {}
        status = str(meta.get("status") or "").lower()
        status_code = int(meta.get("statuscode") or 0)
        if status and status != "ok" and not (100 <= status_code < 300):
            msg = str(meta.get("message") or f"statuscode {status_code}")
            if status_code in (401, 403, 997):
                raise NextcloudAuthError(f"Autenticazione OCS fallita durante {action}: {msg}")
            if status_code == 404:
                raise NextcloudNotFoundError(f"Risorsa OCS non trovata durante {action}: {msg}")
            raise NextcloudError(f"Errore OCS durante {action}: {msg}")
        return ocs

    # ------------------------------------------------------------------
    # Connessione & Utente (OCS + WebDAV)
    # ------------------------------------------------------------------

    def test_connection(self, include_capabilities: bool = True) -> Dict[str, Any]:
        user_url = f"{self.base_url}/ocs/v2.php/cloud/user?format=json"
        resp_user = self._request("GET", user_url, action="verifica utente", headers=self._ocs_headers())
        ocs_user = self._parse_ocs_json(resp_user, "verifica utente")
        data = ocs_user.get("data") if isinstance(ocs_user.get("data"), dict) else {}
        quota = data.get("quota") if isinstance(data.get("quota"), dict) else {}

        norm_root, root_url = self._dav_url("/")
        self._request(
            "PROPFIND",
            root_url,
            action="verifica WebDAV",
            remote_path=norm_root,
            headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
            data=_PROPFIND_BODY,
        )

        version_str = ""
        if include_capabilities:
            try:
                cap_url = f"{self.base_url}/ocs/v2.php/cloud/capabilities?format=json"
                resp_cap = self._request(
                    "GET",
                    cap_url,
                    action="lettura capabilities",
                    headers=self._ocs_headers(),
                    allow_statuses=(403, 404),
                )
                if resp_cap.status_code == 200:
                    ocs_cap = self._parse_ocs_json(resp_cap, "lettura capabilities")
                    ver = ((ocs_cap.get("data") or {}).get("version") or {})
                    if isinstance(ver, dict):
                        version_str = str(ver.get("string") or "")
            except NextcloudError:
                version_str = ""

        return {
            "ok": True,
            "base_url": self.base_url,
            "base_path": self.base_path,
            "user_id": data.get("id") or self.username,
            "display_name": data.get("display-name") or data.get("displayname") or "",
            "email": data.get("email") or "",
            "quota": {
                "used": quota.get("used"),
                "free": quota.get("free"),
                "total": quota.get("total"),
                "relative": quota.get("relative"),
            },
            "version": version_str,
            "webdav_ok": True,
        }

    # ------------------------------------------------------------------
    # Files & Cartelle (WebDAV)
    # ------------------------------------------------------------------

    def stat(self, remote_path: str) -> Dict[str, Any]:
        norm, url = self._dav_url(remote_path)
        resp = self._request(
            "PROPFIND",
            url,
            action="lettura dettagli",
            remote_path=norm,
            headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
            data=_PROPFIND_BODY,
        )
        items = _parse_multistatus(resp.content, self.username)
        if not items:
            raise NextcloudNotFoundError(f"Risorsa non trovata: {norm}")
        return items[0]

    def list_dir(
        self,
        remote_path: str = "/",
        depth: int = 1,
        limit: Optional[int] = None,
        *,
        sort_by: str = "name",
        desc: bool = False,
        only: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        norm, url = self._dav_url(remote_path)
        depth_val = max(0, int(depth))
        resp = self._request(
            "PROPFIND",
            url,
            action="elenco cartella",
            remote_path=norm,
            headers={"Depth": str(depth_val), "Content-Type": "application/xml; charset=utf-8"},
            data=_PROPFIND_BODY,
        )
        raw_items = _parse_multistatus(resp.content, self.username)
        target_key = norm.rstrip("/") or "/"
        items = [it for it in raw_items if (it["path"].rstrip("/") or "/") != target_key]

        only_norm = (only or "all").strip().lower()
        if only_norm == "files":
            items = [it for it in items if not it["is_dir"]]
        elif only_norm == "dirs":
            items = [it for it in items if it["is_dir"]]

        sort_key = (sort_by or "name").strip().lower()
        if sort_key == "mtime":
            items.sort(key=lambda it: (it["name"].lower(), it["path"].lower()))
            items.sort(key=lambda it: _parse_http_mtime(it.get("last_modified", "")), reverse=bool(desc))
        elif sort_key == "size":
            items.sort(key=lambda it: (it["name"].lower(), it["path"].lower()))
            items.sort(key=lambda it: int(it.get("size") or 0), reverse=bool(desc))
        elif desc:
            items.sort(key=lambda it: (it["name"].lower(), it["path"].lower()), reverse=True)
            items.sort(key=lambda it: 0 if it["is_dir"] else 1)
        else:
            items.sort(key=lambda it: (0 if it["is_dir"] else 1, it["name"].lower(), it["path"].lower()))

        if limit is not None and limit >= 0:
            return items[:limit]
        return items

    def _search_report(self, query: str, norm_scope: str, limit: int) -> Tuple[bool, List[Dict[str, Any]]]:
        scope_href = f"/files/{self.username}" if norm_scope == "/" else f"/files/{self.username}{norm_scope}"
        safe_q = xml_escape(f"%{query}%")
        safe_scope = xml_escape(scope_href)
        body = f"""<?xml version="1.0" encoding="UTF-8"?>
<d:searchrequest xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" xmlns:nc="http://nextcloud.org/ns">
  <d:basicsearch>
    <d:select>
      <d:prop>
        <d:displayname/>
        <d:getcontentlength/>
        <d:getcontenttype/>
        <d:getlastmodified/>
        <d:getetag/>
        <d:resourcetype/>
        <oc:id/>
        <oc:fileid/>
        <oc:size/>
        <oc:permissions/>
      </d:prop>
    </d:select>
    <d:from>
      <d:scope>
        <d:href>{safe_scope}</d:href>
        <d:depth>infinity</d:depth>
      </d:scope>
    </d:from>
    <d:where>
      <d:like>
        <d:prop><d:displayname/></d:prop>
        <d:literal>{safe_q}</d:literal>
      </d:like>
    </d:where>
    <d:limit>
      <d:nresults>{max(1, int(limit))}</d:nresults>
    </d:limit>
  </d:basicsearch>
</d:searchrequest>""".encode("utf-8")

        resp = self._request(
            "REPORT",
            self._dav_root_url(),
            action="ricerca WebDAV",
            remote_path=norm_scope,
            headers={"Content-Type": "text/xml; charset=utf-8"},
            data=body,
            allow_statuses=(405, 501),
        )
        if resp.status_code in (405, 501):
            return False, []
        items = _parse_multistatus(resp.content, self.username)
        items.sort(key=lambda it: (0 if it["is_dir"] else 1, it["name"].lower(), it["path"].lower()))
        return True, items[: max(1, int(limit))]

    def _search_fallback_propfind(
        self,
        query: str,
        norm_scope: str,
        limit: int,
        max_depth: int = 3,
    ) -> List[Dict[str, Any]]:
        needle = query.lower()
        results: List[Dict[str, Any]] = []
        queue: List[Tuple[str, int]] = [(norm_scope, 0)]
        visited = {norm_scope.rstrip("/") or "/"}

        while queue and len(results) < limit:
            current_path, level = queue.pop(0)
            entries = self.list_dir(current_path, depth=1)
            for item in entries:
                if needle in item["name"].lower():
                    results.append(item)
                    if len(results) >= limit:
                        break
                if item["is_dir"] and level < max_depth:
                    key = item["path"].rstrip("/") or "/"
                    if key not in visited:
                        visited.add(key)
                        queue.append((item["path"], level + 1))
        results.sort(key=lambda it: (0 if it["is_dir"] else 1, it["name"].lower(), it["path"].lower()))
        return results[:limit]

    def search(self, query: str, remote_path: str = "/", limit: int = 50) -> List[Dict[str, Any]]:
        clean_q = (query or "").strip()
        if not clean_q:
            return []
        norm_scope = normalize_remote_path(remote_path, base_path=self.base_path)
        lim = max(1, int(limit))
        supported, items = self._search_report(clean_q, norm_scope, lim)
        if supported:
            return items
        return self._search_fallback_propfind(clean_q, norm_scope, lim, max_depth=3)

    def download(self, remote_path: str, local_dest: str | Path) -> Path:
        norm, url = self._dav_url(remote_path)
        dest = Path(local_dest).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f"{dest.name}.{os.getpid()}.tmp")

        resp = self._request(
            "GET",
            url,
            action="download file",
            remote_path=norm,
            timeout=self.stream_timeout,
            stream=True,
        )
        try:
            with tmp.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=_DEFAULT_CHUNK_SIZE):
                    if chunk:
                        fh.write(chunk)
            os.replace(tmp, dest)
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            raise
        finally:
            resp.close()
        return dest

    def upload(self, local_path: str | Path, remote_path: str, *, overwrite: bool = False) -> Dict[str, Any]:
        src = Path(local_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"File locale non trovato: {src}")
        norm, url = self._dav_url(remote_path)

        if not overwrite:
            try:
                self.stat(norm)
            except NextcloudNotFoundError:
                pass
            else:
                raise NextcloudConflictError(
                    f"Il file remoto '{norm}' esiste già. Usa overwrite=True (o --overwrite) per sostituirlo."
                )

        size = src.stat().st_size
        with src.open("rb") as fh:
            resp = self._request(
                "PUT",
                url,
                action="upload file",
                remote_path=norm,
                timeout=self.stream_timeout,
                data=fh,
            )

        etag = (resp.headers.get("ETag") or "").strip().strip('"')
        return {
            "ok": True,
            "remote_path": norm,
            "local_path": str(src),
            "size": size,
            "etag": etag,
            "status_code": int(resp.status_code),
        }

    def mkdir(self, remote_path: str, *, parents: bool = False) -> Dict[str, Any]:
        norm, url = self._dav_url(remote_path)
        if norm == "/":
            return {"ok": True, "remote_path": "/", "created": False}

        if not parents:
            resp = self._request(
                "MKCOL",
                url,
                action="creazione cartella",
                remote_path=norm,
                allow_statuses=(405,),
            )
            return {
                "ok": True,
                "remote_path": norm,
                "created": int(resp.status_code) == 201,
                "status_code": int(resp.status_code),
            }

        segments = _clean_path_segments(norm)
        created_any = False
        current = ""
        last_status = 200
        for seg in segments:
            current = f"{current}/{seg}"
            seg_url = f"{self._dav_user_prefix()}/{urllib.parse.quote(current.lstrip('/'), safe='/')}"
            resp = self._request(
                "MKCOL",
                seg_url,
                action="creazione cartella",
                remote_path=current,
                allow_statuses=(405,),
            )
            last_status = int(resp.status_code)
            if last_status == 201:
                created_any = True
        return {
            "ok": True,
            "remote_path": norm,
            "created": created_any,
            "status_code": last_status,
        }

    def move(self, src_path: str, dst_path: str, *, overwrite: bool = False) -> Dict[str, Any]:
        src_norm, src_url = self._dav_url(src_path)
        dst_norm, dst_url = self._dav_url(dst_path)
        resp = self._request(
            "MOVE",
            src_url,
            action="spostamento",
            remote_path=f"{src_norm} -> {dst_norm}",
            headers={
                "Destination": dst_url,
                "Overwrite": "T" if overwrite else "F",
            },
        )
        return {
            "ok": True,
            "src_path": src_norm,
            "dst_path": dst_norm,
            "overwrite": bool(overwrite),
            "status_code": int(resp.status_code),
        }

    def copy(self, src_path: str, dst_path: str, *, overwrite: bool = False) -> Dict[str, Any]:
        src_norm, src_url = self._dav_url(src_path)
        dst_norm, dst_url = self._dav_url(dst_path)
        resp = self._request(
            "COPY",
            src_url,
            action="copia",
            remote_path=f"{src_norm} -> {dst_norm}",
            headers={
                "Destination": dst_url,
                "Overwrite": "T" if overwrite else "F",
            },
        )
        return {
            "ok": True,
            "src_path": src_norm,
            "dst_path": dst_norm,
            "overwrite": bool(overwrite),
            "status_code": int(resp.status_code),
        }

    def delete(self, remote_path: str) -> Dict[str, Any]:
        norm, url = self._dav_url(remote_path)
        if norm == "/":
            raise NextcloudError("Impossibile eliminare la cartella radice '/'.")
        resp = self._request("DELETE", url, action="eliminazione", remote_path=norm)
        return {
            "ok": True,
            "remote_path": norm,
            "status_code": int(resp.status_code),
        }

    # ------------------------------------------------------------------
    # Condivisioni (OCS Share API v1)
    # ------------------------------------------------------------------

    def _shares_base_url(self) -> str:
        return f"{self.base_url}/ocs/v2.php/apps/files_sharing/api/v1/shares"

    def list_shares(self, remote_path: Optional[str] = None, *, subfiles: bool = False) -> List[Dict[str, Any]]:
        params: Dict[str, str] = {"format": "json"}
        if remote_path:
            params["path"] = normalize_remote_path(remote_path, base_path=self.base_path)
            if subfiles:
                params["subfiles"] = "true"
        resp = self._request(
            "GET",
            self._shares_base_url(),
            action="elenco condivisioni",
            remote_path=params.get("path", ""),
            headers=self._ocs_headers(),
            params=params,
        )
        ocs = self._parse_ocs_json(resp, "elenco condivisioni")
        data = ocs.get("data")
        if isinstance(data, list):
            return data
        return []

    def create_public_link(
        self,
        remote_path: str,
        *,
        permissions: int = 1,
        password: Optional[str] = None,
        expire_date: Optional[str] = None,
        label: Optional[str] = None,
    ) -> Dict[str, Any]:
        norm = normalize_remote_path(remote_path, base_path=self.base_path)
        form: Dict[str, Any] = {
            "path": norm,
            "shareType": 3,
            "permissions": int(permissions),
        }
        if password:
            form["password"] = password
        if expire_date:
            form["expireDate"] = expire_date.strip()
        if label:
            form["label"] = label.strip()

        resp = self._request(
            "POST",
            f"{self._shares_base_url()}?format=json",
            action="creazione link condivisione",
            remote_path=norm,
            headers=self._ocs_headers(),
            data=form,
        )
        ocs = self._parse_ocs_json(resp, "creazione link condivisione")
        data = ocs.get("data") if isinstance(ocs.get("data"), dict) else {}
        return {
            "ok": True,
            "id": data.get("id"),
            "path": data.get("path") or norm,
            "url": data.get("url") or "",
            "token": data.get("token") or "",
            "permissions": data.get("permissions", permissions),
            "expiration": data.get("expiration") or "",
            "label": data.get("label") or (label or ""),
        }

    def delete_share(self, share_id: str | int) -> Dict[str, Any]:
        sid = str(share_id).strip()
        if not sid:
            raise ValueError("share_id mancante.")
        url = f"{self._shares_base_url()}/{urllib.parse.quote(sid, safe='')}?format=json"
        resp = self._request(
            "DELETE",
            url,
            action="rimozione condivisione",
            remote_path=f"share:{sid}",
            headers=self._ocs_headers(),
        )
        self._parse_ocs_json(resp, "rimozione condivisione")
        return {"ok": True, "id": sid}


# ---------------------------------------------------------------------------
# Auto-discovery Client Desktop, Status Probe, Login Flow v2 & Path Mapping
# ---------------------------------------------------------------------------

_SENSITIVE_CFG_KEY_RE = re.compile(
    r"(?i)(password|passwd|pass|token|secret|cookie|authtype|needsauth|cacertificates|credential)"
)
_ACCOUNT_KEY_RE = re.compile(r"^(\d+)\\(.+)$")
_FOLDER_KEY_RE = re.compile(r"^Folders\\([^\\]+)\\(.+)$")


def _default_nextcloud_cfg_candidates() -> List[Path]:
    candidates: List[Path] = []
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            candidates.append(Path(appdata) / "Nextcloud" / "nextcloud.cfg")
        candidates.append(Path.home() / "AppData" / "Roaming" / "Nextcloud" / "nextcloud.cfg")
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        if xdg:
            candidates.append(Path(xdg) / "Nextcloud" / "nextcloud.cfg")
        candidates.append(Path.home() / ".config" / "Nextcloud" / "nextcloud.cfg")
        if sys.platform == "darwin":
            candidates.append(Path.home() / "Library" / "Preferences" / "Nextcloud" / "nextcloud.cfg")
    seen = set()
    unique: List[Path] = []
    for p in candidates:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def _parse_bool(value: str) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _parse_nextcloud_cfg_accounts(text: str) -> List[Dict[str, Any]]:
    """Parsa la sezione `[Accounts]` di `nextcloud.cfg` (formato INI Qt) ignorando chiavi sensibili."""
    in_accounts = False
    raw_accounts: Dict[int, Dict[str, Any]] = {}

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_accounts = line[1:-1].strip().lower() == "accounts"
            continue
        if not in_accounts or "=" not in line:
            continue

        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if _SENSITIVE_CFG_KEY_RE.search(key):
            continue

        m_acc = _ACCOUNT_KEY_RE.match(key)
        if not m_acc:
            continue
        acc_idx = int(m_acc.group(1))
        subkey = m_acc.group(2)

        acc = raw_accounts.setdefault(
            acc_idx,
            {
                "index": acc_idx,
                "url": "",
                "dav_user": "",
                "webflow_user": "",
                "username": "",
                "display_name": "",
                "server_version": "",
                "folders": {},
            },
        )

        m_fld = _FOLDER_KEY_RE.match(subkey)
        if m_fld:
            fid, fkey = m_fld.group(1), m_fld.group(2)
            fld = acc["folders"].setdefault(
                fid,
                {
                    "id": fid,
                    "local_path": "",
                    "target_path": "/",
                    "paused": False,
                    "virtual_files_mode": "off",
                    "exists": False,
                },
            )
            fkey_l = fkey.lower()
            if fkey_l == "localpath":
                cleaned = val.rstrip("/\\")
                norm_local = str(Path(cleaned)) if cleaned else ""
                fld["local_path"] = norm_local
                fld["exists"] = bool(norm_local and Path(norm_local).is_dir())
            elif fkey_l == "targetpath":
                try:
                    fld["target_path"] = normalize_remote_path(val or "/", base_path="/")
                except ValueError:
                    fld["target_path"] = "/"
            elif fkey_l == "paused":
                fld["paused"] = _parse_bool(val)
            elif fkey_l == "virtualfilesmode":
                fld["virtual_files_mode"] = val or "off"
            continue

        sk_l = subkey.lower()
        if sk_l == "url":
            acc["url"] = val.rstrip("/")
        elif sk_l == "dav_user":
            acc["dav_user"] = val
        elif sk_l == "webflow_user":
            acc["webflow_user"] = val
        elif sk_l == "displayname":
            acc["display_name"] = val
        elif sk_l == "serverversion":
            acc["server_version"] = val

    result: List[Dict[str, Any]] = []
    for idx in sorted(raw_accounts.keys()):
        acc = raw_accounts[idx]
        acc["username"] = acc["dav_user"] or acc["webflow_user"]
        folders_dict = acc["folders"]
        acc["folders"] = [folders_dict[k] for k in sorted(folders_dict.keys())]
        if acc["url"] or acc["username"] or acc["folders"]:
            result.append(acc)
    return result


def discover_desktop_clients(cfg_path: Optional[str | Path] = None) -> Dict[str, Any]:
    """Individua gli account e le cartelle sincronizzate dal client desktop Nextcloud (`nextcloud.cfg`)."""
    resolved: Optional[Path] = None
    if cfg_path:
        candidate = Path(cfg_path).expanduser()
        resolved = candidate if candidate.is_file() else None
        config_path_str = str(candidate)
    else:
        candidates = _default_nextcloud_cfg_candidates()
        config_path_str = str(candidates[0]) if candidates else ""
        for cand in candidates:
            if cand.is_file():
                resolved = cand
                config_path_str = str(cand)
                break

    if not resolved:
        return {
            "ok": True,
            "found": False,
            "config_path": config_path_str,
            "accounts": [],
        }

    text = resolved.read_text(encoding="utf-8", errors="replace")
    accounts = _parse_nextcloud_cfg_accounts(text)
    return {
        "ok": True,
        "found": True,
        "config_path": str(resolved),
        "accounts": accounts,
    }


def probe_server_status(
    base_url: str,
    *,
    verify_ssl: bool = True,
    timeout: int = 10,
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """Interroga `<base_url>/status.php` senza autenticazione."""
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned or not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        raise NextcloudConfigError("URL Nextcloud non valido (deve iniziare con https:// o http://).")

    sess = session or _create_default_session(verify_ssl=bool(verify_ssl))
    url = f"{cleaned}/status.php"
    try:
        resp = sess.request("GET", url, timeout=max(1, int(timeout)), verify=bool(verify_ssl))
    except requests.RequestException as exc:
        raise NextcloudError(f"Errore di rete durante status.php: {type(exc).__name__}") from exc

    if int(resp.status_code) != 200:
        raise NextcloudError(f"status.php ha risposto HTTP {resp.status_code}.")

    try:
        data = resp.json()
    except ValueError as exc:
        raise NextcloudError("Risposta JSON non valida da status.php.") from exc
    if not isinstance(data, dict):
        raise NextcloudError("Formato risposta status.php inatteso.")

    return {
        "ok": True,
        "base_url": cleaned,
        "installed": bool(data.get("installed", False)),
        "maintenance": bool(data.get("maintenance", False)),
        "version": str(data.get("version") or ""),
        "versionstring": str(data.get("versionstring") or ""),
        "productname": str(data.get("productname") or "Nextcloud"),
    }


def login_flow_start(
    base_url: str,
    *,
    user_agent: str = "BackOffice-Suite-Nextcloud/1.0",
    verify_ssl: bool = True,
    timeout: int = 15,
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """Avvia Nextcloud Login Flow v2 (`POST /index.php/login/v2`)."""
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned or not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        raise NextcloudConfigError("URL Nextcloud non valido (deve iniziare con https:// o http://).")

    sess = session or _create_default_session(verify_ssl=bool(verify_ssl))
    url = f"{cleaned}/index.php/login/v2"
    try:
        resp = sess.request(
            "POST",
            url,
            headers={"User-Agent": user_agent},
            timeout=max(1, int(timeout)),
            verify=bool(verify_ssl),
        )
    except requests.RequestException as exc:
        raise NextcloudError(f"Errore di rete durante avvio Login Flow v2: {type(exc).__name__}") from exc

    if int(resp.status_code) != 200:
        raise NextcloudError(f"Avvio Login Flow v2 fallito: HTTP {resp.status_code}.")

    try:
        data = resp.json()
    except ValueError as exc:
        raise NextcloudError("Risposta JSON non valida da Login Flow v2.") from exc

    poll = data.get("poll") if isinstance(data, dict) else None
    login_url = str((data or {}).get("login") or "")
    poll_endpoint = str((poll or {}).get("endpoint") or "")
    poll_token = str((poll or {}).get("token") or "")
    if not (login_url and poll_endpoint and poll_token):
        raise NextcloudError("Risposta Login Flow v2 incompleta (mancano login/endpoint/token).")

    return {
        "ok": True,
        "login_url": login_url,
        "poll_endpoint": poll_endpoint,
        "poll_token": poll_token,
    }


def login_flow_poll(
    poll_endpoint: str,
    poll_token: str,
    *,
    verify_ssl: bool = True,
    timeout: int = 15,
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """Esegue un tentativo di polling su Nextcloud Login Flow v2."""
    endpoint = (poll_endpoint or "").strip()
    token = (poll_token or "").strip()
    if not endpoint or not token:
        raise NextcloudConfigError("poll_endpoint e poll_token sono obbligatori per Login Flow v2.")

    sess = session or _create_default_session(verify_ssl=bool(verify_ssl))
    try:
        resp = sess.request(
            "POST",
            endpoint,
            data={"token": token},
            timeout=max(1, int(timeout)),
            verify=bool(verify_ssl),
        )
    except requests.RequestException as exc:
        raise NextcloudError(f"Errore di rete durante poll Login Flow v2: {type(exc).__name__}") from exc

    code = int(resp.status_code)
    if code == 404:
        return {"ok": False, "status": "pending"}
    if code != 200:
        raise NextcloudError(f"Poll Login Flow v2 fallito: HTTP {code}.")

    try:
        data = resp.json()
    except ValueError as exc:
        raise NextcloudError("Risposta JSON non valida dal poll Login Flow v2.") from exc

    server = str((data or {}).get("server") or "").rstrip("/")
    login_name = str((data or {}).get("loginName") or "")
    app_password = str((data or {}).get("appPassword") or "")
    if not (server and login_name and app_password):
        raise NextcloudError("Credenziali incomplete nella risposta Login Flow v2.")

    return {
        "ok": True,
        "status": "granted",
        "server": server,
        "login_name": login_name,
        "app_password": app_password,
    }


def map_remote_to_local(
    remote_path: str,
    local_sync_dir: str | Path,
    *,
    target_path: str = "/",
    base_path: str = "/",
) -> Optional[Path]:
    """Mappa un percorso remoto Nextcloud al percorso locale nella cartella sincronizzata."""
    if not local_sync_dir:
        return None
    sync_root = Path(local_sync_dir).expanduser().resolve()
    norm_remote = normalize_remote_path(remote_path, base_path=base_path)
    norm_target = normalize_remote_path(target_path or "/", base_path="/")

    remote_segs = _clean_path_segments(norm_remote)
    target_segs = _clean_path_segments(norm_target)
    if target_segs:
        if remote_segs[: len(target_segs)] != target_segs:
            return None
        rel_segs = remote_segs[len(target_segs) :]
    else:
        rel_segs = remote_segs

    candidate = sync_root.joinpath(*rel_segs).resolve() if rel_segs else sync_root
    try:
        candidate.relative_to(sync_root)
    except ValueError:
        return None
    return candidate


def map_local_to_remote(
    local_path: str | Path,
    local_sync_dir: str | Path,
    *,
    target_path: str = "/",
) -> Optional[str]:
    """Mappa un percorso locale dentro la cartella sincronizzata al corrispondente percorso remoto."""
    if not local_sync_dir or not local_path:
        return None
    sync_root = Path(local_sync_dir).expanduser().resolve()
    target = Path(local_path).expanduser().resolve()
    try:
        rel = target.relative_to(sync_root)
    except ValueError:
        return None

    norm_target = normalize_remote_path(target_path or "/", base_path="/")
    if str(rel) in ("", "."):
        return norm_target
    rel_posix = rel.as_posix().strip("/")
    if norm_target == "/":
        return f"/{rel_posix}"
    return f"{norm_target.rstrip('/')}/{rel_posix}"
