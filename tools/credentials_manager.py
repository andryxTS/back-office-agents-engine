#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/credentials_manager.py
----------------------------
Gestore centralizzato e cifrato delle credenziali Back-Office (`secrets.enc`)
con supporto per sync locale/Drive e cache permanente ufficiale fuori dal repository Git.

Cifratura primaria: PBKDF2-HMAC-SHA256 (600.000 iterazioni) + AES-256-GCM
(`cryptography`), con fallback puro Python (PBKDF2-HMAC-SHA256 + HMAC-SHA256
+ stream cipher CTR autenticato) se `cryptography` non è disponibile.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


_ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(_ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_ENGINE_ROOT))

try:
    from tools import workspace_paths
except ImportError:
    workspace_paths = None

try:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    _HAS_CRYPTOGRAPHY = True
except ImportError:
    _HAS_CRYPTOGRAPHY = False


VAULT_FORMAT = "backoffice-secrets-v1"
VAULT_AAD = b"backoffice-secrets-v1"
PBKDF2_ITERATIONS = 600_000
DEFAULT_DRIVE_FOLDER = "BackOffice_Credentials"
DEFAULT_VAULT_FILENAME = "secrets.enc"
DEFAULT_KEY_FILENAME = "secrets.key"
GIT_VAULT_HINT = (
    "Vault cifrato aggiornato in config/secrets.enc: "
    "esegui git commit nel repo utente privato per sincronizzare."
)
_SENSITIVE_KEY_MARKERS = ("password", "secret", "token", "api_key", "passphrase", "private_key")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sanitize_error_message(msg: str, *secrets: Optional[str]) -> str:
    sanitized = str(msg)
    candidates: List[Optional[str]] = list(secrets)
    env_key = os.environ.get("BACKOFFICE_SECRETS_KEY", "")
    if env_key:
        candidates.append(env_key)
    for sec in candidates:
        if sec and len(sec) >= 3 and sec in sanitized:
            sanitized = sanitized.replace(sec, "***")
    return sanitized


def get_engine_root() -> Path:
    if workspace_paths is not None:
        return workspace_paths.get_engine_root()
    return _ENGINE_ROOT


def get_user_config_dir(user_root: Optional[Path | str] = None) -> Path:
    if user_root is not None:
        return Path(user_root).expanduser().resolve() / "config"
    if workspace_paths is not None:
        return workspace_paths.get_user_config_dir()
    return _ENGINE_ROOT / "utente" / "config"


def get_default_vault_path(user_root: Optional[Path | str] = None) -> Path:
    return get_user_config_dir(user_root=user_root) / DEFAULT_VAULT_FILENAME


def get_default_key_file_path(user_root: Optional[Path | str] = None) -> Path:
    return get_user_config_dir(user_root=user_root) / DEFAULT_KEY_FILENAME


def get_official_config_dir() -> Path:
    if os.name != "nt":
        return Path.home() / ".config" / "backoffice"
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata).expanduser() / "backoffice"
    return Path.home() / "AppData" / "Roaming" / "backoffice"


def get_official_key_file_path() -> Path:
    return get_official_config_dir() / DEFAULT_KEY_FILENAME


