# Ricetta COM: Scanner Windows WIA (`WIA.DeviceManager`)

- **ProgID**: `WIA.DeviceManager` (Windows Image Acquisition, componente nativo di Windows).
- **Requisiti**: Scanner USB o di rete con driver WIA acceso e collegato. Non richiede applicazioni aperte (100% zero-focus, zero finestre popup).
- **Safe Drafts Policy**: Salvare sempre ogni scansione su un **nuovo file** con timestamp e verificare `if (Test-Path $outPath)` prima di `SaveFile(...)` per **non sovrascrivere mai** documenti esistenti.
- **Senza scanner collegato**: `$app.DeviceInfos` è vuoto (o non contiene dispositivi con `Type -eq 1`); lo script termina pulitamente segnalando `NO_WIA_SCANNER`.

## 1. Elencare Scanner WIA Collegati (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"WIA.DeviceManager", script:"...")`:

```powershell
$scanners = @()
foreach ($d in $app.DeviceInfos) {
  if ($d.Type -eq 1) { # 1 = ScannerDeviceType (2 = Camera, 3 = Video)
    $name = $d.Properties.Item("Name").Value
    $mfr  = $d.Properties.Item("Manufacturer").Value
    Write-Output ("SCANNER|ID:{0}|Name:{1}|Mfr:{2}" -f $d.DeviceID, $name, $mfr)
    $scanners += $d.DeviceID
  }
}
if ($scanners.Count -eq 0) { Write-Output "NO_WIA_SCANNER" }
```

## 2. Verificare Proprietà DPI e Modalità Colore dello Scanner

```powershell
$info = $null
foreach ($d in $app.DeviceInfos) { if ($d.Type -eq 1) { $info = $d; break } }
if ($null -eq $info) { Write-Output "NO_WIA_SCANNER"; return }
$dev = $info.Connect()
$item = $dev.Items.Item(1) # Item 1 = piano/alimentatore predefinito
foreach ($propId in @("6146", "6147", "6148", "6151", "6152")) {
  try {
    $p = $item.Properties.Item($propId)
    Write-Output ("PROP[{0}] {1} = {2}" -f $propId, $p.Name, $p.Value)
  } catch {}
}
# 6146=Current Intent (1=Color,2=Grayscale,4=Text), 6147=Horiz DPI, 6148=Vert DPI
```

## 3. Acquisire Una Pagina in PNG su File Locale Nuovo (Safe Draft)
GUID formato PNG: `{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}` (JPEG: `{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}`).

```powershell
$outDir = "C:\Temp\scansioni"
if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Path $outDir -Force | Out-Null }
$ts = Get-Date -Format "yyyyMMdd_HHmmss"
$outPath = Join-Path $outDir ("scan_" + $ts + ".png")
if (Test-Path $outPath) { Write-Output "FILE_ALREADY_EXISTS"; return }

$info = $null
foreach ($d in $app.DeviceInfos) { if ($d.Type -eq 1) { $info = $d; break } }
if ($null -eq $info) { Write-Output "NO_WIA_SCANNER"; return }
$dev = $info.Connect()
$item = $dev.Items.Item(1)
# Impostazioni opzionali (200 DPI, Scala di grigi=2 o Colore=1):
try { $item.Properties.Item("6147").Value = 200; $item.Properties.Item("6148").Value = 200 } catch {}
try { $item.Properties.Item("6146").Value = 1 } catch {}

$img = $item.Transfer("{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}") # PNG
$img.SaveFile($outPath)
Write-Output ("SCAN_OK: " + $outPath + " (" + $img.Width + "x" + $img.Height + ")")
```

## Note Operative
- Aumentare `timeout_ms` a `30000` durante `Transfer(...)`: la scansione fisica impiega 5-15 secondi.
- Dopo il salvataggio del PNG, analizzare il documento con visione nativa (`read_file`) o OCR locale (Livello 0A).
