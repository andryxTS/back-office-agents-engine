# 📐 PROPOSTE E SPECIFICHE ARCHITETTURALI PER COMPUTER USE
> **Documento di Sintesi Strategica & Linee Guida per l'Agente Architetto**  
> *Data Redazione*: 2026-11-15  
> *Ambito*: Plugin Nativo MCP `computer-use` (`ComputerUseWorker.cs` + `mcp-server.mjs`)  
> *Target Workspace*: `d:\Documenti\Sviluppo\back-office-agents-suite`

---

## 1. 🎯 ZERO-FOCUS: DAL DOGMA AL PRINCIPIO PRAGMATICO ("Zero-Focus First, Fallback Intrusivo On-Demand")

### Visione & Regola Operativa
Lo **Zero-Focus** (`AutoSetFocus = 0`, background completo) è il **principio guida primario**, volto a non disturbare l'operatore umano durante il suo lavoro quotidiano al PC. Tuttavia, **non deve diventare un vincolo paralizzante**.

### Matrice Decisionale per l'Agente
```mermaid
flowchart TD
    A["Richiesta di Interazione Desktop"] --> B{"L'azione è eseguibile via UIA nativo in background?<br/>(Invoke, Selection, SetValue, ReadValue, ecc.)"}
    B -->|"SÌ"| C["Esegui in 100% Zero-Focus<br/>(focus_stolen: false)"]
    B -->|"NO (Canvas custom, scorciatoia essenziale,<br/>controllo legacy, app web non accessibile)"| D["Rottura Controllata dello Zero-Focus<br/>(Escalation Automatica Foreground)"]
    D --> E["Porta la finestra in primo piano (SetForegroundWindow)<br/>Esegui Input Fisico / Tastiera / Drag&Drop"]
    E --> F["Rilascia o Ripristina Z-Order Precedente"]
```

1. **Tentativo 1 (Zero-Focus First)**: L'agente tenta sempre prima l'approccio non intrusivo tramite UIA Provider (`IUIAutomation*Pattern`), comandi nativi di barra comandi/ribbon o `PostMessage` mirato.
2. **Escalation Automatica (Senza Blocco)**: Se un'applicazione o un controllo (es. gestionale cloud in canvas web, controllo legacy non-UIA, interazioni che richiedono forzatamente la tabella degli acceleratori come scorciatoie globali) non supporta pattern di background:
   - L'agente è autorizzato a rompere lo zero-focus ed eseguire comandi fisici (`cu_physical_click`, `cu_physical_type`, `SendInput`);
   - **Autonomia decisionale**: non deve chiedere preventivamente il permesso all'utente per l'intrusione a video (sarebbe un rallentamento frustrante), ma deve registrare nella telemetria che è avvenuta un'intrusione controllata (`focus_stolen: true`, `reason: "UIA_PATTERN_UNAVAILABLE"`).

---

## 2. 🤖 DIRETTIVE RIGOROSE PER MODELLI FAST (`flash` e `flash_lite`)

Gli agenti che operano direttamente sui task desktop sono frequentemente modelli più leggeri e veloci (`flash` o `flash_lite`). Per prevenire allucinazioni o tentativi sterili di scorciatoie in background, il **System Prompt / Golden Prompt** iniettato deve essere sintetico e inequivocabile:

1. **Consapevolezza dell'Ambiente**: 
   - *"Le scorciatoie da tastiera (`Ctrl+C`, `Ctrl+V`, `Alt+Freccia`, `Invio`) inviate a una finestra in background VENGONO IGNORATE da Windows se la finestra non ha il focus."*
2. **Priorità dei Metodi**:
   - **Priorità 1**: Pulsanti e controlli UIA (`op: "invoke"`, `op: "select"`, `op: "set_value"`);
   - **Priorità 2**: Coordinate relative UIA tramite `click_at(x, y)` sul bounding rectangle del controllo;
   - **Priorità 3**: Se e solo se i pattern UIA non esistono o non rispondono, attiva il foreground e usa comandi tastiera/mouse fisici.
