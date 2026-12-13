# Computer-Use MCP Plugin (`computer-use` v2.7.0 — 6 Tool Eager `cu_*`)

Plugin MCP unificato per **Antigravity 2.0 Standalone** su Windows 10/11 che combina **OS Vision (DPI-Aware V2)**, **Bridge Level 0C COM/JSX/DeepLink (`cu_script`)**, **automazione desktop "Zero-Focus First, Fallback Intrusivo On-Demand" (`IUIAutomation2::AutoSetFocus = 0`)**, **DSL `ops` v2 con `expect`/`wait_el`**, **sensore reattivo (`cu_watch`)**, **Safe Drafts by Default (3 Tier)** e **Panic / Stop Button a 3 livelli (`StopOverlay.exe` + System Tray + Hook `ESC`)** in un unico server MCP ad alte prestazioni senza dipendenze npm esterne.

## Caratteristiche Principali

1. **Decision Ladder L0A–L2 & Principio "Zero-Focus First, Fallback Intrusivo On-Demand"**:
   - **Level 0C (`cu_script`)**: Operazioni dirette zero-focus su app aperte via COM (`office_live` Excel/Word/PowerPoint, `adobe_jsx` Photoshop/Illustrator con `wrap_history: true`, `com_discover` + ricette lazy `recipe_help`) e bozze sicure `deeplink` (`whatsapp://`, `tg://`, `mailto:`).
   - **Level 1 (Zero-Focus First)**: Tutte le operazioni GUI standard usano UIA Provider (`IUIAutomation*Pattern`), MSAA o `PostMessage` mirato in background (`AutoSetFocus = 0`, `focus_stolen: false`) tramite `cu_inspect` (diff-first) e `cu_run`.
   - **Level 2 (Escalation Automatica Controllata)**: Se l'azione richiesta non è eseguibile in background (es. canvas custom, gestionale cloud in canvas web, scorciatoia globale essenziale, controllo legacy non-UIA), l'agente è autorizzato a portare temporaneamente la finestra in primo piano (`SetForegroundWindow`) tramite `cu_run` (`atomic_physical: true` / `allow_foreground_fallback: true` / `physical_click` / `physical_type` con `InputLockGuard` e Micro-Idle) e ripristinare lo Z-Order precedente.
   - **Autonomia Decisionale**: Nessuna richiesta di permesso preventivo all'utente per il cambio focus, ma tracciamento obbligatorio nella telemetria (`focus_stolen: true`, `reason: "UIA_PATTERN_UNAVAILABLE"`).
2. **Direttiva Regina "Safe Drafts by Default" (3 Tier)**:
   - **Tier 0**: Blocco assoluto su password manager, UAC, credenziali/OTP e sicurezza OS.
   - **Tier 1**: Letture, compilazioni, bozze salvate e modifiche reversibili (`wrap_history: true`).
   - **Tier 2**: Invii definitivi (bonifici, fatture SDI, email/PEC/WhatsApp/Telegram, eliminazioni/sovrascritture file) — l'agente si ferma alla bozza; l'esecuzione richiede conferma umana out-of-band su `StopOverlay` o procedura certificata `PROC-xxx`.
3. **Sistema di Sicurezza a 3 Livelli: Panic / Stop Button (`StopOverlay.exe`)**:
   - **Stato 0 (Lettura/Idle)**: Zero overlay a schermo, solo icona discreta nella System Tray (Verde).
   - **Stato 1 (Background UIA/PostMessage)**: 4 Panic Button rossi ai 4 angoli di `WorkingArea` (`TopMost`, `WS_EX_NOACTIVATE`, `"■ ARRESTA (ESC)"`), input utente 100% libero.
   - **Stato 2 (Controllo Fisico/Foreground)**: 4 angoli + Overlay Centrale semi-trasparente click-through durante `InputLockGuard`, con hook `WH_KEYBOARD_LL` su `ESC` (`< 10ms`) e conferma Tier 2 out-of-band.
4. **OS Vision DPI-Aware V2 (`cu_observe`) & Integrazione `:3016` (`bin/suite-integration.mjs`)**:
   - Topologia multi-monitor, Z-order Win32 con occlusione 2D (`exclude_harness: true` default), superfici Shell (`include_shell: true`), finestre senza titolo (`include_untitled: true`), COM Explorer / Office ROT, URL/tab browser via UIA, risoluzione percorsi con Everything CLI (`es.exe`), `:3016/api/active-context`, `:3016/api/list-docs`, `nas_search` (SQLite FTS5) e diagnostica/rebuild (`include_status: true`, `rebuild: true`).
5. **DSL `ops` v2, Combo Tastiera+Mouse & Batch Atomico (`cu_run`)**:
   - Unifica in un solo tool azione singola (`action`) e pipeline multi-step tramite **DSL `ops` v2** (preferito per `>= 2` step: `invoke`, `toggle`, `click`, `clicks`, `drag`, `drags`, `set`, `type`, `keys`, `sleep`, `wait`, `wait_closed`, `expect`, `wait_el`) oppure array strutturato `steps`.
   - Supporta `modifiers` (`["shift"]`, `["ctrl","shift"]`, `["alt"]`, `["win"]`), `button` (`"left"|"right"|"middle"|"double"`), `hold_ms`, polilinee multi-punto `points`, `scroll` (`delta`, `repeat`, `axis`), `keep_popup_open: true` (rilevamento popup cross-PID `#32768` / `Xaml_WindowedPopupClass`), e primitive componibili `key_down`/`key_up`/`mouse_move`/`mouse_down`/`mouse_up` dentro `cu_run(..., atomic_physical: true)` con rilascio garantito in `finally`.
