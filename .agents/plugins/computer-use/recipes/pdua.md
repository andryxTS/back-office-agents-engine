<!-- RECIPE_META
STATO: BOZZA
INTERFACCIA: L0B (ChromeBackOffice :9223 - NO COM)
PROCESSI: pdua
ENGINE_REV: 1
ULTIMO_UTILIZZO: Mai utilizzato
CHAT_ID: nessuno
-->

# Ricetta Portale Web: PDUA (Portale Digitale Unico Avvocati)

- **Interfaccia**: `L0B (ChromeBackOffice :9223)` — **portale web autenticato, NON app COM e NON UIA desktop**. Non usare `com_eval` né il browser interno dell'harness (`TypeName: "browser"`).

## Flusso Operativo (`Regola 14` + `REM-003`)
1. **Browser dedicato**: avvia/collega sempre **`ChromeBackOffice :9223`** (`tools/chrome_backoffice.py start` + Playwright `connectOverCDP("http://127.0.0.1:9223")` o `chrome-devtools-mcp`).
2. **Autenticazione una tantum (Tier 0 umano)**: usa `tools/chrome_backoffice.py show` solo per far completare all'avvocato il login iniziale (**SPID / CIE / CNS** + eventuale OTP). **Mai** automatizzare credenziali/PIN/OTP.
3. **Promemoria Cookie per l'utente**: prima del primo accesso ricorda chiaramente all'utente di **NON rifiutare/bloccare i cookie tecnici e di sessione** sul portale, altrimenti `ChromeBackOffice` non mantiene l'autenticazione e dovrà ripetere il login SPID/CIE ad ogni sessione.
4. **Conversione `PROC-xxx`**: per flussi ripetitivi (consultazione fascicoli/scadenze/download atti), consolidare lo script Playwright CDP in `PROC-xxx` (`REM-003`).

## Safe Drafts Policy
- Mai inviare depositi telematici, PEC o istanze legali in autonomia: fermati sempre prima dell'invio definitivo per revisione e conferma dell'avvocato.
