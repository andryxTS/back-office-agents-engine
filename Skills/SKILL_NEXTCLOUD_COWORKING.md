# SKILL: Nextcloud (Files & Cartelle — WebDAV + Condivisioni OCS)

Integrazione opzionale con **Nextcloud** per esplorare, cercare, scaricare, caricare, organizzare file/cartelle e gestire link di condivisione — **zero configurazioni obbligatorie** per chi non usa Nextcloud e credenziali isolate nel Vault cifrato del profilo utente.

> ⚡ **Quick Reference CLI (esegui dalla root Engine `back-office-agents-suite/`)**
> ```powershell
> # 1. Rilevamento automatico dal Client Desktop (zero configurazione se installato)
> python tools/nextcloud_tool.py discover --probe --json
> python tools/nextcloud_tool.py discover --apply --json
>
> # 2. Stato configurazione e (opz.) verifica live utente/quota/WebDAV
> python tools/nextcloud_tool.py status
> python tools/nextcloud_tool.py status --check
>
> # 3. Configurazione iniziale: Login Flow v2 (1-clic browser) oppure App Password manuale
> python tools/nextcloud_tool.py login-flow --url "https://cloud.esempio.it" --json
> python tools/nextcloud_tool.py login-flow --poll-endpoint "<ENDPOINT>" --poll-token "<TOKEN>" --verify --json
> python tools/nextcloud_tool.py setup --url "https://cloud.esempio.it" --username "<USER>" --app-password "<APP_PASS>" --enable --verify
> # Variante sicura da stdin (evita la password nella cronologia shell):
> "<APP_PASS>" | python tools/nextcloud_tool.py setup --url "https://cloud.esempio.it" --username "<USER>" --app-password-stdin --enable --verify
>
> # 4. Mapping bidirezionale Locale <-> Remoto (apertura 0ms se il client desktop ha già il file)
> python tools/nextcloud_tool.py resolve "/Documenti/Contratto.pdf" --open-link --json
> python tools/nextcloud_tool.py resolve "C:\Users\<utente>\Nextcloud\Documenti\Contratto.pdf" --json
>
> # 5. Panoramica unica (1 chiamata), esplorazione, dettagli e ricerca (aggiungi --json per output strutturato)
> python tools/nextcloud_tool.py overview --folders "/Documents,/Download" --recent 10 --json
> python tools/nextcloud_tool.py ls "/"
> python tools/nextcloud_tool.py ls "/Download" --sort mtime --only files --limit 15 --compact --with-local --json
> python tools/nextcloud_tool.py stat "/Documenti/Contratto.pdf"
> python tools/nextcloud_tool.py search --query "Fattura" --path "/Documenti"
>
> # 6. Download / Upload / Organizzazione cartelle
> python tools/nextcloud_tool.py download "/Documenti/Contratto.pdf" --open-link
> python tools/nextcloud_tool.py upload "C:\percorso\report.docx" "/Documenti/report.docx"
> python tools/nextcloud_tool.py upload "C:\percorso\report.docx" "/Documenti/report.docx" --overwrite
> python tools/nextcloud_tool.py mkdir "/Clienti/2026/Rossi" --parents
> python tools/nextcloud_tool.py move "/Bozze/file.pdf" "/Definitivi/file.pdf"
> python tools/nextcloud_tool.py copy "/Template/base.docx" "/Progetti/nuovo.docx"
> python tools/nextcloud_tool.py delete "/Vecchi/temp.txt" --confirm
>
> # 7. Link di condivisione (OCS Share API)
> python tools/nextcloud_tool.py share-list --path "/Documenti"
> python tools/nextcloud_tool.py share-create "/Documenti/Preventivo.pdf" --permissions read --expire 2026-12-31
> python tools/nextcloud_tool.py share-delete "<SHARE_ID>" --confirm
> ```

---

## 1. Architettura, Credenziali & App Password

1. **Scala Decisionale Ibrida (Zero-Peso se non installato)**:
   - **L0A-1 — Cartella Locale Sincronizzata (0 ms)**: se il client desktop è presente (`discover --probe`), usa `resolve "<path>" --open-link` per aprire i file già sincronizzati senza download. Non aprire mai direttamente `.sync_*.db` (SQLite è bloccato in scrittura esclusiva dal client desktop).
   - **L0A-2 — WebDAV/OCS CLI (`nextcloud_tool.py`)**: per ricerca remota, upload/download su PC senza client desktop, quota e link pubblici (`share-*`). Su istanze con sottopercorso (es. `https://cloud.esempio.it/nextcloud`) o `dav_user` diverso per maiuscole/minuscole da `webflow_user`, `discover` estrae automaticamente i valori corretti.
   - **L1 — Ricetta Desktop UI (`computer-use` → `nextcloud.md`)**: caricata in modo lazy solo se serve ispezionare lo stato di pausa o eventuali conflitti di sync nel client desktop.
