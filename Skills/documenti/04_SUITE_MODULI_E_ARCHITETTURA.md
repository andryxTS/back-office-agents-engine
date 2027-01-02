---
name: suite-moduli-e-architettura
description: Architettura Antigravity 2.0 Standalone della Unified Back-Office Suite (:3016), catalogo degli 11 moduli (FatturaPA, SEPA, SQLite, EML, ICS, VCF, HTML, Split-View, GDocs, GSheets), SSE Live, watchdog anti-ghosting e Working Draft 3-way merge.
---

# Sotto-Skill 04: Moduli Suite & Architettura `:3016`

> **Hub di riferimento**: [`../SKILL_DOCX_COWORKING.md`](../SKILL_DOCX_COWORKING.md) | **Setup PC / Vault**: [`../SKILL_INSTALLAZIONE_BACKOFFICE.md`](../SKILL_INSTALLAZIONE_BACKOFFICE.md)

## 1. Architettura Runtime (`Antigravity 2.0 Standalone`)
- **Plugin unificato**: `backoffice-suite`, sidecar **`backoffice-suite/docx_preview`** (manifesto UTF-8 senza BOM in `.agents/plugins/backoffice-suite/sidecars/docx_preview/sidecar.json`).
- **Bridge**: [`docx_preview_sidecar/antigravity_sidecar_bridge.mjs`](../../docx_preview_sidecar/antigravity_sidecar_bridge.mjs) (proxy HTTP + SSE `● Live`, normalizza prefissi `/gateway/v\d+/sidecars/<id>`, avvia `:3016` se offline).
- **Demone locale**: [`docx_preview_sidecar/server.mjs`](../../docx_preview_sidecar/server.mjs) su porta fissa `:3016` avviato senza finestra via Task Scheduler **`AntigravityWordServer`** (`pythonw.exe docx_preview_sidecar/launch_hidden.pyw`, zero VBS/WSH).
- **Pre-Flight Check**:
  ```powershell
  try { (curl.exe -s --max-time 3 http://127.0.0.1:3016/api/list-docs).Trim().Length -gt 0 } catch { $false }
  # Se offline:
  Start-ScheduledTask -TaskName "AntigravityWordServer"
  ```
- **Launcher & Clearance**: `launcher.html` (chiaro/scuro, ricerca FTS5, `/api/browse-native`, multi-root da `config/profilo_azienda.json`), clearance inferiore `72px` per la barra rapida / dettatura vocale in basso.
- **Filtro file interni**: `/api/list-docs` e `/api/search` nascondono file di sistema; usare `?includeInternal=1` solo per debug/manutenzione.
- **Artifact HTML standalone opzionale**: `python docx_preview_sidecar/docx_wysiwyg_generator.py "<doc.docx>" --outDir "<appDataDir>\brain\<conversation-id>"`.

## 2. Catalogo degli 11 Moduli Suite (+ Split-View) & Link Markdown
> **Regole invarianti**: `\` → `/`, spazi → `%20`, **zero `file:///`**, **zero URL grezzi**. Singolo file: **`sidecar://backoffice-suite/docx_preview/...`** (auto-open). Multi-file (2+): `http://127.0.0.1:3016/...` per evitare sovrascritture del pannello; disponi sempre i link come elenco puntato (`- 👉`) o separati da una riga vuota (mai inline).