def get_default_cache_path() -> Path:
    override = os.environ.get("BACKOFFICE_SECRETS_CACHE_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return get_official_config_dir() / "secrets_cache.json"


def get_gemini_mirror_cache_path() -> Path:
    return Path.home() / ".gemini" / "backoffice" / "secrets_cache.json"


def resolve_readable_cache_path(explicit: Optional[str] = None) -> Path:
    if explicit and explicit != "__DEFAULT__":
        return Path(explicit).expanduser()
    primary = get_default_cache_path()
    if primary.is_file():
        return primary
    override = os.environ.get("BACKOFFICE_SECRETS_CACHE_FILE", "").strip()
    if not override:
        mirror = get_gemini_mirror_cache_path()
        if mirror.is_file():
            return mirror
    return primary


def get_cache_search_paths() -> List[Path]:
    """
    Restituisce i percorsi di ricerca della cache credenziali in ordine di priorità:
    1. `BACKOFFICE_SECRETS_CACHE_FILE` (se impostata)
    2. Path primario OS (`get_official_config_dir() / "secrets_cache.json"`)
    3. Mirror (`~/.gemini/backoffice/secrets_cache.json`)
    """
    candidates: List[Path] = []
    override = os.environ.get("BACKOFFICE_SECRETS_CACHE_FILE", "").strip()
    if override:
        candidates.append(Path(override).expanduser())
    candidates.append(get_official_config_dir() / "secrets_cache.json")
    candidates.append(get_gemini_mirror_cache_path())

    unique: List[Path] = []
    seen: set[str] = set()
    for path in candidates:
        try:
            key = str(path.resolve())
        except OSError:
            key = str(path)
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def load_secrets_cache() -> Dict[str, Any]:
    """
    Legge il primo file cache esistente tra `get_cache_search_paths()`.
    Ritorna sempre un dizionario normalizzato `{"env": {}, "email_accounts": {}}`
    se assente o invalido, senza mai lanciare eccezioni.
    """
    empty: Dict[str, Any] = {"env": {}, "email_accounts": {}}
    for path in get_cache_search_paths():
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return empty
            env_sec = raw.get("env")
            acc_sec = raw.get("email_accounts")
            return {
                "env": dict(env_sec) if isinstance(env_sec, dict) else {},
                "email_accounts": dict(acc_sec) if isinstance(acc_sec, dict) else {},
            }
        except Exception:
            continue
    # Fallback sandbox-safe: se la cache OS (%APPDATA%) è assente o bloccata (WinError 5),
    # decifra in memoria il Vault locale nel workspace (<USER_ROOT>/config/secrets.enc + secrets.key).
    try:
        vault_path = get_default_vault_path()
        if vault_path.is_file():
            passphrase = resolve_passphrase(required=False)
            if passphrase:
                payload = load_vault(vault_path, passphrase)
                env_sec = payload.get("env")
                acc_sec = payload.get("email_accounts")
                return {
                    "env": dict(env_sec) if isinstance(env_sec, dict) else {},
                    "email_accounts": dict(acc_sec) if isinstance(acc_sec, dict) else {},
                }
    except Exception:
        pass
    return empty


def _lookup_env_or_cache(key: str, cache: Dict[str, Any]) -> Optional[str]:
    if not key:
        return None
    env_val = os.environ.get(key)
    if env_val is not None and env_val != "":
        return env_val
    cached_val = cache.get("env", {}).get(key)
    if cached_val is not None:
        s_val = str(cached_val)
        if s_val != "":
            return s_val
    return None


def get_secret(key: str, default: Optional[str] = None) -> Optional[str]:
    """
    Cerca un segreto prima in `os.environ`, poi in `load_secrets_cache()["env"]`,
    altrimenti restituisce `default` (stringhe vuote trattate come mancanti).
    """
    if not key:
        return default
    env_val = os.environ.get(key)
    if env_val is not None and env_val != "":
        return env_val
    cache = load_secrets_cache()
    val = _lookup_env_or_cache(key, cache)
    return val if val is not None else default


def _non_empty_field(obj: Optional[Dict[str, Any]], *keys: str) -> Optional[str]:
    if not isinstance(obj, dict):
        return None
    curr: Any = obj
    for k in keys:
        if not isinstance(curr, dict):
            return None
        curr = curr.get(k)
    if curr is None:
        return None
    s_val = str(curr)
    return s_val if s_val != "" else None


def get_email_account_secrets(
    alias: str,
    email: Optional[str] = None,
    password_env: Optional[str] = None,
) -> Dict[str, Optional[str]]:
    """
    Risolve i segreti di un account email (password, smtp_password, bridge_url, bridge_token)
    da variabili d'ambiente e `secrets_cache.json`.
    """
    cache = load_secrets_cache()
    accounts = cache.get("email_accounts", {})
    if not isinstance(accounts, dict):
        accounts = {}

    safe_alias = re.sub(r"[^A-Z0-9]+", "_", str(alias or "").upper()).strip("_")

    alias_acc: Optional[Dict[str, Any]] = None
    raw_alias_acc = accounts.get(alias)
    if isinstance(raw_alias_acc, dict):
        alias_acc = raw_alias_acc

    email_acc: Optional[Dict[str, Any]] = None
    norm_email = email.strip().lower() if isinstance(email, str) and email.strip() else ""
    if norm_email:
        for cfg in accounts.values():
            if not isinstance(cfg, dict):
                continue
            cfg_emails = (
                cfg.get("email"),
                cfg.get("username"),
                cfg.get("user"),
                cfg.get("address"),
            )
            if any(
                isinstance(candidate, str) and candidate.strip().lower() == norm_email
                for candidate in cfg_emails
            ):
                email_acc = cfg
                break

    # 1. password
    password: Optional[str] = None
    if password_env:
        password = _lookup_env_or_cache(password_env, cache)
    if not password and safe_alias:
        password = _lookup_env_or_cache(f"EMAIL_PASS_{safe_alias}", cache)
    if not password:
        password = (
            _non_empty_field(alias_acc, "password")
            or _non_empty_field(alias_acc, "imap", "password")
            or _non_empty_field(email_acc, "password")
            or _non_empty_field(email_acc, "imap", "password")
        )

    # 2. smtp_password
    smtp_password: Optional[str] = None
    if safe_alias:
        smtp_password = _lookup_env_or_cache(f"EMAIL_SMTP_PASS_{safe_alias}", cache)
    if not smtp_password:
        smtp_password = (
            _non_empty_field(alias_acc, "smtp_password")
            or _non_empty_field(alias_acc, "smtp", "password")
            or _non_empty_field(email_acc, "smtp_password")
            or _non_empty_field(email_acc, "smtp", "password")
        )
    if not smtp_password:
        smtp_password = password

    # 3. bridge_url
    bridge_url = (
        _non_empty_field(alias_acc, "bridge_url")
        or _non_empty_field(email_acc, "bridge_url")
        or _lookup_env_or_cache("MAIL_BRIDGE_URL", cache)
    )

    # 4. bridge_token
    bridge_token = (
        _non_empty_field(alias_acc, "bridge_token")
        or _non_empty_field(email_acc, "bridge_token")
        or _lookup_env_or_cache("MAIL_BRIDGE_TOKEN", cache)
    )

    return {
        "password": password,
        "smtp_password": smtp_password,
        "bridge_url": bridge_url,
        "bridge_token": bridge_token,
    }


def _mask_secret_value(value: str) -> str:
    length = len(value)
    if length <= 4:
        return f"*** (len={length})"
    return f"{value[:2]}...{value[-2:]} (len={length})"


def get_email_accounts_path() -> Path:
    override = os.environ.get("EMAIL_ACCOUNTS_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return get_user_config_dir() / "email_accounts.json"


def resolve_passphrase_with_source(
    key: Optional[str] = None,
    key_file: Optional[str] = None,
    user_root: Optional[Path | str] = None,
    required: bool = True,
) -> Tuple[Optional[str], str]:
    """
    Risolve la passphrase e la sorgente secondo l'ordine di priorità:
    --key > env BACKOFFICE_SECRETS_KEY > --key-file > <USER_ROOT>/config/secrets.key > OS secrets.key.
    Ritorna `(passphrase, source)` con `source` in
    {"cli", "env", "user_key_file", "os_key_file", "none"}.
    """
    if key is not None and key != "":
        return key, "cli"

    env_key = os.environ.get("BACKOFFICE_SECRETS_KEY", "")
    if env_key:
        return env_key, "env"

    if key_file:
        kf_path = Path(key_file).expanduser()
        if not kf_path.is_file():
            if not required:
                return None, "none"
            raise FileNotFoundError(f"Key file non trovato: {kf_path}")
        content = kf_path.read_text(encoding="utf-8").strip()
        if not content:
            if not required:
                return None, "none"
            raise ValueError(f"Key file vuoto: {kf_path}")
        return content, "cli"

    default_kf = get_default_key_file_path(user_root=user_root)
    if default_kf.is_file():
        try:
            content = default_kf.read_text(encoding="utf-8").strip()
            if content:
                return content, "user_key_file"
        except OSError:
            pass

    official_kf = get_official_key_file_path()
    if official_kf.is_file():
        try:
            content = official_kf.read_text(encoding="utf-8").strip()
            if content:
                return content, "os_key_file"
        except OSError:
            pass

    if not required:
        return None, "none"

    raise ValueError(
        "Chiave di cifratura non fornita. Specifica --key, imposta BACKOFFICE_SECRETS_KEY, "
        f"usa --key-file oppure crea {default_kf} o {official_kf}."
    )


def resolve_passphrase(
    key: Optional[str] = None,
    key_file: Optional[str] = None,
    user_root: Optional[Path | str] = None,
    required: bool = True,
) -> Optional[str]:
    """
    Risolve la passphrase secondo l'ordine di priorità:
    --key > env BACKOFFICE_SECRETS_KEY > --key-file > <USER_ROOT>/config/secrets.key > cache dir secrets.key.
    Se `required=False` e nessuna chiave è configurata, ritorna `None` senza eccezioni.
    """
    passphrase, _source = resolve_passphrase_with_source(
        key=key,
        key_file=key_file,
        user_root=user_root,
        required=required,
    )
    return passphrase


def _derive_key(passphrase: str, salt: bytes, iterations: int, length: int) -> bytes:
    pw_bytes = passphrase.encode("utf-8")
    if _HAS_CRYPTOGRAPHY:
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=length,
            salt=salt,
            iterations=iterations,
        )
        return kdf.derive(pw_bytes)
    return hashlib.pbkdf2_hmac("sha256", pw_bytes, salt, iterations, dklen=length)


def _ctr_xor(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Stream cipher CTR deterministico basato su SHA-256 (solo per fallback)."""
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        chunk_len = min(len(block), len(data) - offset)
        for i in range(chunk_len):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += chunk_len
        counter += 1
    return bytes(out)


def _is_portable_mode(portable: Optional[bool] = None) -> bool:
    if portable is not None:
        return bool(portable)
    return os.environ.get("BACKOFFICE_VAULT_PORTABLE", "").strip().lower() in ("1", "true", "yes")


def encrypt_payload(
    payload: Dict[str, Any],
    passphrase: str,
    portable: Optional[bool] = None,
) -> Dict[str, Any]:
    """Cifra il dizionario payload in una busta JSON versionata."""
    if not passphrase:
        raise ValueError("La passphrase non può essere vuota.")

    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    use_portable = _is_portable_mode(portable)

    if _HAS_CRYPTOGRAPHY and not use_portable:
        key = _derive_key(passphrase, salt, PBKDF2_ITERATIONS, 32)
        ciphertext = AESGCM(key).encrypt(nonce, plaintext, VAULT_AAD)
        return {
            "format": VAULT_FORMAT,
            "kdf": "pbkdf2-sha256",
            "iterations": PBKDF2_ITERATIONS,
            "cipher": "aes-256-gcm",
            "salt": base64.b64encode(salt).decode("ascii"),
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        }

    # Fallback puro Python autenticato (PBKDF2 + CTR-SHA256 + HMAC-SHA256)
    derived = _derive_key(passphrase, salt, PBKDF2_ITERATIONS, 64)
    enc_key, mac_key = derived[:32], derived[32:64]
    ciphertext = _ctr_xor(enc_key, nonce, plaintext)
    mac_input = VAULT_AAD + salt + nonce + ciphertext
    tag = hmac.new(mac_key, mac_input, hashlib.sha256).digest()
    return {
        "format": VAULT_FORMAT,
        "kdf": "pbkdf2-sha256",
        "iterations": PBKDF2_ITERATIONS,
        "cipher": "hmac-sha256-ctr-fallback",
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        "hmac": base64.b64encode(tag).decode("ascii"),
    }


def decrypt_payload(envelope: Dict[str, Any], passphrase: str) -> Dict[str, Any]:
    """Decifra una busta JSON versionata e restituisce il payload normalizzato."""
    if not isinstance(envelope, dict) or envelope.get("format") != VAULT_FORMAT:
        raise ValueError("Formato file cifrato non valido o non supportato.")

    try:
        iterations = int(envelope.get("iterations", PBKDF2_ITERATIONS))
        salt = base64.b64decode(envelope["salt"])
        nonce = base64.b64decode(envelope["nonce"])
        ciphertext = base64.b64decode(envelope["ciphertext"])
        cipher = envelope.get("cipher", "")
    except Exception as exc:
        raise ValueError(f"Intestazione vault corrotta: {exc}") from exc

    if cipher == "aes-256-gcm":
        if not _HAS_CRYPTOGRAPHY:
            raise RuntimeError(
                "Il vault è cifrato con AES-256-GCM ma il pacchetto 'cryptography' non è installato. "
                "Ripristino: esegui `pip install cryptography` in questo ambiente oppure riesporta il vault "
                "in modalità portabile da locale con `python tools/credentials_manager.py sync-up --portable` "
                "(o `BACKOFFICE_VAULT_PORTABLE=1`)."
            )
        key = _derive_key(passphrase, salt, iterations, 32)
        try:
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, VAULT_AAD)
        except Exception as exc:
            raise ValueError("Decifratura fallita: chiave errata o file corrotto.") from exc
    elif cipher == "hmac-sha256-ctr-fallback":
        try:
            tag = base64.b64decode(envelope["hmac"])
        except Exception as exc:
            raise ValueError("HMAC mancante o corrotto nel vault.") from exc
        derived = _derive_key(passphrase, salt, iterations, 64)
        enc_key, mac_key = derived[:32], derived[32:64]
        expected_tag = hmac.new(mac_key, VAULT_AAD + salt + nonce + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise ValueError("Decifratura fallita: chiave errata o integrità HMAC violata.")
        plaintext = _ctr_xor(enc_key, nonce, ciphertext)
    else:
        raise ValueError(f"Algoritmo di cifratura non supportato: {cipher}")

    try:
        data = json.loads(plaintext.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Payload decifrato non è JSON valido: {exc}") from exc

    return _normalize_payload(data)


def _normalize_payload(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict):
        data = {}
    env_sec = data.get("env")
    acc_sec = data.get("email_accounts")
    return {
        "version": int(data.get("version", 1)),
        "updated_at": str(data.get("updated_at") or _now_iso()),
        "env": dict(env_sec) if isinstance(env_sec, dict) else {},
        "email_accounts": dict(acc_sec) if isinstance(acc_sec, dict) else {},
    }


def _empty_payload() -> Dict[str, Any]:
    return {
        "version": 1,
        "updated_at": _now_iso(),
        "env": {},
        "email_accounts": {},
    }


def _atomic_write_json(path: Path, data: Dict[str, Any], restrict_permissions: bool = True) -> None:
    parent_created = not path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    if restrict_permissions and parent_created and os.name != "nt":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_sec_", suffix=".json", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        if restrict_permissions and os.name != "nt":
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        os.replace(tmp_path, path)
        if restrict_permissions and os.name != "nt":
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def load_vault(vault_path: Path, passphrase: str) -> Dict[str, Any]:
    if not vault_path.is_file():
        raise FileNotFoundError(f"Vault cifrato non trovato: {vault_path}")
    envelope = json.loads(vault_path.read_text(encoding="utf-8"))
    return decrypt_payload(envelope, passphrase)


def save_vault(
    vault_path: Path,
    payload: Dict[str, Any],
    passphrase: str,
    portable: Optional[bool] = None,
) -> None:
    normalized = _normalize_payload(payload)
    normalized["updated_at"] = _now_iso()
    envelope = encrypt_payload(normalized, passphrase, portable=portable)
    if vault_path.is_file():
        bak_path = vault_path.with_name(vault_path.name + ".bak")
        shutil.copy2(vault_path, bak_path)
        if os.name != "nt":
            try:
                os.chmod(bak_path, 0o600)
            except OSError:
                pass
    _atomic_write_json(vault_path, envelope, restrict_permissions=True)


def _write_cache_with_mirror(
    payload: Dict[str, Any],
    out_cache: Optional[Path] = None,
) -> List[Path]:
    """Scrive la cache credenziali in modo atomico (0600) aggiornando anche il mirror se applicabile."""
    normalized = _normalize_payload(payload)
    target = out_cache if out_cache is not None else get_default_cache_path()
    _atomic_write_json(target, normalized, restrict_permissions=True)
    written: List[Path] = [target]

    if out_cache is None and not os.environ.get("BACKOFFICE_SECRETS_CACHE_FILE", "").strip():
        mirror_path = get_gemini_mirror_cache_path()
        try:
            if mirror_path.resolve() != target.resolve():
                _atomic_write_json(mirror_path, normalized, restrict_permissions=True)
                written.append(mirror_path)
        except OSError:
            pass
    return written


def save_secrets_cache(
    payload: Dict[str, Any],
    out_cache: Optional[Path] = None,
) -> List[Path]:
    """Salva la cache locale delle credenziali in modo atomico (0600 + mirror OS)."""
    return _write_cache_with_mirror(payload, out_cache=out_cache)


def _sync_local_cache_if_needed(
    payload: Dict[str, Any],
    vault_path: Path,
    explicit_file: Optional[str],
    force: bool = False,
    no_sync: bool = False,
    user_root: Optional[Path | str] = None,
) -> List[Path]:
    """
    Aggiorna la cache locale se già presente (o se `force=True` via `--sync-cache`),
    a meno che `no_sync=True` (`--no-sync-cache`).
    Evita di sovrascrivere la cache globale reale quando si usa `--file <custom>` senza `--sync-cache`
    e senza `BACKOFFICE_SECRETS_CACHE_FILE`.
    """
    if no_sync:
        return []

    has_cache_override = bool(os.environ.get("BACKOFFICE_SECRETS_CACHE_FILE", "").strip())
    is_default_vault = not explicit_file
    if not is_default_vault:
        try:
            is_default_vault = vault_path.resolve() == get_default_vault_path(user_root=user_root).resolve()
        except OSError:
            is_default_vault = False

    if force:
        return save_secrets_cache(payload)

    if not (is_default_vault or has_cache_override):
        return []

    if has_cache_override:
        cache_exists = get_default_cache_path().is_file()
    else:
        cache_exists = get_default_cache_path().is_file() or get_gemini_mirror_cache_path().is_file()

    if not cache_exists:
        return []
    return save_secrets_cache(payload)


def get_vault_status(
    vault_path: Optional[Path] = None,
    key: Optional[str] = None,
    key_file: Optional[str] = None,
    user_root: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """
    Restituisce lo stato read-only del vault cifrato e della cache locale
    senza MAI esporre passphrase, chiavi o valori segreti.
    """
    target_vault = vault_path if vault_path is not None else get_default_vault_path(user_root=user_root)
    vault_exists = target_vault.is_file()
    vault_size_bytes: Optional[int] = None
    vault_sha256_prefix: Optional[str] = None
    cipher: Optional[str] = None
    iterations: Optional[int] = None

    if vault_exists:
        try:
            raw_bytes = target_vault.read_bytes()
            vault_size_bytes = len(raw_bytes)
            vault_sha256_prefix = hashlib.sha256(raw_bytes).hexdigest()[:12]
            envelope = json.loads(raw_bytes.decode("utf-8"))
            if isinstance(envelope, dict):
                raw_cipher = envelope.get("cipher")
                cipher = str(raw_cipher) if raw_cipher is not None else None
                raw_iter = envelope.get("iterations")
                if raw_iter is not None:
                    try:
                        iterations = int(raw_iter)
                    except (TypeError, ValueError):
                        iterations = None
        except Exception:
            pass

    passphrase, key_source = resolve_passphrase_with_source(
        key=key,
        key_file=key_file,
        user_root=user_root,
        required=False,
    )
    key_configured = bool(passphrase)

    cache_path = resolve_readable_cache_path()
    cache_exists = cache_path.is_file()
    norm_cache: Optional[Dict[str, Any]] = None
    cache_ready = False
    cache_keys_count: Optional[Dict[str, int]] = None
    if cache_exists:
        try:
            raw_cache = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(raw_cache, dict):
                norm_cache = _normalize_payload(raw_cache)
                cache_ready = True
                c_env_count = len(norm_cache.get("env", {}))
                c_acc_count = len(norm_cache.get("email_accounts", {}))
                cache_keys_count = {
                    "env": c_env_count,
                    "email_accounts": c_acc_count,
                    "total": c_env_count + c_acc_count,
                }
        except Exception:
            norm_cache = None
            cache_ready = False
            cache_keys_count = None

    cache_in_sync = False
    keys_count: Optional[Dict[str, int]] = None

    if vault_exists and key_configured and passphrase is not None:
        vault_payload: Optional[Dict[str, Any]] = None
        try:
            vault_payload = load_vault(target_vault, passphrase)
        except Exception:
            vault_payload = None

        if vault_payload is not None:
            env_count = len(vault_payload.get("env", {}))
            acc_count = len(vault_payload.get("email_accounts", {}))
            keys_count = {
                "env": env_count,
                "email_accounts": acc_count,
                "total": env_count + acc_count,
            }
            if norm_cache is not None:
                cache_in_sync = (
                    vault_payload.get("env", {}) == norm_cache.get("env", {})
                    and vault_payload.get("email_accounts", {}) == norm_cache.get("email_accounts", {})
                )

    return {
        "ok": True,
        "vault_path": str(target_vault),
        "vault_exists": vault_exists,
        "vault_size_bytes": vault_size_bytes,
        "vault_sha256_prefix": vault_sha256_prefix,
        "cipher": cipher,
        "iterations": iterations,
        "key_configured": key_configured,
        "key_source": key_source,
        "cache_path": str(cache_path),
        "cache_exists": cache_exists,
        "cache_ready": cache_ready,
        "cache_keys_count": cache_keys_count,
        "cache_in_sync": cache_in_sync,
        "tracked_by_git_recommended": True,
        "keys_count": keys_count,
    }


def _read_local_email_accounts(accounts_path: Path) -> Dict[str, Any]:
    if not accounts_path.is_file():
        return {}
    raw = json.loads(accounts_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "accounts" in raw and isinstance(raw["accounts"], dict):
        return {k: v for k, v in raw["accounts"].items() if isinstance(v, dict)}
    if isinstance(raw, dict):
        return {
            k: v
            for k, v in raw.items()
            if isinstance(v, dict) and not k.startswith("$")
        }
    return {}


def _collect_password_env_vars(accounts: Dict[str, Any]) -> Dict[str, str]:
    collected: Dict[str, str] = {}
    for acc in accounts.values():
        if not isinstance(acc, dict):
            continue
        candidates = [acc.get("password_env")]
        for sub_key in ("imap", "smtp"):
            sub = acc.get(sub_key)
            if isinstance(sub, dict):
                candidates.append(sub.get("password_env"))
        for var_name in candidates:
            if isinstance(var_name, str) and var_name.strip():
                val = os.environ.get(var_name.strip())
                if val:
                    collected[var_name.strip()] = val
    return collected


def mask_sensitive_data(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Restituisce una copia del payload con tutti i valori sensibili mascherati."""
    masked_env = {k: "***" for k in payload.get("env", {}).keys()}

    def _mask_dict(d: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for k, v in d.items():
            kl = k.lower()
            if isinstance(v, dict):
                out[k] = _mask_dict(v)
            elif any(m in kl for m in _SENSITIVE_KEY_MARKERS) and not kl.endswith("_env"):
                out[k] = "***" if v else ""
            else:
                out[k] = v
        return out

    raw_accounts = payload.get("email_accounts", {})
    masked_accounts = {
        name: _mask_dict(cfg) if isinstance(cfg, dict) else cfg
        for name, cfg in raw_accounts.items()
    }
    return {
        "version": payload.get("version", 1),
        "updated_at": payload.get("updated_at"),
        "env": masked_env,
        "email_accounts": masked_accounts,
    }


# ==============================================================================
# GOOGLE DRIVE SYNC HELPERS (gdrive CLI -> REST API v3 -> Diagnostica)
# ==============================================================================

def _find_drive_oauth_token() -> Optional[str]:
    """Cerca un access token OAuth valido (con refresh opzionale) per Drive API v3."""
    candidates = []
    env_tok = os.environ.get("GDRIVE_TOKEN_FILE", "").strip()
    if env_tok:
        candidates.append(Path(env_tok).expanduser())
    oauth_dir = workspace_paths.get_oauth_dir() if workspace_paths is not None else (Path.home() / ".config" / "backoffice" / "oauth")
    candidates.extend([
        get_user_config_dir() / "gdrive_token.json",
        oauth_dir / "gdrive_token.json",
        oauth_dir / "token.json",
        Path.home() / ".gemini" / "config" / "plugins" / "gdrive" / "token.json",
        Path.home() / ".gemini" / "antigravity" / "plugin_data" / "gdrive" / "token.json",
        Path.home() / ".gemini" / "antigravity" / "plugin_data" / "gcalendar" / "token.json",
    ])

    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        nested_tok = data.get("token") if isinstance(data.get("token"), dict) else {}
        scopes = str(
            data.get("scope")
            or data.get("scopes")
            or nested_tok.get("scope")
            or nested_tok.get("scopes")
            or ""
        )
        if scopes and "drive" not in scopes:
            continue
        token = data.get("access_token")
        if not token:
            if nested_tok:
                token = nested_tok.get("access_token")
            elif isinstance(data.get("token"), str):
                token = data.get("token")
        refresh = data.get("refresh_token") or nested_tok.get("refresh_token")
        client_id = data.get("client_id") or nested_tok.get("client_id")
        client_secret = data.get("client_secret") or nested_tok.get("client_secret")
        if refresh and client_id and client_secret:
            refreshed = _refresh_google_token(client_id, client_secret, refresh)
            if refreshed:
                return refreshed
        if isinstance(token, str) and token.strip():
            return token.strip()
    return None


def _refresh_google_token(client_id: str, client_secret: str, refresh_token: str) -> Optional[str]:
    body = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return payload.get("access_token")
    except Exception:
        return None


def _drive_rest_request(url: str, token: str, method: str = "GET", data: Optional[bytes] = None, content_type: Optional[str] = None) -> bytes:
    headers = {"Authorization": f"Bearer {token}"}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def _escape_drive_q(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


def _drive_rest_find_folder(token: str, folder_name: str, parent_id: Optional[str] = None) -> Optional[str]:
    escaped_name = _escape_drive_q(folder_name)
    q = f"name = '{escaped_name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    if parent_id:
        q += f" and '{_escape_drive_q(parent_id)}' in parents"
    url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode({"q": q, "fields": "files(id,name)"})
    res = json.loads(_drive_rest_request(url, token).decode("utf-8"))
    files = res.get("files") or []
    return files[0]["id"] if files else None


def _drive_rest_create_folder(token: str, folder_name: str, parent_id: Optional[str] = None) -> str:
    payload: Dict[str, Any] = {
        "name": folder_name,
        "mimeType": "application/vnd.google-apps.folder",
    }
    if parent_id:
        payload["parents"] = [parent_id]
    meta = json.dumps(payload).encode("utf-8")
    res = json.loads(
        _drive_rest_request(
            "https://www.googleapis.com/drive/v3/files?fields=id",
            token,
            method="POST",
            data=meta,
            content_type="application/json",
        ).decode("utf-8")
    )
    return res["id"]


def _drive_rest_find_file(token: str, folder_id: str, filename: str) -> Optional[str]:
    q = f"name = '{_escape_drive_q(filename)}' and '{_escape_drive_q(folder_id)}' in parents and trashed = false"
    url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode({"q": q, "fields": "files(id,name)"})
    res = json.loads(_drive_rest_request(url, token).decode("utf-8"))
    files = res.get("files") or []
    return files[0]["id"] if files else None


def _drive_rest_list_files(
    token: str,
    folder_id: str,
    include_folders: bool = True,
    page_size: int = 200,
) -> List[Dict[str, Any]]:
    q = f"'{_escape_drive_q(folder_id)}' in parents and trashed = false"
    if not include_folders:
        q += " and mimeType != 'application/vnd.google-apps.folder'"
    all_files: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    while True:
        params: Dict[str, Any] = {
            "q": q,
            "pageSize": page_size,
            "fields": "nextPageToken, files(id,name,mimeType,size,modifiedTime)",
        }
        if page_token:
            params["pageToken"] = page_token
        url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode(params)
        res = json.loads(_drive_rest_request(url, token).decode("utf-8"))
        all_files.extend(res.get("files") or [])
        page_token = res.get("nextPageToken")
        if not page_token:
            break
    return all_files


def _drive_rest_upload_to_folder(
    token: str,
    folder_id: str,
    local_file: Path,
    mime_type: Optional[str] = None,
    filename: Optional[str] = None,
) -> str:
    target_name = filename or local_file.name
    existing_id = _drive_rest_find_file(token, folder_id, target_name)
    boundary = "----BackOfficeSecretsBoundary7MA4YWxkTrZu0gW"
    metadata: Dict[str, Any] = {"name": target_name}
    if not existing_id:
        metadata["parents"] = [folder_id]

    detected_mime = mime_type or mimetypes.guess_type(target_name)[0] or "application/octet-stream"
    file_bytes = local_file.read_bytes()
    parts = [
        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8"),
        json.dumps(metadata).encode("utf-8"),
        f"\r\n--{boundary}\r\nContent-Type: {detected_mime}\r\n\r\n".encode("utf-8"),
        file_bytes,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    body = b"".join(parts)

    if existing_id:
        url = f"https://www.googleapis.com/upload/drive/v3/files/{existing_id}?uploadType=multipart&fields=id"
        method = "PATCH"
    else:
        url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id"
        method = "POST"

    res = json.loads(
        _drive_rest_request(
            url,
            token,
            method=method,
            data=body,
            content_type=f"multipart/related; boundary={boundary}",
        ).decode("utf-8")
    )
    return res["id"]


def _drive_rest_download_file_id(token: str, file_id: str, dest_file: Path) -> None:
    content = _drive_rest_request(f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media", token)
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    dest_file.write_bytes(content)


def _drive_rest_download_from_folder(
    token: str,
    folder_id: str,
    filename: str,
    dest_file: Path,
    folder_label: Optional[str] = None,
) -> None:
    file_id = _drive_rest_find_file(token, folder_id, filename)
    if not file_id:
        label = folder_label or folder_id
        raise FileNotFoundError(f"File '{filename}' non trovato in Drive/{label}.")
    _drive_rest_download_file_id(token, file_id, dest_file)


def _drive_rest_upload(token: str, folder_name: str, local_file: Path) -> str:
    folder_id = _drive_rest_find_folder(token, folder_name)
    if not folder_id:
        folder_id = _drive_rest_create_folder(token, folder_name)
    return _drive_rest_upload_to_folder(token, folder_id, local_file, mime_type="application/json")


def _drive_rest_download(token: str, folder_name: str, filename: str, dest_file: Path) -> None:
    folder_id = _drive_rest_find_folder(token, folder_name)
    if not folder_id:
        raise FileNotFoundError(f"Cartella Drive '{folder_name}' non trovata.")
    _drive_rest_download_from_folder(token, folder_id, filename, dest_file, folder_label=folder_name)


def _gdrive_subprocess_env() -> Dict[str, str]:
    """Prepara l'ambiente per la CLI `gdrive` (fix Linux VM `ANTIGRAVITY_APP_DATA_DIR`)."""
    env = os.environ.copy()
    if sys.platform.startswith("linux") and not env.get("ANTIGRAVITY_APP_DATA_DIR"):
        env["ANTIGRAVITY_APP_DATA_DIR"] = "/tmp/antigravity"
    return env


def _parse_gdrive_json_items(stdout: str) -> List[Dict[str, Any]]:
    raw = (stdout or "").strip()
    if not raw:
        return []
    parsed = json.loads(raw)
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    if isinstance(parsed, dict):
        for key in ("files", "items", "results"):
            val = parsed.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
        if parsed.get("id"):
            return [parsed]
    return []


def _gdrive_cli_find_folder(gdrive_bin: str, folder_name: str, env: Dict[str, str]) -> Tuple[Optional[str], Optional[str]]:
    proc = subprocess.run(
        [
            gdrive_bin,
            "readonly",
            "search",
            "--name-exact",
            folder_name,
            "--type",
            "folder",
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
        env=env,
    )
    if proc.returncode != 0:
        return None, f"gdrive readonly search cartella fallito: {proc.stderr.strip() or proc.stdout.strip()}"
    items = _parse_gdrive_json_items(proc.stdout)
    if not items:
        return None, None
    return str(items[0].get("id") or "") or None, None


def _gdrive_cli_find_file_in_folder(
    gdrive_bin: str,
    folder_id: str,
    filename: str,
    env: Dict[str, str],
) -> Tuple[Optional[str], Optional[str]]:
    proc = subprocess.run(
        [
            gdrive_bin,
            "readonly",
            "search",
            "--name-exact",
            filename,
            "--parent-id",
            folder_id,
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
        env=env,
    )
    if proc.returncode != 0:
        return None, f"gdrive readonly search file fallito: {proc.stderr.strip() or proc.stdout.strip()}"
    items = _parse_gdrive_json_items(proc.stdout)
    if not items:
        return None, None
    return str(items[0].get("id") or "") or None, None


def _sync_up_gdrive_cli(gdrive_bin: str, folder_name: str, local_file: Path) -> Tuple[bool, str]:
    """Cerca/crea la cartella target e aggiorna o carica il file tramite CLI `gdrive`."""
    env = _gdrive_subprocess_env()
    try:
        folder_id, err = _gdrive_cli_find_folder(gdrive_bin, folder_name, env)
        if err:
            return False, err

        if not folder_id:
            mk_proc = subprocess.run(
                [gdrive_bin, "mutate", "mkdir", folder_name, "--json"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
                env=env,
            )
            if mk_proc.returncode != 0:
                return False, f"gdrive mutate mkdir fallito: {mk_proc.stderr.strip() or mk_proc.stdout.strip()}"
            created = _parse_gdrive_json_items(mk_proc.stdout)
            folder_id = str(created[0].get("id") or "") if created else ""
            if not folder_id:
                folder_id, err = _gdrive_cli_find_folder(gdrive_bin, folder_name, env)
                if err or not folder_id:
                    return False, err or f"Impossibile risolvere l'ID della cartella '{folder_name}' appena creata."

        existing_id, err = _gdrive_cli_find_file_in_folder(gdrive_bin, folder_id, local_file.name, env)
        if err:
            return False, err

        if existing_id:
            upd_proc = subprocess.run(
                [gdrive_bin, "mutate", "update", existing_id, str(local_file), "--json"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
                env=env,
            )
            if upd_proc.returncode == 0:
                return True, f"Aggiornato '{local_file.name}' in Drive/{folder_name} via gdrive CLI (file_id={existing_id})."
            return False, f"gdrive mutate update fallito: {upd_proc.stderr.strip() or upd_proc.stdout.strip()}"

        up_proc = subprocess.run(
            [gdrive_bin, "mutate", "upload", str(local_file), "--parent", folder_id, "--json"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=env,
        )
        if up_proc.returncode == 0:
            return True, f"Caricato '{local_file.name}' in Drive/{folder_name} via gdrive CLI."
        return False, f"gdrive mutate upload fallito: {up_proc.stderr.strip() or up_proc.stdout.strip()}"
    except Exception as exc:
        return False, f"Errore esecuzione gdrive CLI: {exc}"


def _sync_down_gdrive_cli(gdrive_bin: str, folder_name: str, filename: str, dest_file: Path) -> Tuple[bool, str]:
    """Scarica `secrets.enc` usando `gdrive readonly search` + `gdrive readonly download`."""
    env = _gdrive_subprocess_env()
    try:
        folder_id, err = _gdrive_cli_find_folder(gdrive_bin, folder_name, env)
        if err:
            return False, err
        if not folder_id:
            return False, f"Cartella Drive '{folder_name}' non trovata via gdrive CLI."

        file_id, err = _gdrive_cli_find_file_in_folder(gdrive_bin, folder_id, filename, env)
        if err:
            return False, err
        if not file_id:
            return False, f"File '{filename}' non trovato in '{folder_name}' via gdrive CLI."

        dl_proc = subprocess.run(
            [gdrive_bin, "readonly", "download", file_id, "--out", str(dest_file)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=env,
        )
        if dl_proc.returncode != 0 or not dest_file.is_file():
            return False, f"gdrive readonly download fallito: {dl_proc.stderr.strip() or dl_proc.stdout.strip()}"
        return True, f"Scaricato '{filename}' da Drive/{folder_name} via gdrive CLI."
    except Exception as exc:
        return False, f"Errore gdrive CLI durante sync-down: {exc}"


# ==============================================================================
# COMANDI CLI
# ==============================================================================

def _unlock_vault_to_cache(
    vault_path: Path,
    passphrase: str,
    out_cache: Optional[Path] = None,
    source: str = "local_vault",
) -> Dict[str, Any]:
    if not vault_path.is_file():
        raise FileNotFoundError(f"Vault cifrato non trovato: {vault_path}")
    payload = load_vault(vault_path, passphrase)
    written = save_secrets_cache(payload, out_cache=out_cache)
    return {
        "ok": True,
        "source": source,
        "vault_path": str(vault_path),
        "cache_path": str(written[0]),
        "cache_paths": [str(p) for p in written],
        "env_keys_count": len(payload["env"]),
        "email_accounts_count": len(payload["email_accounts"]),
    }


def cmd_unlock(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "as_json", False))
    user_root = getattr(args, "user_root", None)
    vault_path = (
        Path(args.in_file).expanduser()
        if getattr(args, "in_file", None)
        else get_default_vault_path(user_root=user_root)
    )
    out_cache = Path(args.out_cache).expanduser() if getattr(args, "out_cache", None) else None

    try:
        passphrase = resolve_passphrase(args.key, args.key_file, user_root=user_root)
        assert passphrase is not None
        result = _unlock_vault_to_cache(
            vault_path=vault_path,
            passphrase=passphrase,
            out_cache=out_cache,
            source="local_vault",
        )
    except Exception as exc:
        err_msg = _sanitize_error_message(str(exc), getattr(args, "key", None))
        if as_json:
            print(
                json.dumps(
                    {"ok": False, "error": err_msg, "vault_path": str(vault_path)},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"[ERRORE] {err_msg}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        written = result["cache_paths"]
        mirror_msg = f" + mirror {written[1]}" if len(written) > 1 else ""
        print(
            f"[OK] Vault locale decifrato ({result['vault_path']}) -> cache {result['cache_path']}{mirror_msg} "
            f"({result['email_accounts_count']} account email, {result['env_keys_count']} variabili env)."
        )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "as_json", False))
    user_root = getattr(args, "user_root", None)
    vault_path = (
        Path(args.in_file).expanduser()
        if getattr(args, "in_file", None)
        else get_default_vault_path(user_root=user_root)
    )
    info = get_vault_status(
        vault_path=vault_path,
        key=getattr(args, "key", None),
        key_file=getattr(args, "key_file", None),
        user_root=user_root,
    )
    if as_json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    kc = info["keys_count"]
    kc_str = f"env={kc['env']}, email_accounts={kc['email_accounts']}, total={kc['total']}" if kc else "n/d"
    ckc = info.get("cache_keys_count")
    ckc_str = f"env={ckc['env']}, email_accounts={ckc['email_accounts']}, total={ckc['total']}" if ckc else "n/d"
    print(f"Vault: {info['vault_path']} (exists={info['vault_exists']}, size={info['vault_size_bytes']}, sha256={info['vault_sha256_prefix']})")
    print(f"Header: cipher={info['cipher']}, iterations={info['iterations']}")
    print(f"Key: configured={info['key_configured']} (source={info['key_source']})")
    print(f"Cache: {info['cache_path']} (exists={info['cache_exists']}, ready={info['cache_ready']}, keys={ckc_str}, in_sync={info['cache_in_sync']})")
    if info["cache_ready"] and not info["key_configured"]:
        print("State: UNLOCKED (cache pronta all'uso; nessuna passphrase richiesta per leggere le credenziali)")
    print(f"Keys: {kc_str} | tracked_by_git_recommended={info['tracked_by_git_recommended']}")
    return 0


def cmd_export_local(args: argparse.Namespace) -> int:
    user_root = getattr(args, "user_root", None)
    passphrase = resolve_passphrase(args.key, args.key_file, user_root=user_root)
    assert passphrase is not None
    out_path = Path(args.out).expanduser() if args.out else get_default_vault_path(user_root=user_root)
    accounts_path = get_email_accounts_path()

    accounts = _read_local_email_accounts(accounts_path)
    env_vars = _collect_password_env_vars(accounts)

    if out_path.is_file():
        payload = load_vault(out_path, passphrase)
        payload["env"].update(env_vars)
        payload["email_accounts"].update(accounts)
    else:
        payload = _empty_payload()
        payload["env"] = env_vars
        payload["email_accounts"] = accounts

    if args.dry_run:
        print(
            f"[DRY-RUN] Esportazione pronta (nessun file scritto): "
            f"{len(payload['email_accounts'])} account email, {len(payload['env'])} variabili env -> {out_path}"
        )
        return 0

    portable_flag = True if getattr(args, "portable", False) else None
    save_vault(out_path, payload, passphrase, portable=portable_flag)
    print(
        f"[OK] Vault cifrato salvato in {out_path} "
        f"({len(payload['email_accounts'])} account email, {len(payload['env'])} variabili env)."
    )
    return 0


def cmd_sync_up(args: argparse.Namespace) -> int:
    user_root = getattr(args, "user_root", None)
    passphrase = resolve_passphrase(args.key, args.key_file, user_root=user_root)
    assert passphrase is not None
    if args.file:
        vault_path = Path(args.file).expanduser()
        if not vault_path.is_file():
            print(f"[ERRORE] File vault specificato non trovato: {vault_path}", file=sys.stderr)
            return 1
    else:
        vault_path = get_default_vault_path(user_root=user_root)
        export_ns = argparse.Namespace(
            out=str(vault_path),
            key=passphrase,
            key_file=None,
            dry_run=False,
            portable=bool(getattr(args, "portable", False)),
            user_root=user_root,
        )
        rc = cmd_export_local(export_ns)
        if rc != 0:
            return rc

    gdrive_bin = shutil.which("gdrive")
    if gdrive_bin:
        ok, msg = _sync_up_gdrive_cli(gdrive_bin, args.folder, vault_path)
        if ok:
            print(f"[OK] {msg}")
            return 0
        cli_err = msg
    else:
        cli_err = "CLI 'gdrive' non presente nel PATH."

    token = _find_drive_oauth_token()
    if token:
        try:
            file_id = _drive_rest_upload(token, args.folder, vault_path)
            print(f"[OK] Upload Drive REST v3 completato in '{args.folder}/{vault_path.name}' (file_id={file_id}).")
            return 0
        except urllib.error.HTTPError as exc:
            print(
                f"[ERRORE] Upload Drive REST API fallito (HTTP {exc.code}). Il file locale '{vault_path}' è intatto.",
                file=sys.stderr,
            )
            return 1
        except Exception as exc:
            print(
                f"[ERRORE] Upload Drive REST API fallito: {exc}. Il file locale '{vault_path}' è intatto.",
                file=sys.stderr,
            )
            return 1

    print(
        f"[ERRORE] Impossibile eseguire sync-up su Google Drive ({cli_err} Nessun token OAuth Drive trovato). "
        f"Il file cifrato locale '{vault_path}' è stato conservato senza perdite; puoi caricarlo manualmente "
        f"nella cartella Drive '{args.folder}'.",
        file=sys.stderr,
    )
    return 1


def cmd_sync_down(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "as_json", False))
    user_root = getattr(args, "user_root", None)
    from_drive = bool(getattr(args, "from_drive", False))
    out_cache = Path(args.out_cache).expanduser() if getattr(args, "out_cache", None) else None

    try:
        passphrase = resolve_passphrase(args.key, args.key_file, user_root=user_root)
        assert passphrase is not None
    except Exception as exc:
        err_msg = _sanitize_error_message(str(exc), getattr(args, "key", None))
        if as_json:
            print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[ERRORE] {err_msg}", file=sys.stderr)
        return 1

    default_vault = get_default_vault_path(user_root=user_root)

    if args.in_file:
        src_path = Path(args.in_file).expanduser()
        if not src_path.is_file():
            err_msg = f"File sorgente cifrato non trovato: {src_path}"
            if as_json:
                print(json.dumps({"ok": False, "error": err_msg, "vault_path": str(src_path)}, ensure_ascii=False, indent=2))
            else:
                print(f"[ERRORE] {err_msg}", file=sys.stderr)
            return 1
        try:
            result = _unlock_vault_to_cache(
                vault_path=src_path,
                passphrase=passphrase,
                out_cache=out_cache,
                source="local_vault",
            )
        except Exception as exc:
            err_msg = _sanitize_error_message(str(exc), passphrase)
            if as_json:
                print(json.dumps({"ok": False, "error": err_msg, "vault_path": str(src_path)}, ensure_ascii=False, indent=2))
            else:
                print(f"[ERRORE] {err_msg}", file=sys.stderr)
            return 1
    elif not from_drive and default_vault.is_file():
        try:
            result = _unlock_vault_to_cache(
                vault_path=default_vault,
                passphrase=passphrase,
                out_cache=out_cache,
                source="local_repo_vault",
            )
        except Exception as exc:
            err_msg = _sanitize_error_message(str(exc), passphrase)
            if as_json:
                print(json.dumps({"ok": False, "error": err_msg, "vault_path": str(default_vault)}, ensure_ascii=False, indent=2))
            else:
                print(f"[ERRORE] {err_msg}", file=sys.stderr)
            return 1
    else:
        tmp_dir = Path(tempfile.mkdtemp(prefix="bo_sec_dl_"))
        tmp_enc = tmp_dir / DEFAULT_VAULT_FILENAME
        try:
            downloaded = False
            cli_err = "CLI 'gdrive' non presente nel PATH."
            gdrive_bin = shutil.which("gdrive")
            if gdrive_bin:
                ok, msg = _sync_down_gdrive_cli(gdrive_bin, args.folder, DEFAULT_VAULT_FILENAME, tmp_enc)
                if ok:
                    downloaded = True
                else:
                    cli_err = msg

            if not downloaded:
                token = _find_drive_oauth_token()
                if token:
                    _drive_rest_download(token, args.folder, DEFAULT_VAULT_FILENAME, tmp_enc)
                    downloaded = True
                else:
                    err_msg = (
                        f"Impossibile scaricare '{DEFAULT_VAULT_FILENAME}' da Drive/{args.folder} "
                        f"({cli_err} Nessun token OAuth Drive trovato). Usa --in <percorso_locale.enc> per leggere un file locale/montato."
                    )
                    if as_json:
                        print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, indent=2))
                    else:
                        print(f"[ERRORE] {err_msg}", file=sys.stderr)
                    return 1

            payload = load_vault(tmp_enc, passphrase)
            written = save_secrets_cache(payload, out_cache=out_cache)
            result = {
                "ok": True,
                "source": "google_drive",
                "vault_path": f"drive://{args.folder}/{DEFAULT_VAULT_FILENAME}",
                "cache_path": str(written[0]),
                "cache_paths": [str(p) for p in written],
                "env_keys_count": len(payload["env"]),
                "email_accounts_count": len(payload["email_accounts"]),
            }
        except Exception as exc:
            err_msg = _sanitize_error_message(str(exc), passphrase)
            if as_json:
                print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, indent=2))
            else:
                print(f"[ERRORE] {err_msg}", file=sys.stderr)
            return 1
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        written = result["cache_paths"]
        mirror_msg = f" + mirror {written[1]}" if len(written) > 1 else ""
        print(
            f"[OK] Cache permanente scritta in {result['cache_path']}{mirror_msg} "
            f"(source={result['source']}, {result['email_accounts_count']} account email, {result['env_keys_count']} variabili env)."
        )
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    raw_json_opt = getattr(args, "json_opt", None)
    json_val = getattr(args, "json_val", None)
    as_json = bool(getattr(args, "as_json", False))
    if raw_json_opt == "__AS_JSON_OUTPUT__":
        as_json = True
    elif raw_json_opt is not None:
        json_val = raw_json_opt

    user_root = getattr(args, "user_root", None)
    vault_path = Path(args.file).expanduser() if args.file else get_default_vault_path(user_root=user_root)

    try:
        passphrase = resolve_passphrase(args.key, args.key_file, user_root=user_root)
        assert passphrase is not None

        if vault_path.is_file():
            payload = load_vault(vault_path, passphrase)
        else:
            payload = _empty_payload()

        if args.section == "env":
            if args.value is not None:
                val: Any = args.value
            elif json_val is not None:
                val = json.loads(json_val)
            else:
                err_msg = "Per --section env specifica --value o --json <valore>."
                if as_json:
                    print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, indent=2))
                else:
                    print(f"[ERRORE] {err_msg}", file=sys.stderr)
                return 1
            payload["env"][args.name] = str(val)
        elif args.section == "email_accounts":
            raw_str = json_val if json_val is not None else args.value
            if raw_str is None:
                err_msg = "Per --section email_accounts specifica --json (oggetto JSON)."
                if as_json:
                    print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, indent=2))
                else:
                    print(f"[ERRORE] {err_msg}", file=sys.stderr)
                return 1
            parsed = json.loads(raw_str)
            if not isinstance(parsed, dict):
                err_msg = "Il valore per email_accounts deve essere un oggetto JSON."
                if as_json:
                    print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, indent=2))
                else:
                    print(f"[ERRORE] {err_msg}", file=sys.stderr)
                return 1
            payload["email_accounts"][args.name] = parsed

        portable_flag = True if getattr(args, "portable", False) else None
        payload["updated_at"] = _now_iso()
        save_vault(vault_path, payload, passphrase, portable=portable_flag)
        synced = _sync_local_cache_if_needed(
            payload,
            vault_path=vault_path,
            explicit_file=args.file,
            force=bool(getattr(args, "sync_cache", False)),
            no_sync=bool(getattr(args, "no_sync_cache", False)),
            user_root=user_root,
        )
    except Exception as exc:
        err_msg = _sanitize_error_message(str(exc), getattr(args, "key", None))
        if as_json:
            print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[ERRORE] {err_msg}", file=sys.stderr)
        return 1

    if as_json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "action": "set",
                    "section": args.section,
                    "name": args.name,
                    "vault_path": str(vault_path),
                    "cache_synced": bool(synced),
                    "cache_paths": [str(p) for p in synced],
                    "env_keys_count": len(payload["env"]),
                    "email_accounts_count": len(payload["email_accounts"]),
                    "git_hint": GIT_VAULT_HINT,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        cache_note = f" | cache aggiornata: {', '.join(str(p) for p in synced)}" if synced else ""
        print(f"[OK] Voce '{args.name}' salvata in '{args.section}' ({vault_path}){cache_note}.")
        print(f"[INFO] {GIT_VAULT_HINT}")
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "as_json", False))
    user_root = getattr(args, "user_root", None)
    vault_path = Path(args.file).expanduser() if args.file else get_default_vault_path(user_root=user_root)

    try:
        passphrase = resolve_passphrase(args.key, args.key_file, user_root=user_root)
        assert passphrase is not None
        payload = load_vault(vault_path, passphrase)

        section_dict = payload.get(args.section, {})
        if args.name not in section_dict:
            err_msg = f"Voce '{args.name}' non trovata nella sezione '{args.section}'."
            if as_json:
                print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, indent=2))
            else:
                print(f"[ERRORE] {err_msg}", file=sys.stderr)
            return 1

        del section_dict[args.name]
        portable_flag = True if getattr(args, "portable", False) else None
        payload["updated_at"] = _now_iso()
        save_vault(vault_path, payload, passphrase, portable=portable_flag)
        synced = _sync_local_cache_if_needed(
            payload,
            vault_path=vault_path,
            explicit_file=args.file,
            force=bool(getattr(args, "sync_cache", False)),
            no_sync=bool(getattr(args, "no_sync_cache", False)),
            user_root=user_root,
        )
    except Exception as exc:
        err_msg = _sanitize_error_message(str(exc), getattr(args, "key", None))
        if as_json:
            print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[ERRORE] {err_msg}", file=sys.stderr)
        return 1

    if as_json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "action": "remove",
                    "section": args.section,
                    "name": args.name,
                    "vault_path": str(vault_path),
                    "cache_synced": bool(synced),
                    "cache_paths": [str(p) for p in synced],
                    "env_keys_count": len(payload["env"]),
                    "email_accounts_count": len(payload["email_accounts"]),
                    "git_hint": GIT_VAULT_HINT,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        cache_note = f" | cache aggiornata: {', '.join(str(p) for p in synced)}" if synced else ""
        print(f"[OK] Voce '{args.name}' rimossa da '{args.section}' ({vault_path}){cache_note}.")
        print(f"[INFO] {GIT_VAULT_HINT}")
    return 0


