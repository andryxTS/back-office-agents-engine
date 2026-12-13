# Ricetta COM: Windows Explorer (`Shell.Application`)

## Perché è Oro nel Lavoro a 4 Mani
Quando il titolare ha **Esplora Risorse aperto** e dice *"rinomina questi file"*, *"unisci i PDF che ho selezionato"* o *"lavora nella cartella aperta"*, `Shell.Application` via `cu_script(mode:'com_eval')` legge **in 50 ms e zero focus steal** tutte le cartelle aperte e i **file esattamente selezionati dall'utente**, senza mai fare screenshot né scorrere l'albero UIA!

## 1. Elencare Tutte le Cartelle Aperte + i File Selezionati dall'Utente

    $sh = $null
    try {
      $sh = New-Object -ComObject Shell.Application
      foreach ($w in $sh.Windows()) {
        try {
          $folderPath = $w.Document.Folder.Self.Path
          Write-Output ("FOLDER|" + $folderPath)
          foreach ($item in $w.Document.SelectedItems()) {
            Write-Output ("  SELECTED|" + $item.Path)
          }
        } catch {}
      }
    } finally {
      if ($sh) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($sh) }
    }

## 2. Aprire una Cartella Specifica Davanti all'Utente (o Selezionare un File)
- Apri cartella (via `com_eval`):

    $sh = New-Object -ComObject Shell.Application
    try { $sh.Explore("D:\Preventivi\2026") } finally { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($sh) }

- Oppure seleziona un file specifico appena generato (`explorer.exe /select,"<path>"` via `cu_run(action:'launch_app')`).

## 3. Regola d'Uso
- Una volta ottenuti i path esatti da `SelectedItems()`, elabora i file con **Livello 0A** (Python / script locali / Sidecar `:3016`), mai trascinandoli col mouse!
- `com_eval` blocca intenzionalmente `Remove-Item`/`rm` per sicurezza: non tentare eliminazioni distruttive da `com_eval`.
