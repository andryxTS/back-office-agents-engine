---
name: android-coworking
description: Connessione e controllo sicuro di smartphone Android da PC via ADB (USB / Wi-Fi / Hotspot) con diagnostica salute, gestione file /sdcard/, albero UI L1, screenshot L2 e trasferimento media/Galleria.
---

# SKILL: Android Coworking (`tools/android_bridge.py`)

> **Scope & Prerequisiti OBBLIGATORI (comunicali sempre con chiarezza all'utente):**
> - **Solo Android** — non supporta iPhone/iOS *(su iOS per il solo scambio file usa Nextcloud o Google Drive)*.
> - **Cavo USB obbligatorio per la prima connessione** *(e dopo un riavvio del telefono se si usa l'Hotspot senza Wi-Fi esterno)*: bastano 5–10 secondi per aprire la modalità wireless, poi si stacca il cavo e tutto il traffico locale viaggia su Wi-Fi/Hotspot a **zero consumo Giga**.

---

## 1. Guida Onboarding Prima Connessione (Pronta per l'Utente)
Quando il telefono non è ancora connesso, guida l'utente con questi 4 passi semplici (senza gergo):
1. **Attiva *Opzioni sviluppatore***: *Impostazioni → Info telefono → Informazioni software → tocca 7 volte **Numero build***.
2. **Solo Samsung (One UI 6+)**: vai in *Impostazioni → Sicurezza e privacy → **Blocco automatico*** e disattivalo *(e verifica che non si riattivi da solo)*, altrimenti il telefono blocca il collegamento col PC.
3. **Attiva *Debug USB***: *Impostazioni → Opzioni sviluppatore → **Debug USB*** *(consiglio opzionale: attiva anche **Disabilita timeout autorizzazione adb** per non dover ri-autorizzare il PC dopo 7 giorni)*.
4. **Prima connessione (10 secondi di cavo)**: collega il cavo USB al PC, spunta **"Consenti sempre da questo computer"** e tocca **"Consenti"** sullo schermo del telefono. L'agente lancia:
   ```powershell
   python tools/android_bridge.py ensure-adb --json
   python tools/android_bridge.py enable-tcpip --json
   ```
   Se `wireless_connected: true`, **l'utente può staccare subito il cavo** e continuare in wireless.

---

## 2. Decision Ladder (`L0 → L1 → L2`) & Guardrail Safe Drafts a 3 Tier
- **L0 — Shell / OS / File / Diagnostica** *(funziona anche a schermo bloccato)*: `health-check`, `packages`, `settings-get`, `fs-ls`, `fs-du`, `list-media`, `pull`/`push`/`push-gallery`, `open-url`, `share-media`.
- **L1 — Albero UI semantico**: `ui-dump` (`text`, `desc`, `res_id`, `clickable`, `bounds`, `center`).
- **L2 — Visione nativa (`read_file`) + Input**: `screenshot` (salvataggio binario safe in Python + rilevamento automatico `flag_secure_suspected`) + `input tap/swipe/keyevent`.

**Policy di Sicurezza (`tools/android_bridge.py`)**:
- **Tier 0 (`READ_ONLY`, liberi)**: `ensure-adb`, `status`, `connect`, `health-check`, `packages`, `settings-get`, `fs-ls`, `fs-du`, `list-media`, `pull`, `pull-latest`, `screenshot`, `ui-dump`.
- **Tier 1 (`SAFE_WRITE`, su richiesta utente)**: `enable-tcpip`, `push`, `push-gallery`, `share-media`, `open-url`, `input`, `pkg-restore`.
- **Tier 2 (`CONFIRM_REQUIRED`, bloccati con exit `2` senza `--confirm`)**: `settings-put`, `pkg-uninstall-user` (reversibile con `pkg-restore`), `fs-rm` (protetto da guardrail su path critici), `install-apk`. Chiedi **sempre conferma esplicita** prima di passare `--confirm`.

> **Tono Utilizzatore**: esegui sempre `health-check` (sola lettura) prima di proporre pulizie/ottimizzazioni e spiega ogni proposta in italiano semplice da ufficio (zero gergo come `ADB`, `UID 2000`, `FLAG_SECURE`, `JSON`, `tcpip`).

---

## 3. Quick Reference CLI
```powershell
# Setup & Stato (auto-discovery: USB -> mDNS Wi-Fi -> Gateway Hotspot:5555)
python tools/android_bridge.py ensure-adb --json
python tools/android_bridge.py enable-tcpip [--port 5555] --json
python tools/android_bridge.py status --json
python tools/android_bridge.py connect [--host <ip:5555>] --json

# Diagnostica "Salute Telefono" (100% read-only) & Sistema
python tools/android_bridge.py health-check --json
python tools/android_bridge.py packages --filter bloat|user|system|disabled|all --json
python tools/android_bridge.py settings-get --namespace global --key private_dns_mode --json
python tools/android_bridge.py fs-ls --path /sdcard/Download --limit 30 --json
python tools/android_bridge.py fs-du --path /sdcard --top 15 --json

# Visione L2 & UI Tree L1 (mai `>` PowerShell su screencap!)
python tools/android_bridge.py screenshot --out "<scratch>/android_screen.png" --json
python tools/android_bridge.py ui-dump --max-nodes 40 --json
python tools/android_bridge.py input --action tap --x 540 --y 1200 --json
python tools/android_bridge.py input --action swipe --x 540 --y 1600 --x2 540 --y2 600 --ms 300 --json
python tools/android_bridge.py input --action keyevent --key KEYCODE_HOME --json

# Operazioni Tier 2 (solo dopo conferma esplicita dell'utente)
python tools/android_bridge.py settings-put --namespace global --key window_animation_scale --value 0.5 --confirm --json
python tools/android_bridge.py pkg-uninstall-user --package <pkg> --confirm --json
python tools/android_bridge.py pkg-restore --package <pkg> --json
python tools/android_bridge.py fs-rm --remote /sdcard/Download/vecchio.tmp --confirm --json
python tools/android_bridge.py install-apk --apk "<file.apk>" --confirm --json
```

---

## 4. Limiti Noti & Troubleshooting
- **`connection_refused_5555`**: il telefono è stato riavviato oppure su Samsung si è riattivato il **Blocco automatico**. Ri-disattivare Blocco automatico se attivo, collegare il cavo USB 5–10s ed eseguire `enable-tcpip`.
- **`FLAG_SECURE` (`flag_secure_suspected: true`)**: schermata di blocco, banche, SPID/CIE, Authenticator e password manager restituiscono screenshot nero per sicurezza Android. Per L1/L2 serve il telefono sbloccato; lì interviene sempre l'umano.
- **Sandbox privata (`/data/data/<pkg>`)**: senza root non sono leggibili i database interni privati di app terze (sono invece pienamente accessibili file/media in `/sdcard/Android/media/`, es. WhatsApp).
- **Windows Job Object**: `adb.exe` si arresta tra una chiamata e l'altra; `android_bridge.py` riconnette automaticamente a ogni esecuzione in `< 1s`.

---

## 5. Sotto-Skill Specialistiche
- [`Skills/android/01_MEDIA_E_GALLERIA.md`](./android/01_MEDIA_E_GALLERIA.md) — Pull video/foto recenti da Camera/WhatsApp, editing PC con **Video & Audio Studio** e upload wireless in Galleria (`MediaStore`) pronto per Instagram/social.
