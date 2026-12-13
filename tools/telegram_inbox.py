#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/telegram_inbox.py
-----------------------
Cassetto d'ingresso Telegram per il Back-Office con Smart Grouping temporale.

Funzionalità principali:
- Fetch live da Telegram Bot API (getUpdates + getFile) senza webhook esterni.
- Algoritmo di Smart Grouping temporale (finestra default 180s / 3 minuti):
  raggruppa messaggi di testo, foto, note vocali e documenti inviati in rapida
  sequenza dallo stesso mittente in un unico package atomico:
  Inbox_Telegram/PKG_<timestamp>_<sender_slug>/
- Generazione automatica di manifest.json per ciascun package.
- Comandi CLI per elencare, ispezionare, marcare come completato/archiviato
  e simulare la ricezione di package per test e demo.

DIRETTIVA ARCHITETTONICA PER GLI AGENTI AI (NOTE VOCALI AUDIO):
================================================================
Quando un package contiene note vocali Telegram (file 'voice_*.ogg'):
1. L'agente DEVE analizzare e trascrivere il file audio TASSATIVAMENTE tramite
   il tool nativo di lettura multimodale (`read_file` o `view_file`) sul file .ogg.
2. DIVIETO ASSOLUTO di installare o invocare librerie esterne di Speech-to-Text
   (Whisper, speech_recognition, binari ffmpeg, wrapper o script Python terzi).
   Il modello multimodale di Antigravity elabora direttamente l'audio nativo OGG
   con zero overhead di sistema, zero dipendenze locali e latenza minima.
