# SKILL: Nextcloud (Files & Cartelle — WebDAV + Condivisioni OCS)

Integrazione opzionale con **Nextcloud** per esplorare, cercare, scaricare, caricare, organizzare file/cartelle e gestire link di condivisione — **zero configurazioni obbligatorie** per chi non usa Nextcloud e credenziali isolate nel Vault cifrato del profilo utente.

> ⚡ **Quick Reference CLI (esegui dalla root Engine `back-office-agents-suite/`)**
> ```powershell
> # 1. Stato configurazione e (opz.) verifica live utente/quota/WebDAV
> python tools/nextcloud_tool.py status
> python tools/nextcloud_tool.py status --check
>
> # 2. Configurazione iniziale (App Password salvata nel Vault cifrato)
> python tools/nextcloud_tool.py setup --url "https://cloud.esempio.it" --username "<USER>" --app-password "<APP_PASS>" --enable --verify
> # Variante sicura da stdin (evita la password nella cronologia shell):
> "<APP_PASS>" | python tools/nextcloud_tool.py setup --url "https://cloud.esempio.it" --username "<USER>" --app-password-stdin --enable --verify
>
> # 3. Esplorazione, dettagli e ricerca (aggiungi --json per output strutturato)
> python tools/nextcloud_tool.py ls "/"
> python tools/nextcloud_tool.py stat "/Documenti/Contratto.pdf"
> python tools/nextcloud_tool.py search --query "Fattura" --path "/Documenti"
>
> # 4. Download / Upload / Organizzazione cartelle
> python tools/nextcloud_tool.py download "/Documenti/Contratto.pdf" --open-link
> python tools/nextcloud_tool.py upload "C:\percorso\report.docx" "/Documenti/report.docx"
> python tools/nextcloud_tool.py upload "C:\percorso\report.docx" "/Documenti/report.docx" --overwrite
> python tools/nextcloud_tool.py mkdir "/Clienti/2026/Rossi" --parents
> python tools/nextcloud_tool.py move "/Bozze/file.pdf" "/Definitivi/file.pdf"
> python tools/nextcloud_tool.py copy "/Template/base.docx" "/Progetti/nuovo.docx"
> python tools/nextcloud_tool.py delete "/Vecchi/temp.txt" --confirm
>
> # 5. Link di condivisione (OCS Share API)
> python tools/nextcloud_tool.py share-list --path "/Documenti"
> python tools/nextcloud_tool.py share-create "/Documenti/Preventivo.pdf" --permissions read --expire 2026-12-31
> python tools/nextcloud_tool.py share-delete "<SHARE_ID>" --confirm
> ```

---

## 1. Architettura, Credenziali & App Password

1. **App Password obbligatoria (consigliata, anche con 2FA)**:
   - Su Nextcloud l'utente deve generare una **App Password** dedicata in: *Impostazioni personali → Sicurezza → Dispositivi e sessioni → Crea nuova password applicazione*.
   - Non usare mai la password principale dell'account.
2. **Isolamento Engine vs Utente**:
   - Configurazione non sensibile: `<USER_ROOT>/config/nextcloud.json` (`base_url`, `username`, `base_path`, `verify_ssl`, `timeout_sec`, `enabled`). Nessuna password viene mai scritta in questo file.
   - Credenziale cifrata: `NEXTCLOUD_APP_PASSWORD` (con fallback opzionali `NEXTCLOUD_URL` / `NEXTCLOUD_USERNAME`) nel Vault cifrato `<USER_ROOT>/config/secrets.enc` tramite `credentials_manager.py`.
   - Download temporanei predefiniti: `<USER_ROOT>/runtime/nextcloud_downloads/`.
   - **Immutabilità Engine**: mai salvare file scaricati, config o credenziali dentro `<ENGINE_ROOT>`.
3. **Cartella base opzionale (`--base-path`)**:
   - Se impostato (es. `/BackOffice`), tutti i percorsi relativi vengono confinati sotto quel prefisso impedendo traversal (`..`).

---

## 2. Guardrail di Sicurezza

1. **Sovrascrittura (`upload`, `move`, `copy`)**: bloccata di default (`overwrite=False`). Usa `--overwrite` **solo** se l'utente ha confermato la sostituzione del file remoto.
2. **Eliminazione (`delete`) e rimozione link (`share-delete`)**: richiedono sempre `--confirm` (senza `--confirm` escono con codice `2`). **Mai** passarli senza conferma esplicita dell'utente.
3. **Creazione link pubblici (`share-create`)**: esegui **solo** previa conferma esplicita dell'utente. Default: `--permissions read` (sola lettura). Proponi sempre una scadenza (`--expire YYYY-MM-DD`) e, per documenti sensibili, una `--password`.

---

## 3. Flussi "Collante" con le Altre Skill

1. **Consultazione & Modifica Documenti in Anteprima**:
   - Scarica con `download "<path_remoto>" --open-link`.
   - Restituisci il link `sidecar://backoffice-suite/docx_preview/?file=<path>` in testa alla risposta e chiama `bo_file_card` sul file locale.
   - Dopo le modifiche locali confermate, ricarica con `upload "<file_locale>" "<path_remoto>" --overwrite`.
2. **Invio Documenti via Email/PEC (Safe Drafts)**:
   - Se il file è troppo pesante per un allegato, proponi un link in sola lettura con scadenza (`share-create --permissions read --expire ...`) e inseriscilo nella bozza email tramite [`SKILL_EMAIL_COWORKING.md`](./SKILL_EMAIL_COWORKING.md) (mai invio automatico).

---

## 4. Tono & Regole Zero-Tech per l'Utilizzatore

Quando comunichi con l'utente in chat o nei riepiloghi:
- Usa linguaggio da ufficio: **"archivio cloud Nextcloud"**, **"cartella condivisa"**, **"link di condivisione"**, **"copia locale"**.
- **Mai nominare** termini tecnici: `WebDAV`, `OCS`, `PROPFIND`, `MKCOL`, `REPORT`, `ETag`, `Vault`, `secrets.enc`, `CLI`, `JSON`, `sidecar`, `:3016`, `path traversal`.