3. **Verifica Tangibile Obbligatoria**:
   - Vietato dare per scontato il successo di un'azione batch;
   - Ogni step critico (cambio cartella, selezione, comparsa nuovo elemento) deve essere validato leggendo i nodi UIA post-azione (`snapshot_after: true` o `cu_snapshot`).
4. **Vincolo "Safe Drafts by Default" nel Golden Prompt**:
   - L'agente compila i dati, seleziona le opzioni e predispone tutto quanto possibile, salvando in bozza ove consentito;
   - **Divieto categorico** di premere pulsanti di invio definitivo, pagamento, trasmissione o cancellazione irreversibile senza autorizzazione esplicita dell'utente o direttiva espressa di una procedura `PROC-xxx`.

---

## 3. 🖱️ ESTENSIONE TOOL & FEATURE GAP AUDIT (Input Fisico e Virtuale Completo)

Verificare ed estendere la suite di comandi di `ComputerUseWorker.cs` e `mcp-server.mjs`:

| Funzionalità | Stato Attuale | Specifica di Implementazione Necessaria |
| :--- | :--- | :--- |
| **Click Sinistro (`click_at`)** | ✅ Implementato | Win32 PostMessage + fallback UIA |
| **Doppio Click (`double_click_at`)** | ⚠️ Parziale / Da collaudare | `WM_LBUTTONDBLCLK` o sequenza temporizzata `WM_LBUTTONDOWN` ➔ `UP` ➔ `DOWN` ➔ `UP` (`< 150ms`) |
| **Click Destro (`right_click_at`)** | ⚠️ Da consolidare | `WM_RBUTTONDOWN` ➔ `WM_RBUTTONUP` per menu contestuali nativi |
| **Drag & Drop (`drag_and_drop`)** | ❌ Assente | Sequenza fluida: Coordinate Start `(x1, y1)` ➔ `LBUTTONDOWN` ➔ Movimento interpolato (punti intermedi `WM_MOUSEMOVE` per triggerare il drag detector OLE/shell) ➔ Coordinate End `(x2, y2)` ➔ `LBUTTONUP` |
| **Rotella Mouse (`mouse_wheel`)** | ⚠️ Da verificare | `WM_MOUSEWHEEL` con parametro `delta` (+120 / -120) per scroll non-UIA |

---

## 4. 🧩 MODULARITÀ ARCHITETTURALE (De-Monolitizzazione di `ComputerUseWorker.cs`)

Attualmente `ComputerUseWorker.cs` conta oltre **9.600 righe di codice** in un unico file sorgente C#. Questo comporta:
- Rallentamento e saturazione del contesto degli agenti LLM in fase di lettura/modifica;
- Rischio elevato di errori di replace o regressioni collaterali;
- Difficoltà di manutenzione.

### Strategia di Refactoring Consigliata:
Mantenere la compilazione rapida e zero-dipendenze (`csc.exe` / `build.ps1`), scomponendo il worker in **classi parziali (`partial class WorkerEngine`)** o file modulari nella cartella `src/`:
1. `src/Core/Program.cs`: Entry point CLI, dispatching JSON-RPC / stdin-stdout.
2. `src/Engine/WorkerEngine.cs`: Scheletro del ciclo vitale e gestione comandi.
3. `src/Interop/NativeMethods.cs`: P/Invoke Win32 (user32, gdi32, kernel32) e definizioni struct/costanti.
4. `src/Interop/UiaCom.cs`: Wrapper COM low-level per `IUIAutomation2`, walker e pattern.
5. `src/Snapshot/SnapshotWalker.cs`: Generazione snapshot UIA, filtraggio interattivo e attribuzione `ref_id` semantici.
6. `src/Actions/ActionDispatcher.cs`: Esecuzione di `invoke`, `select`, `set_value`, `read_value`.
7. `src/Actions/MouseKeyboardDispatcher.cs`: Coordinate click, `send_keys_post`, `double_click`, `drag_and_drop`, input fisico.
8. `src/Sensors/WatchEngine.cs`: Sensore reattivo UIA (`cu_watch`, `duration_ms`, `settle_ms`, `then_batch`).
9. `src/Telemetry/FocusTelemetry.cs`: Misurazione Z-order, `focus_stolen`, audit DPI.