"""

import os
import sys
import ssl
import json
import time
import shutil
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Any, Optional, Union

# Forza output UTF-8 per console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_SCRIPT_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_SCRIPT_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_REPO_ROOT))

from tools.workspace_paths import (
    get_engine_root,
    get_inbox_telegram_dir,
    get_profilo_azienda_json,
    get_system_procedures_dir,
    get_user_root,
    resolve_uri,
)

REPO_ROOT = get_engine_root()


def _resolve_profile_file() -> Path:
    """Risolve `profilo_azienda.json` dal repo utente con fallback legacy Engine."""
    engine_root = get_engine_root()
    user_profile = get_profilo_azienda_json(engine_root=engine_root)
    legacy_profile = engine_root / "config" / "profilo_azienda.json"
    return user_profile if user_profile.exists() else legacy_profile


def _extract_telegram_cfg(prof: Dict[str, Any]) -> Dict[str, Any]:
    """Legge la configurazione Telegram v2-first (`canali_comunicazione.telegram`) con fallback v1."""
    if not isinstance(prof, dict):
        return {}
    canali = prof.get("canali_comunicazione")
    if isinstance(canali, dict) and isinstance(canali.get("telegram"), dict):
        return canali["telegram"]
    fonti = prof.get("fonti_dati_percorsi")
    if isinstance(fonti, dict):
        return fonti.get("telegram_cassetto") or fonti.get("cassetto_telegram") or {}
    return {}


def _resolve_default_inbox_dir() -> Path:
    """
    Risolve dinamicamente (a runtime, rispettando `BACKOFFICE_USER_DIR` e `BACKOFFICE_ENGINE_DIR`)
    la directory canonica del cassetto Telegram:
    1. Se in `profilo_azienda.json` è presente `percorso_inbox` con prefisso `runtime://` o `user://`,
       lo risolve tramite `workspace_paths.resolve_uri()`.
    2. Altrimenti usa il default canonico `workspace_paths.get_inbox_telegram_dir()`
       (`<USER_ROOT>/runtime/inbox_telegram`).
    """
    engine_root = get_engine_root()
    profile_file = _resolve_profile_file()
    if profile_file.exists():
        try:
            with open(profile_file, "r", encoding="utf-8") as pf:
                prof = json.load(pf)
            tg_cfg = _extract_telegram_cfg(prof)
            raw_inbox = tg_cfg.get("percorso_inbox")
            if isinstance(raw_inbox, str):
                cleaned = raw_inbox.strip()
                if cleaned.startswith(("runtime://", "user://")):
                    return resolve_uri(cleaned, engine_root=engine_root)
        except Exception:
            pass
    return get_inbox_telegram_dir(engine_root=engine_root)


def _resolve_inbox_dir_arg(inbox_dir: Optional[Union[str, Path]]) -> Path:
    """Risolve un override `--inbox-dir` / `inbox_dir` (supportando `runtime://`, `user://`, ecc.) o il default dinamico."""
    if not inbox_dir:
        return _resolve_default_inbox_dir()
    if isinstance(inbox_dir, str):
        cleaned = inbox_dir.strip()
        if cleaned.startswith(("runtime://", "user://", "work://", "nas://")):
            return resolve_uri(cleaned, engine_root=get_engine_root())
        return Path(cleaned)
    return Path(inbox_dir)


DEFAULT_INBOX_DIR = _resolve_default_inbox_dir()


def get_telegram_token(custom_token: Optional[str] = None) -> Optional[str]:
    """Recupera il token Telegram da argomento, env, .env, Registro Utente Windows, Vault / secrets_cache o profilo_azienda.json."""
    if custom_token:
        return custom_token.strip()

    # Determina eventuale nome variabile env personalizzata da profilo_azienda.json (v2-first + fallback v1)
    env_keys = ["TELEGRAM_BOT_TOKEN"]
    profile_file = _resolve_profile_file()
    if profile_file.exists():
        try:
            with open(profile_file, "r", encoding="utf-8") as pf:
                prof = json.load(pf)
            tg_cfg = _extract_telegram_cfg(prof)
            custom_env_key = tg_cfg.get("bot_token_env")
            if custom_env_key and custom_env_key not in env_keys:
                env_keys.insert(0, custom_env_key)
            direct_tok = tg_cfg.get("bot_token")
            if direct_tok and direct_tok not in ("[NON CONFIGURATO]", "NON CONFIGURATO", ""):
                return str(direct_tok).strip()
        except Exception:
            pass

    # 1. Variabili d'ambiente processo corrente
    for k in env_keys:
        token = os.environ.get(k)
        if token and token.strip():
            return token.strip()

    # 2. File .env locale (<USER_ROOT>/config/.env fuori dall'Engine)
    from tools.workspace_paths import get_user_config_dir as _get_user_config_dir
    env_candidates = [
        _get_user_config_dir(engine_root=REPO_ROOT) / ".env",
    ]
    for env_file in env_candidates:
        if env_file.exists():
            try:
                with open(env_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        k, val = line.split("=", 1)
                        if k.strip() in env_keys:
                            val = val.strip().strip('"').strip("'")
                            if val:
                                return val
            except Exception:
                pass

    # 3. Fallback Registro Utente Windows (HKCU\Environment) per nuove variabili appena salvate
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg_key:
                for k in env_keys:
                    try:
                        val, _ = winreg.QueryValueEx(reg_key, k)
                        if val and str(val).strip():
                            return str(val).strip()
                    except FileNotFoundError:
                        continue
        except Exception:
            pass

    # 4. Vault cifrato / secrets_cache.json (salvato da Installer Step 5j o credentials_manager)
    try:
        from tools.credentials_manager import get_secret as _get_vault_secret
        for k in env_keys:
            val = _get_vault_secret(k)
            if val and str(val).strip():
                return str(val).strip()
    except Exception:
        pass

    return None


def save_token_to_env(token: str, env_key: str = "TELEGRAM_BOT_TOKEN") -> Path:
    """Salva o aggiorna TELEGRAM_BOT_TOKEN in <USER_ROOT>/config/.env (fuori dall'Engine, gitignored)."""
    from tools.workspace_paths import get_user_config_dir as _get_user_config_dir
    clean_tok = token.strip()
    env_file = _get_user_config_dir(engine_root=REPO_ROOT) / ".env"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    lines: List[str] = []
    found = False
    if env_file.exists():
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped.startswith(f"{env_key}="):
                    lines.append(f'{env_key}="{clean_tok}"\n')
                    found = True
                else:
                    lines.append(line if line.endswith("\n") else line + "\n")
    if not found:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(f'{env_key}="{clean_tok}"\n')
    with open(env_file, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return env_file


def _build_ssl_context() -> ssl.SSLContext:
    """Crea un SSLContext resiliente su Windows usando certifi se disponibile."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def verify_bot_token(token: Optional[str] = None) -> Dict[str, Any]:
    """Interroga l'endpoint Telegram getMe per verificare la validità del token e restituire i metadati del Bot."""
    bot_token = get_telegram_token(token)
    if not bot_token:
        raise ValueError(
            "Token Telegram non trovato. Passa --token <TOKEN> oppure salvalo in .env con 'set-token'."
        )
    api_url = f"https://api.telegram.org/bot{bot_token}/getMe"
    req = urllib.request.Request(api_url, headers={"User-Agent": "AntigravityBackOffice/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10, context=_build_ssl_context()) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as he:
        raise RuntimeError(f"Token rifiutato da Telegram (HTTP {he.code}): verifica che il token di @BotFather sia corretto.")
    except Exception as e:
        raise RuntimeError(f"Errore connessione a Telegram API (getMe): {e}")

    if not data.get("ok"):
        raise RuntimeError(f"Risposta getMe non valida: {data}")

    bot_info = data.get("result", {})
    username = bot_info.get("username", "")
    return {
        "ok": True,
        "bot_id": bot_info.get("id"),
        "first_name": bot_info.get("first_name", ""),
        "username": f"@{username}" if username else "",
        "raw_username": username,
        "t_me_link": f"https://t.me/{username}" if username else "",
        "can_join_groups": bot_info.get("can_join_groups", False),
        "can_read_all_group_messages": bot_info.get("can_read_all_group_messages", False),
    }


def sanitize_slug(name: str) -> str:
    """Trasforma un nome in uno slug sicuro per nomi file/cartelle."""
    safe = "".join(c if (c.isalnum() or c in ("-", "_")) else "_" for c in name)
    safe = "_".join(filter(None, safe.split("_")))
    return safe or "mittente"


class TelegramInboxManager:
    def __init__(self, inbox_dir: Optional[Union[str, Path]] = None):
        self.inbox_dir = _resolve_inbox_dir_arg(inbox_dir)
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.archive_dir = self.inbox_dir / "Archivio"
        self.offset_file = self.inbox_dir / ".offset.json"

    def get_last_offset(self) -> int:
        """Legge l'ultimo update_id memorizzato."""
        if self.offset_file.exists():
            try:
                with open(self.offset_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return int(data.get("last_update_id", 0))
            except Exception:
                return 0
        return 0

    def set_last_offset(self, offset: int) -> None:
        """Aggiorna l'ultimo update_id memorizzato."""
        try:
            with open(self.offset_file, "w", encoding="utf-8") as f:
                json.dump({"last_update_id": offset, "updated_at": datetime.now().isoformat()}, f, indent=2)
        except Exception as e:
            print(f"[WARN] Impossibile salvare offset: {e}", file=sys.stderr)

    @staticmethod
    def group_raw_messages(raw_messages: List[Dict[str, Any]], window_seconds: int = 180) -> List[List[Dict[str, Any]]]:
        """
        Algoritmo di Smart Grouping Temporale:
        Raggruppa i messaggi dello stesso mittente (sender_id) inviati entro
        una finestra mobile di window_seconds (default 180s / 3 minuti).
        """
        if not raw_messages:
            return []

        # Ordina per timestamp crescente
        sorted_msgs = sorted(raw_messages, key=lambda m: m.get("date", 0))
        grouped: List[List[Dict[str, Any]]] = []

        for msg in sorted_msgs:
            sender_id = str(msg.get("sender_id", msg.get("from", {}).get("id", "unknown")))
            msg_date = msg.get("date", 0)
            if isinstance(msg_date, (int, float)):
                pass
            elif isinstance(msg_date, str):
                try:
                    dt = datetime.fromisoformat(msg_date.replace("Z", "+00:00"))
                    msg_date = dt.timestamp()
                except Exception:
                    msg_date = time.time()
            else:
                msg_date = time.time()

            matched_group = None
            for grp in reversed(grouped):
                grp_sender = str(grp[0].get("sender_id", grp[0].get("from", {}).get("id", "unknown")))
                if grp_sender == sender_id:
                    last_msg_date = grp[-1].get("_norm_date", 0)
                    if (msg_date - last_msg_date) <= window_seconds:
                        matched_group = grp
                        break

            msg["_norm_date"] = msg_date
            if matched_group is not None:
                matched_group.append(msg)
            else:
                grouped.append([msg])

        return grouped

    def create_package(self,
                       sender_name: str,
                       sender_id: str,
                       sender_username: Optional[str] = None,
                       messages: Optional[List[str]] = None,
                       files_data: Optional[List[Dict[str, Any]]] = None,
                       status: str = "pending",
                       window_start: Optional[datetime] = None,
                       window_end: Optional[datetime] = None,
                       notes: str = "") -> Dict[str, Any]:
        """
        Crea fisicamente un package PKG_<timestamp>_<sender_slug> su disco
        con file allegati e manifest.json.
        """
        now = datetime.now()
        start_dt = window_start or now
        end_dt = window_end or now

        ts_str = start_dt.strftime("%Y%m%d_%H%M%S")
        sender_slug = sanitize_slug(sender_username or sender_name or sender_id)
        pkg_id = f"PKG_{ts_str}_{sender_slug}"

        pkg_dir = self.inbox_dir / pkg_id
        counter = 1
        while pkg_dir.exists():
            pkg_id = f"PKG_{ts_str}_{sender_slug}_{counter}"
            pkg_dir = self.inbox_dir / pkg_id
            counter += 1

        pkg_dir.mkdir(parents=True, exist_ok=True)

        messages_list = messages or []
        combined_text = "\n".join(messages_list)

        file_names: List[str] = []
        file_details: List[Dict[str, Any]] = []

        if files_data:
            for item in files_data:
                fname = item.get("filename") or "allegato.bin"
                # Rendi univoco il nome file nel package
                dest_path = pkg_dir / fname
                c = 1
                base_stem = dest_path.stem
                base_suffix = dest_path.suffix
                while dest_path.exists():
                    fname = f"{base_stem}_{c}{base_suffix}"
                    dest_path = pkg_dir / fname
                    c += 1

                content = item.get("content")
                src_path = item.get("source_path")
                ftype = item.get("type", "attachment")

                if content is not None:
                    if isinstance(content, str):
                        with open(dest_path, "w", encoding="utf-8") as f:
                            f.write(content)
                    else:
                        with open(dest_path, "wb") as f:
                            f.write(content)
                elif src_path and Path(src_path).exists():
                    shutil.copy2(src_path, dest_path)
                else:
                    # File fittizio / placeholder
                    with open(dest_path, "w", encoding="utf-8") as f:
                        f.write(f"Contenuto simulato per {fname}\n")

                file_size = dest_path.stat().st_size if dest_path.exists() else 0
                file_names.append(fname)
                file_details.append({
                    "filename": fname,
                    "type": ftype,
                    "size_bytes": file_size,
                    "rel_path": str(dest_path.relative_to(self.inbox_dir))
                })

        manifest = {
            "package_id": pkg_id,
            "sender_id": str(sender_id),
            "sender_username": sender_username or "",
            "sender_name": sender_name,
            "timestamp": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "window_start": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "window_end": end_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "status": status,  # "pending", "processed", "archived", "DA_SMISTARE"
            "messages_count": len(messages_list),
            "messages": messages_list,
            "combined_text": combined_text,
            "files": file_names,
            "file_details": file_details,
            "notes": notes,
            "created_at": now.isoformat()
        }

        manifest_path = pkg_dir / "manifest.json"
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)

        return manifest

    def list_packages(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """Elenca tutti i package presenti in Inbox_Telegram (e Archivio)."""
        packages = []
        dirs_to_check = [self.inbox_dir]
        if self.archive_dir.exists():
            dirs_to_check.append(self.archive_dir)

        for base_dir in dirs_to_check:
            for item in base_dir.iterdir():
                if item.is_dir() and item.name.startswith("PKG_"):
                    manifest_file = item / "manifest.json"
                    if manifest_file.exists():
                        try:
                            with open(manifest_file, "r", encoding="utf-8") as f:
                                data = json.load(f)
                                data["_dir"] = str(item)
                                # Filtro stato
                                if status:
                                    st_norm = status.lower()
                                    pkg_st = str(data.get("status", "")).lower()
                                    if st_norm in ("pending", "da_smistare") and pkg_st in ("pending", "da_smistare"):
                                        packages.append(data)
                                    elif st_norm == pkg_st:
                                        packages.append(data)
                                    elif status == "TUTTI":
                                        packages.append(data)
                                else:
                                    packages.append(data)
                        except Exception as e:
                            print(f"[WARN] Errore lettura manifest in {item.name}: {e}", file=sys.stderr)

        # Ordina per timestamp decrescente
        packages.sort(key=lambda p: p.get("created_at") or p.get("timestamp") or "", reverse=True)
        return packages

    def inspect_package(self, package_id_or_name: str) -> Optional[Dict[str, Any]]:
        """Restituisce il manifest di un package per ID o nome cartella."""
        clean_name = Path(package_id_or_name).name
        # Cerca prima in inbox, poi in archivio
        candidates = [
            self.inbox_dir / clean_name / "manifest.json",
            self.archive_dir / clean_name / "manifest.json"
        ]
        for c in candidates:
            if c.exists():
                try:
                    with open(c, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        data["_manifest_path"] = str(c)
                        data["_dir"] = str(c.parent)
                        return data
                except Exception as e:
                    print(f"[ERROR] Impossibile leggere {c}: {e}", file=sys.stderr)
                    return None
        return None

    def mark_done(self, package_id_or_name: str, note: Optional[str] = None, archive: bool = False) -> Dict[str, Any]:
        """Aggiorna lo stato del package a 'processed' o 'archived'."""
        info = self.inspect_package(package_id_or_name)
        if not info:
            raise FileNotFoundError(f"Package '{package_id_or_name}' non trovato.")

        manifest_path = Path(info["_manifest_path"])
        pkg_dir = manifest_path.parent

        info["status"] = "archived" if archive else "processed"
        info["processed_at"] = datetime.now().isoformat()
        if note:
            existing_notes = info.get("notes", "")
            info["notes"] = f"{existing_notes}\n{note}".strip()

        # Rimuovi metadati interni prima di salvare
        dir_to_save = pkg_dir
        info_to_save = {k: v for k, v in info.items() if not k.startswith("_")}

        if archive and pkg_dir.parent != self.archive_dir:
            self.archive_dir.mkdir(parents=True, exist_ok=True)
            dest_dir = self.archive_dir / pkg_dir.name
            if dest_dir.exists():
                shutil.rmtree(dest_dir)
            shutil.move(str(pkg_dir), str(dest_dir))
            dir_to_save = dest_dir
            manifest_path = dir_to_save / "manifest.json"

        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(info_to_save, f, indent=2, ensure_ascii=False)

        info_to_save["_dir"] = str(dir_to_save)
        return info_to_save

    def fetch_live_updates(
        self,
        token: Optional[str] = None,
        window_seconds: int = 180,
        poll_timeout: int = 10,
        allowed_senders: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Scarica gli update tramite Telegram Bot API getUpdates,
        effettua lo Smart Grouping e crea i package in Inbox_Telegram.
        """
        bot_token = get_telegram_token(token)
        if not bot_token:
            raise ValueError(
                "Token Telegram non configurato. Imposta TELEGRAM_BOT_TOKEN nel file .env (o usa 'set-token') o come variabile d'ambiente."
            )

        # Carica eventuale whitelist mittenti da profilo_azienda.json se non passata da CLI
        if allowed_senders is None:
            profile_file = _resolve_profile_file()
            if profile_file.exists():
                try:
                    with open(profile_file, "r", encoding="utf-8") as pf:
                        prof = json.load(pf)
                    tg_cfg = _extract_telegram_cfg(prof)
                    cfg_allowed = tg_cfg.get("allowed_senders")
                    if isinstance(cfg_allowed, list) and cfg_allowed:
                        allowed_senders = [str(x).strip().lstrip("@").lower() for x in cfg_allowed if str(x).strip()]
                except Exception:
                    pass
        else:
            allowed_senders = [str(x).strip().lstrip("@").lower() for x in allowed_senders if str(x).strip()]

        offset = self.get_last_offset()
        wait_sec = max(1, min(int(poll_timeout), 50))
        api_url = f"https://api.telegram.org/bot{bot_token}/getUpdates?offset={offset}&timeout={wait_sec}"

        req = urllib.request.Request(api_url, headers={"User-Agent": "AntigravityBackOffice/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=wait_sec + 10, context=_build_ssl_context()) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            raise RuntimeError(f"Errore chiamata Telegram getUpdates: {e}")

        if not data.get("ok"):
            raise RuntimeError(f"Risposta Telegram non valida: {data}")

        updates = data.get("result", [])
        if not updates:
            return []

        parsed_messages = []
        max_update_id = offset

        for upd in updates:
            upd_id = upd.get("update_id", 0)
            if upd_id >= max_update_id:
                max_update_id = upd_id + 1

            msg = upd.get("message") or upd.get("channel_post") or {}
            if not msg:
                continue

            from_user = msg.get("from", {})
            sender_id = str(from_user.get("id", "0"))
            first_name = from_user.get("first_name", "")
            last_name = from_user.get("last_name", "")
            sender_name = f"{first_name} {last_name}".strip() or from_user.get("username") or f"user_{sender_id}"
            sender_username = from_user.get("username")

            # Verifica whitelist allowed_senders (se configurata)
            if allowed_senders:
                uname_norm = (sender_username or "").strip().lstrip("@").lower()
                if sender_id.lower() not in allowed_senders and (not uname_norm or uname_norm not in allowed_senders):
                    print(f"[SKIP] Messaggio ignorato da mittente non in whitelist: {sender_name} (ID: {sender_id}, @{sender_username})", file=sys.stderr)
                    continue

            msg_date = msg.get("date", int(time.time()))
            text_body = msg.get("text") or msg.get("caption") or ""

            # Raccolta file/allegati
            files_to_download = []
            if "photo" in msg:
                # Prendi la risoluzione più alta (ultimo elemento)
                photo = msg["photo"][-1]
                files_to_download.append({
                    "file_id": photo["file_id"],
                    "filename": f"foto_{photo['file_id'][:8]}.jpg",
                    "type": "photo"
                })
            if "document" in msg:
                doc = msg["document"]
                files_to_download.append({
                    "file_id": doc["file_id"],
                    "filename": doc.get("file_name", f"doc_{doc['file_id'][:8]}.bin"),
                    "type": "document"
                })
            if "voice" in msg:
                voice = msg["voice"]
                files_to_download.append({
                    "file_id": voice["file_id"],
                    "filename": f"voice_{voice['file_id'][:8]}.ogg",
                    "type": "voice"
                })
            if "audio" in msg:
                audio = msg["audio"]
                files_to_download.append({
                    "file_id": audio["file_id"],
                    "filename": audio.get("file_name", f"audio_{audio['file_id'][:8]}.mp3"),
                    "type": "audio"
                })

            parsed_messages.append({
                "message_id": msg.get("message_id"),
                "sender_id": sender_id,
                "sender_name": sender_name,
                "sender_username": sender_username,
                "date": msg_date,
                "text": text_body,
                "files_meta": files_to_download
            })

        # Aggiorna offset per non ri-scaricare gli stessi messaggi
        self.set_last_offset(max_update_id)

        # Smart Grouping
        grouped = self.group_raw_messages(parsed_messages, window_seconds=window_seconds)
        created_packages = []

        for group in grouped:
            first_msg = group[0]
            last_msg = group[-1]
            s_name = first_msg["sender_name"]
            s_id = first_msg["sender_id"]
            s_user = first_msg["sender_username"]

            texts = [m["text"] for m in group if m.get("text")]
            files_data = []

            # Scarica fisicamente gli allegati
            for m in group:
                for fmeta in m.get("files_meta", []):
                    f_id = fmeta["file_id"]
                    try:
                        # getFile
                        gf_url = f"https://api.telegram.org/bot{bot_token}/getFile?file_id={f_id}"
                        with urllib.request.urlopen(gf_url, timeout=10, context=_build_ssl_context()) as gfr:
                            gf_data = json.loads(gfr.read().decode("utf-8"))
                        if gf_data.get("ok"):
                            f_path = gf_data["result"]["file_path"]
                            dl_url = f"https://api.telegram.org/file/bot{bot_token}/{f_path}"
                            with urllib.request.urlopen(dl_url, timeout=20, context=_build_ssl_context()) as dlr:
                                content = dlr.read()
                            files_data.append({
                                "filename": fmeta["filename"],
                                "content": content,
                                "type": fmeta["type"]
                            })
                    except Exception as err:
                        print(f"[WARN] Impossibile scaricare allegato {f_id}: {err}", file=sys.stderr)

            w_start = datetime.fromtimestamp(first_msg.get("_norm_date", time.time()))
            w_end = datetime.fromtimestamp(last_msg.get("_norm_date", time.time()))

            pkg = self.create_package(
                sender_name=s_name,
                sender_id=s_id,
                sender_username=s_user,
                messages=texts,
                files_data=files_data,
                status="pending",
                window_start=w_start,
                window_end=w_end
            )
            created_packages.append(pkg)

        return created_packages


def main():
    import argparse
    parser = argparse.ArgumentParser(
        description=(
            "tools/telegram_inbox.py - Cassetto d'Ingresso Telegram con Smart Grouping\n\n"
            "DIRETTIVA AUDIO PER GLI AGENTI:\n"
            "  Per le note vocali (voice_*.ogg), utilizzare TASSATIVAMENTE il tool nativo multimodale\n"
            "  (read_file / view_file) sul file .ogg. Vietato installare Whisper/ffmpeg o librerie esterne STT."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Note Vocali Telegram (.ogg):\n"
            "  Elaborate nativamente dal modello tramite read_file/view_file. Zero librerie esterne."
        )
    )
    subparsers = parser.add_subparsers(dest="command", help="Comando da eseguire")

    # list
    p_list = subparsers.add_parser("list", help="Elenca i package presenti in Inbox_Telegram")
    p_list.add_argument("--status", help="Filtra per stato (pending, DA_SMISTARE, processed, archived, TUTTI)", default=None)
    p_list.add_argument("--inbox-dir", help="Percorso personalizzato cartella Inbox_Telegram")
    p_list.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # inspect
    p_insp = subparsers.add_parser("inspect", help="Mostra i dettagli di un package")
    p_insp.add_argument("package_id", help="ID o nome cartella del package")
    p_insp.add_argument("--inbox-dir", help="Percorso cartella Inbox_Telegram")
    p_insp.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # mark-done
    p_done = subparsers.add_parser("mark-done", help="Aggiorna stato in processed o sposta in Archivio")
    p_done.add_argument("package_id", help="ID o nome cartella del package")
    p_done.add_argument("--note", help="Nota da aggiungere al manifest", default=None)
    p_done.add_argument("--archive", action="store_true", help="Sposta il package nella sottocartella Archivio")
    p_done.add_argument("--inbox-dir", help="Percorso cartella Inbox_Telegram")
    p_done.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # simulate-package
    p_sim = subparsers.add_parser("simulate-package", help="Crea un package simulato per test e demo")
    p_sim.add_argument("--sender", default="Marco (Capocantiere)", help="Nome del mittente")
    p_sim.add_argument("--sender-id", default="12345678", help="ID univoco mittente")
    p_sim.add_argument("--username", default="marco_cantiere", help="Username Telegram")
    p_sim.add_argument("--text", action="append", help="Messaggio di testo (ripetibile per più messaggi)")
    p_sim.add_argument("--files", nargs="*", default=[], help="Nomi file o percorsi da includere come allegati")
    p_sim.add_argument("--status", default="pending", help="Stato iniziale (default: pending)")
    p_sim.add_argument("--inbox-dir", help="Percorso cartella Inbox_Telegram")
    p_sim.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # fetch
    p_fetch = subparsers.add_parser("fetch", help="Scarica aggiornamenti live da Telegram Bot API")
    p_fetch.add_argument("--token", help="Token del bot Telegram (default: TELEGRAM_BOT_TOKEN da .env o env)")
    p_fetch.add_argument("--window", type=int, default=180, help="Finestra Smart Grouping in secondi (default: 180)")
    p_fetch.add_argument("--wait", type=int, default=10, help="Timeout long-polling getUpdates in secondi (default: 10, max: 50)")
    p_fetch.add_argument("--allowed-senders", nargs="*", default=None, help="Lista opzionale di chat_id o username autorizzati")
    p_fetch.add_argument("--inbox-dir", help="Percorso cartella Inbox_Telegram")
    p_fetch.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # verify-bot (alias: get-me, status)
    p_ver = subparsers.add_parser("verify-bot", aliases=["get-me", "status"], help="Verifica il token Telegram via API getMe e mostra info sul Bot")
    p_ver.add_argument("--token", help="Token del bot Telegram (se omesso, lo legge da .env o env)")
    p_ver.add_argument("--save-env", action="store_true", help="Salva il token verificato nel file .env locale")
    p_ver.add_argument("--register-profile", action="store_true", help="Registra il bot verificato in config/profilo_azienda.json (PROC-000)")
    p_ver.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # set-token
    p_set = subparsers.add_parser("set-token", help="Salva TELEGRAM_BOT_TOKEN in .env, verifica il Bot con getMe e aggiorna PROC-000")
    p_set.add_argument("token", help="Token HTTP API rilasciato da @BotFather (es. 123456789:AAH...)")
    p_set.add_argument("--no-verify", action="store_true", help="Salva il token senza verificare subito via rete")
    p_set.add_argument("--json", action="store_true", help="Output formattato in JSON")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    inbox_dir = _resolve_inbox_dir_arg(getattr(args, "inbox_dir", None))
    mgr = TelegramInboxManager(inbox_dir)

    try:
        if args.command == "list":
            packages = mgr.list_packages(status=args.status)
            if args.json:
                print(json.dumps(packages, indent=2, ensure_ascii=False))
            else:
                print(f"=== CASSETTO TELEGRAM ({len(packages)} PACKAGE) ===")
                for p in packages:
                    st = p.get("status", "pending")
                    files_cnt = len(p.get("files", []))
                    msgs_cnt = p.get("messages_count", 0)
                    print(f"[{st.upper():<10}] {p.get('package_id')} | Da: {p.get('sender_name')} | Msg: {msgs_cnt} | File: {files_cnt}")
                    if p.get("combined_text"):
                        first_line = p["combined_text"].splitlines()[0]
                        if len(first_line) > 70:
                            first_line = first_line[:67] + "..."
                        print(f"             Testo: {first_line}")

        elif args.command == "inspect":
            data = mgr.inspect_package(args.package_id)
            if not data:
                print(f"[ERRORE] Package '{args.package_id}' non trovato.", file=sys.stderr)
                sys.exit(1)
            if args.json:
                print(json.dumps(data, indent=2, ensure_ascii=False))
            else:
                print(f"=== DETTAGLI PACKAGE: {data.get('package_id')} ===")
                print(f"Mittente   : {data.get('sender_name')} (@{data.get('sender_username')}) [ID: {data.get('sender_id')}]")
                print(f"Stato      : {data.get('status')}")
                print(f"Timestamp  : {data.get('timestamp')}")
                print(f"Finestra   : {data.get('window_start')} -> {data.get('window_end')}")
                print(f"Messaggi ({data.get('messages_count')}):")
                for i, m in enumerate(data.get("messages", []), 1):
                    print(f"  {i}. {m}")
                print(f"File allegati ({len(data.get('files', []))}):")
                for f in data.get("file_details", []):
                    print(f"  - {f.get('filename')} ({f.get('type')}, {f.get('size_bytes')} bytes)")
                if data.get("notes"):
                    print(f"Note       : {data.get('notes')}")

        elif args.command == "mark-done":
            updated = mgr.mark_done(args.package_id, note=args.note, archive=args.archive)
            if args.json:
                print(json.dumps(updated, indent=2, ensure_ascii=False))
            else:
                action = "archiviato" if args.archive else "marcato completato"
                print(f"[OK] Package '{args.package_id}' {action}. Nuovo stato: {updated.get('status')}")

        elif args.command == "simulate-package":
            msgs = args.text or [
                "Consegna materiale cantiere Villa Bianchi.",
                "Ricevuta allegata e nota su termovalvole mancanti."
            ]
            files_data = []
            if args.files:
                for fpath in args.files:
                    p = Path(fpath)
                    if p.exists():
                        files_data.append({"filename": p.name, "source_path": str(p), "type": "document"})
                    else:
                        files_data.append({"filename": p.name, "content": f"Dummy content for {p.name}", "type": "document"})
            else:
                files_data = [
                    {"filename": "foto_ricevuta.jpg", "content": b"SIMULATED_JPEG_IMAGE_BYTES", "type": "photo"},
                    {"filename": "audio_istruzioni.ogg", "content": b"SIMULATED_OGG_AUDIO_BYTES", "type": "voice"}
                ]

            pkg = mgr.create_package(
                sender_name=args.sender,
                sender_id=args.sender_id,
                sender_username=args.username,
                messages=msgs,
                files_data=files_data,
                status=args.status
            )
            if args.json:
                print(json.dumps(pkg, indent=2, ensure_ascii=False))
            else:
                print(f"[OK] Package simulato creato: {pkg.get('package_id')}")
                print(f"     Directory: {inbox_dir / pkg.get('package_id')}")
                print(f"     File generati: {', '.join(pkg.get('files', []))}")

        elif args.command == "fetch":
            pkgs = mgr.fetch_live_updates(
                token=args.token,
                window_seconds=args.window,
                poll_timeout=args.wait,
                allowed_senders=args.allowed_senders,
            )
            if args.json:
                print(json.dumps(pkgs, indent=2, ensure_ascii=False))
            else:
                print(f"[OK] Fetch completato: {len(pkgs)} nuovi package creati.")
                for p in pkgs:
                    print(f"  - {p.get('package_id')} (Da: {p.get('sender_name')} [ID: {p.get('sender_id')}], {p.get('messages_count')} msg, {len(p.get('files', []))} file)")

        elif args.command in ("verify-bot", "get-me", "status"):
            info = verify_bot_token(token=args.token)
            if args.save_env and (args.token or get_telegram_token()):
                env_path = save_token_to_env(args.token or get_telegram_token())
                info["saved_to_env"] = str(env_path)
            if args.register_profile:
                try:
                    sys_qb = get_system_procedures_dir(engine_root=REPO_ROOT) / "SYS-000-quickboot-azienda"
                    leg_qb = REPO_ROOT / "Procedure" / "quickboot-azienda"
                    sys.path.insert(0, str(sys_qb if sys_qb.is_dir() else leg_qb))
                    import quickboot_manager
                    quickboot_manager.set_field("canali_comunicazione.telegram.bot_username", info["username"])
                    quickboot_manager.set_field("canali_comunicazione.telegram.bot_token_env", "TELEGRAM_BOT_TOKEN")
                    quickboot_manager.set_field("canali_comunicazione.telegram.stato", "CONFIGURATO")
                    info["profile_registered"] = True
                except Exception as pe:
                    info["profile_registered_error"] = str(pe)
            if args.json:
                print(json.dumps(info, indent=2, ensure_ascii=False))
            else:
                print("=== 🤖 BOT TELEGRAM VERIFICATO CON SUCCESSO ===")
                print(f"Nome Bot     : {info['first_name']}")
                print(f"Username     : {info['username']}")
                print(f"Bot ID       : {info['bot_id']}")
                print(f"Link Diretto : {info['t_me_link']}")
                if info.get("saved_to_env"):
                    print(f"Token salvato: {info['saved_to_env']}")
                if info.get("profile_registered"):
                    print("Profilo SYS-000: Aggiornato (CONFIGURATO)")

        elif args.command == "set-token":
            env_path = save_token_to_env(args.token)
            result: Dict[str, Any] = {"saved_to_env": str(env_path), "token_configured": True}
            if not args.no_verify:
                bot_info = verify_bot_token(token=args.token)
                result.update(bot_info)
                try:
                    sys_qb = get_system_procedures_dir(engine_root=REPO_ROOT) / "SYS-000-quickboot-azienda"
                    leg_qb = REPO_ROOT / "Procedure" / "quickboot-azienda"
                    sys.path.insert(0, str(sys_qb if sys_qb.is_dir() else leg_qb))
                    import quickboot_manager
                    quickboot_manager.set_field("canali_comunicazione.telegram.bot_username", bot_info["username"])
                    quickboot_manager.set_field("canali_comunicazione.telegram.bot_token_env", "TELEGRAM_BOT_TOKEN")
                    quickboot_manager.set_field("canali_comunicazione.telegram.stato", "CONFIGURATO")
                    result["profile_registered"] = True
                except Exception as pe:
                    result["profile_registered_error"] = str(pe)
            if args.json:
                print(json.dumps(result, indent=2, ensure_ascii=False))
            else:
                print(f"[OK] Token salvato in modo sicuro in: {env_path} (protetto da .gitignore)")
                if result.get("username"):
                    print(f"[OK] Bot attivo: {result.get('first_name')} ({result.get('username')}) -> {result.get('t_me_link')}")
                    print("[OK] Profilo aziendale (PROC-000) sincronizzato!")

    except Exception as e:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(e)}, ensure_ascii=False))
        else:
            print(f"[ERRORE] {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
