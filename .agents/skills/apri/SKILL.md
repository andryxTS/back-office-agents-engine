---
name: apri
description: >-
  Apre automaticamente un file locale o il launcher della Unified Back-Office Suite (`sidecar://backoffice-suite/docx_preview/` / `:3016`) nella Finestra di anteprima in Antigravity. Usa questa skill quando l'utente invoca /apri o chiede di aprire, visualizzare o ispezionare file .docx, .xlsx, .csv, .pdf, .xml, .xml.p7m, .sqlite, .db, .eml, .ics, .vcf, .html o .htm.
---

# Apri Documento nella Back-Office Suite (`sidecar://` & `:3016`)

Esegui questa procedura in modalità rapida senza preamboli né esplorazioni superflue.

## 1. Pre-Flight Check `:3016`

Verifica che la Unified Back-Office Suite sia attiva sulla porta `3016`:

```powershell
try { (curl.exe -s --max-time 3 http://127.0.0.1:3016/api/list-docs).Trim().Length -gt 0 } catch { $false }
```

Se restituisce `$false` (offline), avviala in background senza finestre e ricontrolla:

```powershell
schtasks /run /tn "AntigravityWordServer"
```

## 2. Risoluzione Target & Formato Link Obbligatorio

- **Nessun file specificato** (es. `/apri` vuoto su richiesta esplicita del launcher): restituisci subito il link `sidecar://` del Launcher Home per auto-aprirlo nel pannello laterale senza clic utente:
  `👉 **[Apri Back-Office Document Suite](sidecar://backoffice-suite/docx_preview/)**`
- **Singolo file specificato** (se il percorso è parziale, individualo rapidamente nei workspace attivi senza dump di contenuto; normalizza `\` in `/` e sostituisci eventuali spazi con `%20` nell'URL). Restituisci il link `sidecar://backoffice-suite/docx_preview/...` per l'auto-apertura immediata nella Finestra di anteprima in Antigravity (senza clic utente e senza bisogno di `POST /api/navigate`):
  - **Word (`.docx`)**: `👉 **[Visualizza ed Edita <nome.docx> in Word A4](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
  - **Excel / CSV (`.xlsx`, `.csv`)**: `👉 **[Visualizza ed Edita <nome> in Excel Grid](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
  - **PDF (`.pdf`)**: `👉 **[Visualizza <nome.pdf>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` *(sola lettura; `✏️ Modifica PDF`)*
  - **FatturaPA (`.xml`, `.xml.p7m`)**: `👉 **[Visualizza Fattura Elettronica <nome>](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
  - **Distinta SEPA `pain.001` (`.xml`)**: `👉 **[Verifica Distinta Bonifici SEPA <nome.xml>](sidecar://backoffice-suite/docx_preview/?file=<path>&view=sepa)**`
  - **SQLite (`.sqlite`, `.db`)**: `👉 **[Apri Registro Live <nome> in Data Grid](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
  - **Email / PEC (`.eml`)**: `👉 **[Visualizza Email/PEC <nome.eml>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` *(usa `Visualizza Bozza Email` per bozze `X-Unsent: 1`)*
  - **Calendario (`.ics`)**: `👉 **[Visualizza Evento Calendario <nome.ics>](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
  - **Rubrica (`.vcf`)**: `👉 **[Esplora Rubrica <nome.vcf>](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
  - **Pagine / Guide HTML (`.html`, `.htm`)**: `👉 **[Visualizza <nome.html>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` *(per consegnare anche azioni OS rapide, abbina `bo_file_card`)*
  - **Google Docs / Sheets**: `👉 **[Apri su Google Docs Cloud A4](sidecar://backoffice-suite/docx_preview/?gdoc=<ID>)**` | `👉 **[Apri su Google Sheets Cloud Grid](sidecar://backoffice-suite/docx_preview/?gsheet=<ID>)**`
  - **Confronto Split-View**: `👉 **[Apri Confronto Split-View: <fileA> vs <fileB>](sidecar://backoffice-suite/docx_preview/?left=<pathA>&right=<pathB>)**`
- **Liste multi-file (2+ file nella stessa risposta) o link secondari/esterni**: usa `http://127.0.0.1:3016/...` per tutti i file della lista (oppure `sidecar://backoffice-suite/docx_preview/...` solo per il file principale e `http://127.0.0.1:3016/...` per gli altri), così da non sovrascrivere ripetutamente il pannello laterale.
- **Divieto tassativo**: non emettere mai link `file:///` o URL grezzi duplicati, e non mostrare mai `:3016`, `sidecar`, `browser interno`, `minibrowser` o `Floating Composer` nel testo visibile all'utente.

## 3. Promemoria Operativo & Dual-Mode UX (2 righe obbligatorie sotto il link)

Includi sempre esattamente queste 2 righe sintetiche e Zero-Tech sotto al link (adattando il suggerimento tra *Focus In-App* per lavorare sul documento e *Affiancamento Dock* se l'utente deve confrontare programmi Windows o web app esterne a sinistra):

> 💡 **Nella Finestra di anteprima / in chat:** puoi consultare o modificare il file dal vivo (`Ctrl+S`, con copia di sicurezza automatica); per lavorare più comodo puoi massimizzare la Finestra di anteprima e usare la barra rapida o la dettatura vocale in basso per chiedermi aggiornamenti senza uscire dal documento (oppure usare **Antigravity Dock** se vuoi affiancare altri programmi a sinistra).  
> ⚠️ **Da evitare:** non aprire contemporaneamente lo stesso file Word/Excel sul desktop mentre è aperto in anteprima (rischio conflitti di salvataggio) e non alterare manualmente i file firmati (`.p7m`, in sola lettura per preservarne la firma digitale).
