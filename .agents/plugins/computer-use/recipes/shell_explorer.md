# Ricetta COM: Windows Explorer, Shell & Stampanti (`Shell.Application` / `WScript.Shell` / `WScript.Network`)

- **ProgID**: `Shell.Application` (finestre Explorer e metadati file), `WScript.Network` (stampanti/drive di rete), `WScript.Shell` (cartelle speciali e collegamenti `.lnk`).
- **Requisiti**: Componenti nativi di Windows, sempre disponibili senza software extra.
- **Safe Drafts Policy**: `com_eval` blocca intenzionalmente `Remove-Item`/`rm` e operazioni distruttive. Usare questa ricetta per **ispezione rapida zero-focus** (cartelle aperte, file selezionati dall'utente, metadati, stampanti), poi elaborare i file con **Livello 0A** (Python / Sidecar `:3016`).
- **Senza istanza aperta**: Se nessuna finestra di Esplora Risorse è aperta, `$app.Windows()` è vuoto (non dà errore).

## 1. Elencare Finestre Explorer Aperte e File Selezionati dall'Utente (`prog_id: "Shell.Application"`)
Chiama `cu_script(mode:"com_eval", prog_id:"Shell.Application", script:"...")`:

```powershell
$wins = $app.Windows()
if ($wins.Count -eq 0) { Write-Output "NO_EXPLORER_WINDOWS"; return }
foreach ($w in $wins) {
  try {
    $url = [string]$w.LocationURL
    if (-not $url.StartsWith("file:")) { continue }
    $path = $w.Document.Folder.Self.Path
    Write-Output ("WIN|" + $w.LocationName + "|" + $path + "|" + $url)
    foreach ($it in $w.Document.SelectedItems()) {
      Write-Output ("  SELECTED|" + $it.Path)
    }
  } catch {}
}
```

## 2. Aprire Cartella Zero-Focus (`Explore`) e Leggere Metadati Estesi File

```powershell
# Apri cartella in Esplora Risorse (senza forzare azioni distruttive):
$dir = "D:\Documenti\Prove Back-Office"
if (Test-Path $dir) { $app.Explore($dir); Write-Output ("EXPLORED: " + $dir) }

# Metadati estesi di un file (Dimensione, Tipo, Autore, Titolo, Pagine, Data modifica):
$ns = $app.Namespace($dir)
$file = $ns.ParseName("Preventivo.pdf")
if ($null -ne $file) {
  foreach ($idx in @(0, 1, 2, 3, 4, 20, 21, 160)) {
    $k = $ns.GetDetailsOf($null, $idx)
    $v = $ns.GetDetailsOf($file, $idx)
    if ($v) { Write-Output ("META[$idx] ${k}: $v") }
  }
}
```

## 3. Elencare Stampanti Locali e di Rete (`prog_id: "WScript.Network"`)
Chiama `cu_script(mode:"com_eval", prog_id:"WScript.Network", script:"...")`:

```powershell
Write-Output "=== WScript.Network EnumPrinterConnections ==="
$conns = $app.EnumPrinterConnections()
for ($i = 0; $i -lt $conns.Count; $i += 2) {
  Write-Output ("PORT: " + $conns.Item($i) + " -> PRINTER: " + $conns.Item($i + 1))
}
Write-Output "=== Get-Printer (Stato e Predefinita) ==="
Get-Printer | Select-Object Name, DriverName, PortName, PrinterStatus, Default |
  ForEach-Object { Write-Output ("PRN|{0}|Status:{1}|Default:{2}|Port:{3}" -f $_.Name, $_.PrinterStatus, $_.Default, $_.PortName) }
```

## 4. Cartelle Speciali Utente (`prog_id: "WScript.Shell"`)
Chiama `cu_script(mode:"com_eval", prog_id:"WScript.Shell", script:"...")`:

```powershell
foreach ($key in @("Desktop", "MyDocuments", "Favorites", "Startup")) {
  Write-Output ($key + " = " + $app.SpecialFolders.Item($key))
}
```