| Modulo / Formato | Vista | Pattern Link Markdown |
| :--- | :--- | :--- |
| Word (`.docx`) | `index.html` | `👉 **[Visualizza ed Edita <nome.docx> in Word A4](sidecar://backoffice-suite/docx_preview/?file=<path>)**` |
| Excel (`.xlsx`, `.csv`) | `excel_editor.html` | `👉 **[Visualizza ed Edita <nome.xlsx> in Excel Grid](sidecar://backoffice-suite/docx_preview/?file=<path>)**` |
| PDF (`.pdf`) | `pdf_editor.html` | `👉 **[Visualizza <nome.pdf>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` |
| FatturaPA (`.xml`, `.xml.p7m`) | `fatturapa_viewer.html` | `👉 **[Visualizza Fattura Elettronica <file.xml>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` |
| Distinta SEPA (`pain.001`) | `sepa_viewer.html` | `👉 **[Verifica Distinta Bonifici SEPA <file.xml>](sidecar://backoffice-suite/docx_preview/?file=<path>&view=sepa)**` |
| SQLite (`.sqlite`, `.db`) | `sqlite_viewer.html` | `👉 **[Apri Registro Live <file.sqlite> in Data Grid](sidecar://backoffice-suite/docx_preview/?file=<path>)**` |
| Email / PEC (`.eml`) | `eml_viewer.html` | `👉 **[Visualizza Email/PEC <nome.eml>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` |
| Calendario (`.ics`) | `ics_viewer.html` | `👉 **[Visualizza Evento Calendario <nome.ics>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` |
| Rubrica (`.vcf`) | `vcf_viewer.html` | `👉 **[Esplora Rubrica <nome.vcf>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` |
| Testo / Markdown (`.md`, `.markdown`, `.txt`) | `text_editor.html` | `👉 **[<nome.md>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` |
| HTML Interattivo (`.html`, `.htm`) | nativo + bridge SSE | `👉 **[Visualizza <nome.html>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` |
| Split-View | `split_viewer.html` | `👉 **[Apri Confronto Split-View: <A> vs <B>](sidecar://backoffice-suite/docx_preview/?left=<A>&right=<B>)**` |
| Google Docs Cloud A4 | `/?gdoc=<ID>` | `👉 **[Apri e Modifica su Google Docs Cloud A4](sidecar://backoffice-suite/docx_preview/?gdoc=<ID>)**` |
| Google Sheets Cloud Grid | `/?gsheet=<ID>` | `👉 **[Apri e Modifica su Google Sheets Cloud Grid](sidecar://backoffice-suite/docx_preview/?gsheet=<ID>)**` |
| Launcher (solo su richiesta) | `launcher.html` | `👉 **[Apri Back-Office Document Suite](sidecar://backoffice-suite/docx_preview/?view=launcher)**` |

## 3. Interfaccia Word A4, SSE `● Live` & Auto-Sync
- **Header compatto `62px`** (`30px` titlebar `#185abd` con badge `#save-status` blindato + `32px` ribbon con popover `⋯` responsive a `760px`/`600px`/`440px`).
- **SSE `/api/events`**: eventi `connected` (include `bootId` per auto-reload sicuro delle tab al riavvio di `:3016` se `!draftPendingSync`), `optimistic_ops`, `optimistic_rollback`, `draft_changed`, `file_changed`, `cloud_changed`, `flush_draft_request`, `draft_discarded`.
- **Debounce watcher bozze**: `60ms` su `%TEMP%/backoffice_docx_drafts` (Word) e `%TEMP%/backoffice_text_drafts` (Testo/Markdown `.md`/`.markdown`/`.txt`).
- **Working Draft Testo/Markdown**: autosave live su `/api/text-draft/save` con cronologia server Undo/Redo (`Ctrl+Z`/`Ctrl+Y`), Scarta (`/api/text-draft/discard`), merge 3-vie automatico (`/api/text-draft/merge-client`), SSE `text_draft_changed` / `flush_text_draft_request` e salvataggio atomico definitivo (`Ctrl+S` -> `/api/save-text`).

## 4. Watchdog Anti-Ghosting (`shared_nav.js`) & API Contesto Live
- **Presenza**: `requestAnimationFrame` + `IntersectionObserver` + heartbeat `3000ms` (`POST /api/client-presence` con `isDirty`, `hasDraft`, `draftPendingSync`, `editorState`) + eventi Page Lifecycle `freeze`/`resume`.
- **Freschezza server**: `ACTIVE_PING_TTL_MS = 10000` e `lastActiveDocumentSession` (`BACKOFFICE_HANDOFF_WINDOW_MS`, default `20000ms`) per continuità nel remount dell'iframe.
- **API principali**:
  - `GET /api/active-context`: client attivo, `workingPath`, `editorState` (selezione, cursore, viewport), `lastQuotedSelection`.
  - `POST /api/draft/ensure`: flush sincrono SSE (solo se `draftPendingSync === true`) e creazione/ritorno `workingPath`.
  - `POST /api/docx/ops`: optimistic broadcast `optimistic_ops` → patch chirurgica OOXML `tools/docx_edit.py` → `draft_changed` (`optimisticReconcile: true`) o `optimistic_rollback`.
  - `POST /api/save-draft`, `POST /api/draft/merge-client`, `POST /api/save`: merge 3-vie automatico tra modifiche utente e modifiche agente; `Ctrl+S` promuove la bozza su disco in modo atomico con `.bak`.