6. **Superfici Windows Desktop, Taskbar & System Tray (`include_shell`, `shell_target`, `class_name`)**:
   - `cu_observe(include_shell: true)` enumera Desktop (`Progman`/`WorkerW`), Taskbar (`Shell_TrayWnd`, `Shell_SecondaryTrayWnd`), Tray Overflow (`TopLevelWindowForOverflowXamlIsland`) e `#32768`;
   - `cu_inspect`, `cu_run`, `cu_screenshot` e `cu_watch` accettano alias semantici **`shell_target: "desktop" | "taskbar" | "tray" | "tray_overflow" | "shell_tray" | "start_menu" | "context_menu"`** (e `class_name`).
7. **Architettura Modulare C# (`src/`) & Compilazione JIT Lock-Free (`csc.exe`)**:
   - Il worker C# 5 è organizzato in moduli specializzati sotto `.agents/plugins/computer-use/src/`:
     1. `src/Core/Program.cs`: Entry point CLI, dispatching JSON-RPC / NDJSON stdin-stdout.
     2. `src/Engine/WorkerEngine.cs` + `src/Engine/InputLockGuard.cs`: Ciclo vitale, classificazione finestre shell/popup e hook selettivi `WH_KEYBOARD_LL`/`WH_MOUSE_LL` (`AI_MAGIC_TAG`).
     3. `src/Interop/NativeMethods.cs`: P/Invoke Win32 (`user32`, `gdi32`, `kernel32`) e costanti input/window/VK estese.
     4. `src/Interop/UiaCom.cs`: Wrapper COM low-level per `IUIAutomation2` (VTable Slot 58/59 `AutoSetFocus = 0`), walker e pattern.
     5. `src/Snapshot/SnapshotWalker.cs`: Snapshot UIA diff-first (`ref_id` semantici), elenco finestre/shell e rilevamento popup cross-PID.
     6. `src/Actions/ActionDispatcher.cs`: Esecuzione unificata UIA/MSAA/Win32, DSL `ops` v2 (`expect`/`wait_el`), routing combo/shell, `#32768` fallback e batch atomico.
     7. `src/Actions/MouseKeyboardDispatcher.cs`: Coordinate/physical click, `modifiers`, `hold_ms`, polilinee `points`, wheel, chords e primitive `key_down`/`mouse_down`.
     8. `src/Sensors/WatchEngine.cs`: Sensore reattivo UIA (`cu_watch`, `duration_ms`, `settle_ms`, `then_ops`, `then_batch`).
     9. `src/Telemetry/FocusTelemetry.cs`: Risoluzione target shell, Z-order, `focus_stolen` e DPI.
   - `bin/mcp-server.mjs` e `build.ps1` compilano tutti i moduli `src\**\*.cs` (e `StopOverlay.exe`) in `bin/cache/ComputerUseWorker_<hash8>.exe` con fallback precompilato in `bin/prebuilt/ComputerUseWorker.exe`.

## Catalogo dei 6 Tool Eager MCP (`cu_*`)

| Tool | Scopo Principale | Parametri & Note Chiave |
| :--- | :--- | :--- |
| **`cu_observe`** | Visione completa OS, finestre Z-order, Shell, Suite `:3016` & diagnostica/rebuild | `exclude_harness`, `include_shell`, `include_untitled`, `include_suite` (`true`), `with_url/tabs/com`, `include_status`, `rebuild`, `session` |
| **`cu_inspect`** | Ispezione zero-focus unificata (`snapshot`, `find`, `grid`, `ocr`) | `mode: "snapshot"\|"find"\|"grid"\|"ocr"`, `hwnd`/`shell_target`, `diff` (diff-first), `filter_text` (`a\|b`), `interactive_only`, `region`, `parent_ref`, `max_rows` |
| **`cu_run`** | Esecuzione singola (`action`) o pipeline atomica via DSL `ops` v2 / `steps` | `hwnd`/`shell_target`, `ops` (preferito `>= 2` step: `expect`/`wait_el`/`wait`/`wait_closed`), `steps`, `action`, `ref`, `atomic_physical`, `snapshot_after`, `screenshot_after`, `keep_popup_open` |
| **`cu_screenshot`** | Cattura zero-focus finestra, Shell o multi-monitor con griglia 1:1 & `crop` | `hwnd`/`shell_target`, `scope`, `grid` (`true`), `crop: {x,y,w,h}`, `max_dim` (`1280`) |
| **`cu_script`** | Bridge Level 0C zero-focus: COM nativo, Office live, Adobe JSX, DeepLink & ricette | `mode: "com_discover"\|"office_live"\|"adobe_jsx"\|"deeplink"\|"recipe_help"\|"com_inspect"\|"com_eval"`, `app`, `op`, `code`/`wrap_history`, `phone`/`to`/`body`, `name`, `prog_id` |
| **`cu_watch`** | Sensore e Trigger Reattivo Zero-Focus (Guardian Mode) | `hwnd`/`ref`/`shell_target`, `condition` (`changed`, `equals`, `appears`, ecc.), `expected`, `settle_ms`, `timeout_ms`, `then_ops`, `then_batch` |

## Build & Collaudo E2E

```powershell
# 1. Compila i moduli C# in src/ e StopOverlay con csc.exe (popola bin/cache/ e bin/prebuilt/)
.\build.cmd

# 2. Test End-to-End standard silenzioso (JSON-RPC, 6 tool Eager, unit JS, zero finestre aperte)
node .\scripts\test-e2e.mjs

# 3. Suite Live GUI opzionale (apre/manipola Calcolatrice, Notepad, Paint, Canvas WinForms)
node .\scripts\test-e2e.mjs --gui
```