def cmd_get(args: argparse.Namespace) -> int:
    val = get_secret(args.secret_key)
    found = val is not None
    display_val = _mask_secret_value(val) if (found and args.masked) else val

    if args.as_json:
        print(
            json.dumps(
                {
                    "key": args.secret_key,
                    "found": found,
                    "value": display_val,
                    "masked": bool(args.masked),
                    "length": len(val) if found else 0,
                },
                ensure_ascii=False,
            )
        )
        return 0 if found else 1

    if not found:
        print(f"[ERRORE] Chiave '{args.secret_key}' non trovata in ambiente o cache.", file=sys.stderr)
        return 1

    print(display_val)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    if args.cache is not None:
        cache_path = resolve_readable_cache_path(args.cache)
        if not cache_path.is_file():
            print(f"[ERRORE] Cache non trovata: {cache_path}", file=sys.stderr)
            return 1
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        payload = _normalize_payload(raw)
    else:
        user_root = getattr(args, "user_root", None)
        passphrase = resolve_passphrase(args.key, args.key_file, user_root=user_root)
        assert passphrase is not None
        vault_path = Path(args.file).expanduser() if args.file else get_default_vault_path(user_root=user_root)
        payload = load_vault(vault_path, passphrase)

    masked = mask_sensitive_data(payload)
    print(json.dumps(masked, ensure_ascii=False, indent=2))
    return 0


