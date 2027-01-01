---
name: chrome-browser
description: Controllo e automazione interattiva di Google Chrome già aperto dall'utente tramite il subagent nativo 'browser' e i tool MCP chrome_devtools. Da attivare quando l'utente richiede di navigare, testare, verificare, esplorare o interagire con pagine web nel proprio Google Chrome desktop, o usa il comando /browser.
---

# Chrome Browser — Controllo Interattivo con Subagent Nativo & MCP

Usa questa skill quando l'utente richiede di effettuare test, navigazione, verifiche a vista o interazioni su pagine web sfruttando la propria finestra di **Google Chrome desktop già aperta** (ad esempio per sfruttare sessioni autenticate, cookie, estensioni o verificare il comportamento dell'interfaccia dal vivo).

---

## 1. 🛡️ Architettura di Connessione & Regole Fondamentali

1. **Google Chrome è già avviato dall'utente**:
   L'utente apre Chrome con il remote debugging attivo (registrato automaticamente dal browser in `DevToolsActivePort`).
2. **Uso Esclusivo dei Tool MCP `mcp_chrome_devtools_*`**:
   Antigravity include un bridge MCP dedicato che si collega direttamente alla sessione Chrome attiva.
3. **DIVIETO CATEGORICO DI COMANDI DA TERMINALE (in condizioni ordinarie)**:
   - 🛑 **MAI avviare Chrome da shell** (`Start-Process chrome.exe`, comandi PowerShell/CMD): lanciare comandi shell quando Chrome è già aperto causa conflitti di lock sul profilo utente o viene ignorato dal processo principale.
   - 🛑 **MAI sondare porte con `netstat`, `Get-Process`, WMI o curl**: la porta di Chrome è effimera e protetta; tentativi di connessione HTTP grezza generano 404 o timeout di sicurezza.
   - 🛑 **MAI scrivere script Playwright o custom WebSocket** per agganciarsi alla finestra dell'utente: i tool MCP integrati gestiscono l'intera connessione a zero overhead.
4. **Multi-Client & Concorrenza Nativa**:
   Il server MCP `chrome-devtools-mcp` è nativamente multi-client. Più subagent concorrenti possono invocare i tool `mcp_chrome_devtools_*` contemporaneamente sulla stessa finestra o su schede diverse di Chrome senza conflitti né blocchi. Subagent messi in pausa o in stato `idle` non ostacolano né bloccano gli altri agenti.

---

## 2. 🤖 Mandato per l'Orchestratore & Template del Prompt (Golden Prompt)

Quando l'utente richiede di controllare Chrome o usa `/browser`, l'agente orchestratore/principale **DEVE TASSATIVAMENTE**:

1. Invocare `invoke_subagent` specificando:
   - **`TypeName: "browser"`** *(TASSATIVO: solo questo tipo riceve i tool MCP `mcp_chrome_devtools_*`; con `TypeName: "self"` il subagent NON avrà i tool e fallirà)*.
   - **`Model: "flash"`** *(default obbligatorio per `TypeName: "browser"`, salvo diversa richiesta esplicita dell'utente)*.
   - `Role`: ad esempio `"Chrome Browser Controller"` o `"Live Browser Inspector"`.
2. **Utilizzare il Golden Prompt Template Collaudato**:
   Nel campo `Prompt` del subagent, l'orchestratore deve adottare questa formulazione vincolante (adattando solo l'URL e le azioni specifiche richieste dall'utente):

```text
Sei il subagent specializzato browser. L'utente ha richiesto: "[Descrizione compito dell'utente / URL da testare]".

CONFORMITÀ ED ISTRUZIONI VINCOLANTI:
1. SEI UN BROWSER AGENT: usa ESCLUSIVAMENTE i tool MCP mcp_chrome_devtools_* (mcp_chrome_devtools_list_pages, mcp_chrome_devtools_navigate_page, mcp_chrome_devtools_take_snapshot, mcp_chrome_devtools_click, mcp_chrome_devtools_list_console_messages, ecc.).
   🛑 DIVIETO CATEGORICO DI COMANDI DA TERMINALE: Non eseguire MAI comandi PowerShell, cmd, WMI, netstat, curl, o tentativi di avviare Chrome (Start-Process chrome.exe).
2. FIRST ACTION: Inizia subito invocando mcp_chrome_devtools_list_pages per trovare le schede o connetterti a una scheda aperta di Chrome (selezionando il pageId corretto).
3. NAVIGAZIONE & AZIONI:
   - Naviga all'URL target [URL].
   - [Esegui le verifiche richieste: sola lettura/consultazione di filtri/tab o azioni interattive specifiche].
4. CONTROLLO ERRORI:
   - Ispeziona la console con mcp_chrome_devtools_list_console_messages per verificare l'assenza di errori JS o eccezioni non gestite.
   - Controlla il DOM con mcp_chrome_devtools_take_snapshot per verificare assenza di crash, errori 500, o badge/banner di errore a schermo.
5. REPORT & STATO DI ATTESA:
   - Al termine, invia un report dettagliato all'orchestratore via send_message con l'esito delle pagine/azioni verificate ed eventuali anomalie riscontrate.
   - RIMANI IN ATTESA: subito dopo aver inviato il messaggio, cessa immediatamente ogni chiamata a tool e rimani in attesa (non terminare la sessione, non killare, passa allo stato idle per consentire eventuali re-test a staffetta senza pop-up).
```

---

## 3. 🎯 Flusso Esecutivo del Subagent `browser` (Passo-Passo)

Appena il subagent riceve il controllo, segue questa sequenza:

1. **Individuazione Scheda (`list_pages`)**:
   Chiama `mcp_chrome_devtools_list_pages` per elencare le tab aperte. Individua l'ID della pagina (`pageId`) associata all'URL target, oppure usa la prima pagina aperta.
2. **Navigazione (`navigate_page`)**:
   Usa `mcp_chrome_devtools_navigate_page` indicando `pageId` e `url` desiderato.
3. **Ispezione Visiva & DOM (`take_snapshot`)**:
   Usa `mcp_chrome_devtools_take_snapshot` con il `pageId` per acquisire la struttura del documento, identificare selettori, testi, pulsanti o messaggi a schermo.
4. **Interazione Attiva (`click` / `fill`)**:
   Se il compito richiede interazione:
   - `mcp_chrome_devtools_click`: per fare clic su pulsanti, tab, link, menu a tendina o modali.
   - `mcp_chrome_devtools_fill`: per compilare campi di testo, input o ricerche.
   - **Popover/Menu SPA & Portal Asincroni (`click` → `generic` vuoto)**: dopo `click` su menu/dropdown (`haspopup`), se `includeSnapshot: true` restituisce un contenitore vuoto o privo delle voci attese (tipico di React/Vue/Meta/TikTok), attendi ~500 ms e leggi il contenuto reale con `evaluate_script` (passando il `uid` in `args` o interrogando `[role="menu"], [role="dialog"], [role="listbox"]` / overlay visibili) oppure ripeti `take_snapshot(verbose: true)`. Non inventare URL e non assumere limiti da conoscenze datate senza aver letto il menu reale.
5. **Controllo Console & Errori (`list_console_messages`)**:
   Usa `mcp_chrome_devtools_list_console_messages` per verificare se la pagina ha generato avvisi, eccezioni JavaScript, errori di rete o problemi di rendering.
6. **Screenshot Visivo in 1 Turno (`take_screenshot` + `read_file`)**:
   Quando serve verificare visivamente la pagina con `take_screenshot`, passa sempre `filePath` su un path deterministico in `scratch/latest_chrome.png` (es. `<appDataDir>/brain/<conversation-id>/scratch/latest_chrome.png`) e accoda `read_file("<path>/latest_chrome.png")` **nello stesso turno** subito dopo `take_screenshot`. I tool emessi nello stesso turno vengono eseguiti sequenzialmente nell'ordine di emissione: questo elimina il turno extra causato dall'offload MCP su `media_0.*` per immagini `> 8 KB`, risparmiando ~4-5s per screenshot in modo 100% update-proof.

---

## 4. 🔄 Persistenza della Sessione & Riutilizzo nei Cicli Iterativi (Long-Lived Browser Worker)

Nei flussi di sviluppo o collaudo iterativi (es. **Test iniziale ➔ Correzione codice da parte di un coder ➔ Re-test di conferma**), è **FONDAMENTALE NON DISTRUGGERE IL SUBAGENT BROWSER**:

1. **Il Problema del Pop-Up di Conferma su Chrome**:
   Quando si spawna un *nuovo* subagent browser, l'inizializzazione del canale MCP può costringere Google Chrome a mostrare nuovamente all'utente la richiesta di autorizzazione a video ("Consenti / Permetti debug remoto"). Questo interrompe i flussi autonomi in loop e costringe l'utente a confermare manualmente ogni singola volta.
2. **La Soluzione: Mantenere in Vita il Subagent Browser (Zero Ri-Autorizzazioni)**:
   - **NON terminare (killare) il subagent browser** a fine micro-task.
   - Quando il subagent termina il primo controllo, invia il report all'orchestratore tramite `send_message`.
   - **Rilascio Totale & Stato di Riposo Pulito (`idle`)**: Subito dopo aver inviato il messaggio, il subagent **DEVE CESSARE IMMEDIATAMENTE ogni chiamata a tool**. Non deve avviare script da terminale, non deve fare polling né lasciare processi aperti in background. L'arresto totale delle chiamate consente ad Antigravity di portarlo istantaneamente nello stato di riposo pulito (`idle`), evitando che l'harness rimanga bloccata in attesa di processi invisibili e garantendo che l'utente riceva la notifica di completamento lavoro.
   - L'orchestratore memorizza il `conversationId` del subagent browser.
   - Quando è il momento di eseguire il controllo successivo (es. dopo che un altro agente ha corretto il codice e fatto il deploy), l'orchestratore **NON usa `invoke_subagent` per creare un nuovo browser**, ma invia direttamente il nuovo incarico allo stesso subagent esistente tramite:
     `send_message(Recipient: <browser_conversation_id>, Message: "Procedi con la verifica di...")`
3. **Vantaggi Sistemici**:
   - **Zero pop-up su Chrome**: l'autorizzazione concessa all'inizio resta valida e attiva per l'intera sessione;
   - **Zero latenza di handshake**: il subagent ha già la connessione aperta e il `pageId` pronto;
   - **Esecuzione in loop 100% autonoma**: i cicli di caccia agli errori, fix e ri-verifica possono procedere senza che l'utente debba toccare nulla a schermo.
4. **Chiusura Finale (Policy No-Kill `idle`)**: A fine verifica o sessione **NON killare** il subagent browser — lascialo in stato `idle` (costo zero token/CPU, non blocca il browser dell'utente, evita nuovi pop-up di consenso DevTools); `manage_subagents(Action: 'kill', ConversationIds: [...])` è ammesso **solo** in caso di loop bloccato o ordine esplicito dell'utente.

---

## 5. 🧭 Regole Operative Generiche di Default

- **Modalità Cautelativa di Base**:
  Se l'utente non ha richiesto esplicitamente azioni distruttive o mutazioni di dati, operare per impostazione predefinita in sola lettura (navigazione, cambio viste/tab, consultazione filtri, verifica rendering visivo). Se invece l'utente specifica azioni operative (compilazione form, test interattivo di flussi), eseguirle con precisione.
- **Rilevamento Errori & Badge a Video**:
  Monitorare costantemente se a schermo compaiono banner, modali di errore, pillole di eccezione Next.js/React o toast di fallimento. Se visibili, cliccarli per aprirli e leggerne la causa.
- **Verifica Incrociata dei Log Live del Server (`pnpm dev` / Console Backend)**:
  Accanto al controllo della console browser e dei badge/overlay di errore Next.js/React a video, al termine di una sessione di test o navigazione su un server locale è obbligatorio verificare anche i log live del terminale del server di sviluppo (`pnpm dev` o console backend) per intercettare errori a runtime (HTTP 500, eccezioni non gestite, warning o stack trace) e confermare che tutte le rotte abbiano risposto con `200 OK`.
- **Divieto Registrazione Video**:
  Nei collaudi browser non avviare o salvare registrazioni video ausiliarie (`recording.webm`).
- **Reporting Finale**:
  Al termine di ogni run o passaggio, restituire all'orchestratore una sintesi chiara e ordinata delle pagine visitate, delle interazioni effettuate e dell'esito riscontrato tramite `send_message`.

---

## 6. 🚑 Risoluzione Blocchi: Diagnosi "MCP Zombie Process" & Protocollo di Auto-Guarigione (Self-Healing)

Capita raramente che, a seguito di un errore imprevisto o di una sessione anomala, il demone Node del server MCP rimanga incagliato ("processo zombie"). In questo stato, qualsiasi tentativo di connessione va in stallo indefinito.

### A. Fingerprint Univoca dello Stallo
Riconosci questa situazione specifica quando si verificano contemporaneamente:
1. La chiamata a `mcp_chrome_devtools_list_pages` fallisce con:  
   `MCP tool call to server "chrome_devtools" timed out after 1m0s: context deadline exceeded`;
2. La lista delle pagine risulta persistentemente vuota `{}` o irraggiungibile;
3. Su Google Chrome **NON è apparso alcun banner di autorizzazione** ("Consenti debug remoto?");
4. Chiudere e riaprire Chrome NON risolve il problema.

### B. Diagnosi Tecnica
NON si tratta di mancata autorizzazione dell'utente e **NON bisogna MAI chiedere all'utente di chiudere Chrome né di riavviare Antigravity**.  
Il problema è un processo host orfano `chrome-devtools-mcp` (il bridge MCP interno) rimasto congelato che tiene bloccato il socket.

### C. Protocollo di Auto-Risoluzione Immediato (PowerShell Self-Healing)
In presenza di questa fingerprint, l'agente (o l'orchestratore) deve eseguire autonomamente questo comando PowerShell non distruttivo per terminare il demone zombie:

```powershell
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*chrome-devtools-mcp*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

### D. Ripristino Trasparente
- **Zero impatto su Chrome e Antigravity**: Questo comando chiude UNICAMENTE il demone bridge MCP orfano; NON tocca né chiude Google Chrome dell'utente e NON chiude Antigravity.
- **Auto-Respawn istantaneo**: Alla chiamata successiva di `mcp_chrome_devtools_list_pages`, Antigravity riavvia automaticamente un'istanza fresca del server MCP in meno di 2 secondi, ripristinando all'istante la piena connettività senza richiedere alcun intervento manuale all'utente.
