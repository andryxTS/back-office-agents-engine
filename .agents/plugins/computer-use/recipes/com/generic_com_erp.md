# Ricetta Adattiva: Gestionali PMI & Software COM Sconosciuti

## Flusso Standard su un Programma Mai Visto (Zucchetti, TeamSystem, Danea, Mexal, ERP Desktop)

### Passo 1 — Verifica se è Web o Desktop
- Se gira dentro **Chrome / Edge** (es. Zucchetti Infinity, Fatture in Cloud, portali banche/PA) → ferma `computer-use` e passa subito al **Livello 0B (Browser Autenticato CDP)**!
- Se è un'app desktop Windows nativa (Win32, Delphi, WPF, .NET, Access, Visual FoxPro): vai al Passo 2.

### Passo 2 — Scopri al Volo se Espone COM (`com_discover` → `com_inspect`)
1. Controlla la ROT e i server attivi:

    {"mode":"com_discover"}

2. Se noti un ProgID nel software del cliente (es. `Access.Application`, `WScript.Shell`, o un server COM aziendale del gestionale), ispezionane i metodi reali **senza indovinarli**:

    {"mode":"com_inspect","prog_id":"NomeApp.Application","filter":"open|export|doc|item","attach_only":true}

3. Se `com_inspect` restituisce metodi utili, testa prima un'operazione **read-only** via `com_eval` rilasciando sempre l'oggetto nel `finally`:

    $obj = $null
    try {
      $obj = [Runtime.InteropServices.Marshal]::GetActiveObject("NomeApp.Application")
      Write-Output ("VERSION:" + $obj.Version)
    } finally {
      if ($obj) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($obj) }
    }

### Passo 3 — Fallback Pulito a Livello 1 UIA Zero-Focus (90% dei Gestionali Desktop Chiusi)
La maggior parte dei gestionali PMI italiani (TeamSystem, Zucchetti client desktop, Danea Easyfatt, Mexal) **non** espone COM pubblico. Non perdere turni a cercarlo: passa subito a UIA Zero-Focus!
1. `cu_inspect(mode:'snapshot', hwnd:'0x...', interactive_only:true, max_bytes:10000)` per mappare menu e campi.
2. Per tabelle/elenchi fatture/movimenti → usa `cu_inspect(mode:'grid', hwnd:'0x...')` (molto più pulito e veloce dello snapshot intero!).
3. Per pannelli lenti che caricano dentro la stessa finestra → usa **`wait_el`** dentro `cu_run(ops: "...")`:

    invoke @s1:btn_fatture
    wait_el Text:"Caricamento" gone 8000
    wait_el DataGrid:"Elenco" present 5000
    expect Button:"Nuova" enabled

4. Per dialoghi di salvataggio/esportazione `#32770` → pipeline singola cross-window:

    invoke @s1:btn_esporta
    wait #32770 5000
    set Edit:"Nome file" "C:\Temp\export.csv"
    invoke Button:"Salva"
    wait_closed 5000

5. Se l'albero UIA è vuoto (vecchi client Citrix/RDP/canvas custom) → `cu_inspect(mode:'ocr')` prima di ricorrere a `cu_screenshot`.

## Regole di Sicurezza su Gestionali PMI
- **Mai trasmettere** fatture allo SDI, inviare F24, confermare bonifici o contabilizzare chiusure definitive senza conferma esplicita del titolare: fermati sempre alla schermata di riepilogo/bozza!