def cmd_clear_cache(args: argparse.Namespace) -> int:
    cache_path = Path(args.out_cache).expanduser() if args.out_cache else get_default_cache_path()
    removed_any = False
    if cache_path.is_file():
        cache_path.unlink()
        print(f"[OK] Cache rimossa: {cache_path}")
        removed_any = True
    if not args.out_cache and not os.environ.get("BACKOFFICE_SECRETS_CACHE_FILE", "").strip():
        mirror_path = get_gemini_mirror_cache_path()
        if mirror_path.is_file() and mirror_path.resolve() != cache_path.resolve():
            mirror_path.unlink()
            print(f"[OK] Cache mirror rimossa: {mirror_path}")
            removed_any = True
    if not removed_any:
        print(f"[OK] Nessuna cache da rimuovere ({cache_path}).")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gestore cifrato credenziali Back-Office (secrets.enc)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def _add_key_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--key", help="Passphrase di cifratura/decifratura")
        p.add_argument("--key-file", help="Percorso file contenente la passphrase")

    def _add_user_root_arg(p: argparse.ArgumentParser) -> None:
        p.add_argument("--user-root", help="Percorso esplicito della root utente (<USER_ROOT>)")

    p_unlock = sub.add_parser("unlock", help="Decifra secrets.enc locale nella cache OS permanente (zero chiamate Drive)")
    p_unlock.add_argument("--in", "--file", dest="in_file", help="Percorso file secrets.enc da decifrare")
    p_unlock.add_argument("--out-cache", help="Percorso cache permanente di destinazione")
    p_unlock.add_argument("--json", dest="as_json", action="store_true", help="Restituisce l'output in formato JSON")
    _add_user_root_arg(p_unlock)
    _add_key_args(p_unlock)

    p_status = sub.add_parser("status", help="Mostra lo stato read-only del vault e della cache senza esporre segreti")
    p_status.add_argument("--in", "--file", dest="in_file", help="Percorso file secrets.enc da ispezionare")
    p_status.add_argument("--json", dest="as_json", action="store_true", help="Restituisce l'output in formato JSON")
    _add_user_root_arg(p_status)
    _add_key_args(p_status)

    p_exp = sub.add_parser("export-local", help="Esporta email_accounts.json e password_env in secrets.enc")
    p_exp.add_argument("--out", help="Percorso file .enc di output")
    p_exp.add_argument("--dry-run", action="store_true", help="Simula senza scrivere su disco")
    p_exp.add_argument("--portable", action="store_true", help="Usa cipher portabile puro Python (Windows <-> Linux)")
    _add_user_root_arg(p_exp)
    _add_key_args(p_exp)

    p_up = sub.add_parser("sync-up", help="Esporta e carica secrets.enc su Google Drive")
    p_up.add_argument("--folder", default=DEFAULT_DRIVE_FOLDER, help="Cartella Drive destinazione")
    p_up.add_argument("--file", help="File .enc già esistente da caricare")
    p_up.add_argument("--portable", action="store_true", help="Usa cipher portabile puro Python (Windows <-> Linux)")
    _add_user_root_arg(p_up)
    _add_key_args(p_up)

    for cmd_name in ("sync-down", "pull"):
        p_dn = sub.add_parser(cmd_name, help="Decifra secrets.enc locale (Git-native) o da Drive e popola la cache permanente")
        p_dn.add_argument("--folder", default=DEFAULT_DRIVE_FOLDER, help="Cartella Drive sorgente (solo legacy/--from-drive)")
        p_dn.add_argument("--in", dest="in_file", help="Percorso locale/montato di secrets.enc")
        p_dn.add_argument("--from-drive", action="store_true", help="Forza il download legacy da Google Drive invece del vault locale")
        p_dn.add_argument("--out-cache", help="Percorso cache permanente di destinazione")
        p_dn.add_argument("--json", dest="as_json", action="store_true", help="Restituisce l'output in formato JSON")
        _add_user_root_arg(p_dn)
        _add_key_args(p_dn)

    p_get = sub.add_parser("get", help="Legge un segreto da ambiente o cache (exit 0 trovato, 1 mancante)")
    p_get.add_argument("secret_key", metavar="KEY", help="Nome della chiave segreta da leggere")
    p_get.add_argument("--masked", action="store_true", help="Maschera il valore mostrando solo primi 2 e ultimi 2 caratteri + lunghezza")
    p_get.add_argument("--json", dest="as_json", action="store_true", help="Restituisce l'output in formato JSON")

    p_set = sub.add_parser("set", help="Aggiunge o aggiorna una voce nel vault cifrato")
    p_set.add_argument("--section", required=True, choices=["env", "email_accounts"], help="Sezione target")
    p_set.add_argument("--name", required=True, help="Nome chiave o account")
    p_set.add_argument("--value", help="Valore stringa (per env)")
    p_set.add_argument(
        "--json",
        dest="json_opt",
        nargs="?",
        const="__AS_JSON_OUTPUT__",
        default=None,
        help="Senza valore: output in formato JSON; con stringa JSON: valore JSON per la voce",
    )
    p_set.add_argument("--output-json", dest="as_json", action="store_true", help="Restituisce l'output in formato JSON")
    p_set.add_argument("--file", help="Percorso file .enc")
    p_set.add_argument("--portable", action="store_true", help="Usa cipher portabile puro Python (Windows <-> Linux)")
    p_set.add_argument("--sync-cache", action="store_true", help="Aggiorna subito la cache locale anche se non ancora presente")
    p_set.add_argument("--no-sync-cache", action="store_true", help="Salta l'aggiornamento automatico della cache locale")
    _add_user_root_arg(p_set)
    _add_key_args(p_set)

    p_rm = sub.add_parser("remove", help="Rimuove una voce dal vault cifrato")
    p_rm.add_argument("--section", required=True, choices=["env", "email_accounts"], help="Sezione target")
    p_rm.add_argument("--name", required=True, help="Nome chiave o account")
    p_rm.add_argument("--file", help="Percorso file .enc")
    p_rm.add_argument("--portable", action="store_true", help="Usa cipher portabile puro Python (Windows <-> Linux)")
    p_rm.add_argument("--sync-cache", action="store_true", help="Aggiorna subito la cache locale anche se non ancora presente")
    p_rm.add_argument("--no-sync-cache", action="store_true", help="Salta l'aggiornamento automatico della cache locale")
    p_rm.add_argument("--json", dest="as_json", action="store_true", help="Restituisce l'output in formato JSON")
    _add_user_root_arg(p_rm)
    _add_key_args(p_rm)

    p_ls = sub.add_parser("list", help="Elenca le voci del vault o della cache mascherando i segreti")
    p_ls.add_argument("--file", help="Percorso file .enc")
    p_ls.add_argument("--cache", nargs="?", const="__DEFAULT__", default=None, help="Legge dalla cache permanente")
    _add_user_root_arg(p_ls)
    _add_key_args(p_ls)

    p_cc = sub.add_parser("clear-cache", help="Rimuove la cache permanente delle credenziali")
    p_cc.add_argument("--out-cache", help="Percorso cache permanente da rimuovere")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "unlock": cmd_unlock,
        "status": cmd_status,
        "export-local": cmd_export_local,
        "sync-up": cmd_sync_up,
        "sync-down": cmd_sync_down,
        "pull": cmd_sync_down,
        "get": cmd_get,
        "set": cmd_set,
        "remove": cmd_remove,
        "list": cmd_list,
        "clear-cache": cmd_clear_cache,
    }
    try:
        return dispatch[args.command](args)
    except Exception as exc:
        err_msg = _sanitize_error_message(str(exc), getattr(args, "key", None))
        if getattr(args, "as_json", False):
            print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[ERRORE] {err_msg}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
