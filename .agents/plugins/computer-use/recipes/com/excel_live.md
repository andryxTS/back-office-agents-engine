# Ricetta COM: Excel Live (`Excel.Application`)

## Quando usarla
- **Solo** se il file Excel è **già aperto a schermo** dall'utente (lavoro a 4 mani).
- Se il file è chiuso su disco → usa **Livello 0A** (Python `openpyxl`/`pandas` o Sidecar `:3016`), MAI aprire Excel via GUI.

## Via Rapida Built-in (`cu_script` mode `office_live`)
1. Ispeziona cartella/fogli/selezione attiva:

    {"mode":"office_live","app":"excel","op":"info"}

2. Leggi un intervallo (default `UsedRange`, max 500 celle):

    {"mode":"office_live","app":"excel","op":"read_range","sheet":"Preventivo","range":"A1:F30"}

3. Scrivi singola cella o formula (lascia `save: false` per Safe Drafts!):

    {"mode":"office_live","app":"excel","op":"write_cell","sheet":"Preventivo","cell":"D12","formula":"=SUM(D2:D11)","save":false}

4. Scrivi matrice 2D in un solo colpo (zero focus steal):

    {"mode":"office_live","app":"excel","op":"write_range","range":"A2:C3","values":[["Voce A",2,150],["Voce B",1,300]],"save":false}

## Regole Critiche Excel COM (Italia)
- **Formule in INGLESE**: `.Formula` (usato da `write_cell`) richiede SEMPRE nomi inglesi e virgola (es. `=SUM(A1:A10)`, `=IF(B2>0,B2*0.22,0)`, `=VLOOKUP(...)`). Solo `.FormulaLocal` accetta l'italiano (`=SOMMA(A1:A10)`).
- **Numeri**: passa numeri JSON (`150.5`), non stringhe `"150,50"`, così Excel formatta correttamente secondo le impostazioni italiane.

## Operazioni Avanzate via `com_eval` (Export PDF / Formattazione / AutoFit)
Rilascia sempre i riferimenti COM nel blocco `finally` per evitare processi `EXCEL.EXE` zombie:

    $xl = $null; $wb = $null; $ws = $null
    try {
      $xl = [Runtime.InteropServices.Marshal]::GetActiveObject("Excel.Application")
      $wb = $xl.ActiveWorkbook
      $ws = $wb.ActiveSheet
      $ws.Columns.AutoFit() | Out-Null
      # Export PDF senza salvare modifiche sul file originale (Type 0 = xlTypePDF)
      $wb.ExportAsFixedFormat(0, "C:\Temp\anteprima.pdf")
      Write-Output ("OK:" + $wb.Name + " -> C:\Temp\anteprima.pdf")
    } finally {
      if ($ws) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($ws) }
      if ($wb) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($wb) }
      if ($xl) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($xl) }
    }

## Sicurezza & Errori Comuni
- `COM_APP_NOT_RUNNING`: Excel non è aperto → passa a Python/Sidecar `:3016`.
- Errore `0x800AC472` (`VBA_E_IGNORE`): l'utente sta editando una cella (cursore lampeggiante dentro la cella). Chiedi all'utente di premere `Invio`/`Esc` oppure attendi e riprova.