Lo script di build (`build.ps1`) compilerà semplicemente tutti i file con:
`csc.exe /target:exe /out:... src\*.cs src\**\*.cs`

---

## 5. 🛡️ DIRETTIVA REGINA: PRUDENZA, AZIONI CRITICHE E SISTEMA "SAFE DRAFTS BY DEFAULT"

L'agente che manovra il desktop deve operare secondo il principio di **Integrità Salvaguardata** e allinearsi rigorosamente alla regola sistemica del **Safe Drafts by Default**:

1. **Principio Sistemico "Safe Drafts by Default"**:
   - Di base, il plugin e l'agente desktop **NON inviano bonifici, NON trasmettono fatture SDI, NON inviano email/PEC o dati definitivi ad agenzie/banche/fornitori**.
   - L'agente si limita a: **preparare bozze**, compilare i campi del form, predisporre i documenti/file, validare i dati e salvare lo stato (se l'applicazione consente il salvataggio in bozza).
   - L'invio definitivo o la sottomissione irreversibile **deve essere autorizzato esplicitamente ogni singola volta dall'utente**.

2. **Uniche Eccezioni Ammesse al Bypass del Safe Drafts**:
   Il blocco dell'invio può essere superato **SOLO ED ESCLUSIVAMENTE** in due casi:
   - **Esplicita autorizzazione contestuale dell'utente**: l'utente ordina espressamente in chat di procedere con l'invio (*"procedi con l'invio del bonifico"*, *"invia la distinta"*, *"trasmetti la fattura"*);
   - **Direttiva codificata in una Procedura Certificata (`PROC-xxx`)**: se l'agente sta eseguendo una specifica procedura d'ufficio approvata (es. `PROC-003`) che prevede al suo interno un passaggio deterministico e autorizzato di trasmissione.

3. **Definizione di Azione Critica / Distruttiva**:
   - Sovrascrittura o eliminazione di file esistenti sul filesystem o NAS;
   - Chiusura forzata di applicazioni con modifiche non salvate (dialoghi *"Salvare le modifiche?"*);
   - Pressione di pulsanti come *"Conferma Pagamento"*, *"Invia a SDI"*, *"Elimina Definitivamente"*, *"Applica Modifiche Database"*;
   - Modifica di impostazioni di sistema o chiavi di registro.

4. **Protocollo Human-in-the-Loop per le Direttive dell'Agente Operante**:
   - Nei Golden Prompt e nelle istruzioni per i subagenti esecutivi (`flash`/`flash_lite`), questa direttiva deve essere scolpita come vincolo prioritario:
     * *«Fermati alla predisposizione: compila i campi, prepara la bozza, ma NON cliccare pulsanti di invio/sottomissione/cancellazione irreversibile a meno che l'utente non te l'abbia ordinato esplicitamente o sia previsto dalla procedura PROC-xxx attiva.»*
   - Di fronte all'azione finale, l'agente si ferma e chiede:
     > *"Ho compilato e predisposto tutti i dati per [Azione]. Confermi che posso procedere con l'invio definitivo?"*

---

## 6. 🚨 SISTEMA DI SICUREZZA A 3 LIVELLI: PANIC / STOP BUTTON

Per garantire il pieno controllo e la tranquillità dell'utilizzatore umano, viene introdotta l'architettura di interruzione immediata su 3 livelli complementari:

```
+-------------------------------------------------------------------------------+
|                      ARCHITETTURA PANIC BUTTON (3 LIVELLI)                    |
+-------------------------------------------------------------------------------+
| [LIVELLO 1: UI OVERLAY FLUTTUANTE]                                            |
|  Finestrella TopMost "AI Computer Use - [STOP]"                               |
|  - Appare SOLO durante azioni attive (scrittura/click/batch, non in lettura)  |
|  - Spostabile in qualsiasi angolo, memorizza la posizione in config           |
+-------------------------------------------------------------------------------+
| [LIVELLO 2: SYSTEM TRAY ICON]                                                 |
|  Icona residente nell'area di notifica (Accanto all'orologio di Windows)      |
|  - Stato visibile (Verde: Idle, Giallo: In esecuzione, Rosso: Pausa/Stop)     |
|  - Menu contestuale: "Arresta Automazione", "Kill Worker", "Opzioni"          |
+-------------------------------------------------------------------------------+
| [LIVELLO 3: HARDWARE / GLOBAL KEYBOARD HOOK]                                  |
|  Pressione tasto ESC (o combinazione d'emergenza es. Ctrl+Shift+Esc/Pausa)    |
|  - Hook globale Win32 (WH_KEYBOARD_LL)                                        |
|  - Interrompe istantaneamente il batch in corso (< 10 ms)                     |
|  - Bypass temporaneo intelligente se l'AI deve inviare legittimamente ESC     |
+-------------------------------------------------------------------------------+
```

### Specifiche Tecniche dei 3 Livelli:

#### Livello 1: Floating Overlay Window ("STOP Button")
- **Tecnologia**: Mini-processo leggero C# WPF o WinForms (`StopOverlay.exe`).
- **Comportamento**:
  - `TopMost = true`, borderless o con mini-titlebar draggabile.
  - Testo: *"🤖 AI Desktop Active"* con grande pulsante rosso **[ ■ ARRESTA ]**.
  - **Dinamica di comparsa**: Viene reso visibile (`ShowWindow`) via IPC/named pipe dal worker nel momento esatto in cui parte una sequenza di mutazione (`cu_batch`, `cu_action` con click/type); viene nascosto non appena il worker torna in stato di lettura o idle.
  - **Persistenza coordinate**: Salva le coordinate `(X, Y)` in un file di configurazione locale (`utente/config/overlay_pos.json`) ogni volta che l'utente lo trascina.

#### Livello 2: System Tray Icon
- Icona discreta sempre attiva nel System Tray.
- Fornisce accesso visivo permanente anche se l'overlay dovesse essere coperto o disattivato.
- Click sinistro sull'icona: trigger immediato di cancellazione (`CancelPendingTasks`).

#### Livello 3: Global Keyboard Hook (`ESC` / Hotkey d'Emergenza)
- Il worker registra un hook globale `SetWindowsHookEx(WH_KEYBOARD_LL, ...)`.
- Alla pressione del tasto `ESC`:
  - Se il worker sta eseguendo un'automazione attiva, il token di cancellazione (`CancellationTokenSource`) viene revocato immediatamente;
  - Il worker cessa ogni operazione Win32/UIA in corso ed emette un segnale di stop;
  - **Soppressione Contestuale per Input Legittimo**: Se l'AI deve inviare intenzionalmente un tasto `ESC` a un'applicazione target (es. per chiudere un popup contestuale), imposta un flag atomico interno `SuppressionEscHook = true` per la durata di quell'invio, riattivando l'intercettazione di sicurezza subito dopo.

---

### Prossimi Passi per l'Agente Architetto
Questo documento funge da canovaccio ufficiale per:
1. Scomporre `ComputerUseWorker.cs` in moduli specializzati in `src/`.
2. Progettare e compilare il demone di sicurezza `StopOverlay` (Livelli 1, 2 e 3).
3. Rivedere la documentazione e i Golden Prompt per gli agenti esecutivi (`flash`/`flash_lite`).