2. **App Password / Login Flow v2 (consigliata, anche con 2FA)**:
   - Preferisci **Login Flow v2** (`login-flow --url ...`, poi `--poll-endpoint` + `--poll-token --verify`): l'utente approva con 1 clic nel browser senza cercare le impostazioni.
   - In alternativa manuale: *Impostazioni personali → Sicurezza → Dispositivi e sessioni → Crea nuova password applicazione*.
   - Non usare mai la password principale dell'account.
3. **Isolamento Engine vs Utente**:
   - Configurazione non sensibile: `<USER_ROOT>/config/nextcloud.json` (`base_url`, `username`, `base_path`, `local_sync_dir`, `local_target_path`, `verify_ssl`, `timeout_sec`, `enabled`). Nessuna password viene mai scritta in questo file.
   - Credenziale cifrata: `NEXTCLOUD_APP_PASSWORD` (con fallback opzionali `NEXTCLOUD_URL` / `NEXTCLOUD_USERNAME`) nel Vault cifrato `<USER_ROOT>/config/secrets.enc` tramite `credentials_manager.py`.
   - Download temporanei predefiniti: `<USER_ROOT>/runtime/nextcloud_downloads/`.
   - **Immutabilità Engine**: mai salvare file scaricati, config o credenziali dentro `<ENGINE_ROOT>`.
4. **Cartella base opzionale (`--base-path`)**:
   - Se impostato (es. `/BackOffice`), tutti i percorsi relativi vengono confinati sotto quel prefisso impedendo traversal (`..`).

---

## 2. Guardrail di Sicurezza

1. **Sovrascrittura (`upload`, `move`, `copy`)**: bloccata di default (`overwrite=False`). Usa `--overwrite` **solo** se l'utente ha confermato la sostituzione del file remoto.
2. **Eliminazione (`delete`) e rimozione link (`share-delete`)**: richiedono sempre `--confirm` (senza `--confirm` escono con codice `2`). **Mai** passarli senza conferma esplicita dell'utente.
3. **Creazione link pubblici (`share-create`)**: esegui **solo** previa conferma esplicita dell'utente. Default: `--permissions read` (sola lettura). Proponi sempre una scadenza (`--expire YYYY-MM-DD`) e, per documenti sensibili, una `--password`.

---

## 3. Flussi "Collante" con le Altre Skill

1. **Consultazione & Modifica Documenti in Anteprima**:
   - Per controlli multipli (spazio, cartelle, ultimi file, condivisioni) usa sempre `overview --folders "..." --recent 10 --json` in una singola chiamata. Se `local_exists` è `true`, usa direttamente `preview_link` e `bo_file_card(path=local_path)` senza chiamare `resolve` o `download`.
   - Altrimenti scarica con `download "<path_remoto>" --open-link`.
   - Restituisci il link `sidecar://backoffice-suite/docx_preview/?file=<path>` in testa alla risposta e chiama `bo_file_card` sul file locale.
   - Dopo le modifiche locali confermate, ricarica con `upload "<file_locale>" "<path_remoto>" --overwrite`.
2. **Invio Documenti via Email/PEC (Safe Drafts)**:
   - Se il file è troppo pesante per un allegato, proponi un link in sola lettura con scadenza (`share-create --permissions read --expire ...`) e inseriscilo nella bozza email tramite [`SKILL_EMAIL_COWORKING.md`](./SKILL_EMAIL_COWORKING.md) (mai invio automatico).

---

## 4. Tono & Regole Zero-Tech per l'Utilizzatore

Quando comunichi con l'utente in chat o nei riepiloghi:
- Usa linguaggio da ufficio: **"archivio cloud Nextcloud"**, **"cartella condivisa"**, **"link di condivisione"**, **"copia locale"**.
- **Mai nominare** termini tecnici: `WebDAV`, `OCS`, `PROPFIND`, `MKCOL`, `REPORT`, `ETag`, `Vault`, `secrets.enc`, `CLI`, `JSON`, `sidecar`, `:3016`, `path traversal`.
