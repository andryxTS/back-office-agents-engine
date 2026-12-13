# Ricetta COM: SolidWorks Live (`SldWorks.Application`)

- **ProgID**: `SldWorks.Application`
- **Requisiti**: SolidWorks desktop aperto con parte (`.sldprt`), assieme (`.sldasm`) o tavola (`.slddrw`) attivo. Pensata per uffici tecnici e officine meccaniche PMI.
- **Safe Drafts Policy**: Operare in **sola lettura** (proprietà personalizzate, distinta/componenti) ed **export su nuovi percorsi** `.step`/`.pdf`. **MAI** sovrascrivere i file CAD originali (`.sldprt`/`.sldasm`/`.slddrw`) senza conferma esplicita.
- **Senza istanza aperta**: Controllare **SEMPRE** prima con `cu_observe` / `Get-Process SLDWORKS -ErrorAction SilentlyContinue` che SolidWorks sia già avviato! Se chiuso, `prog_id:"SldWorks.Application"` avvierebbe l'intero CAD (pesante).

## 1. Documento Attivo, Tipo e Configurazione (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"SldWorks.Application", script:"...")`:

```powershell
$doc = $app.ActiveDoc
if ($null -eq $doc) { Write-Output "NO_ACTIVE_SW_DOC"; return }
$typeMap = @{ 1 = "Part"; 2 = "Assembly"; 3 = "Drawing" }
$t = [int]$doc.GetType()
$cfg = $doc.ConfigurationManager.ActiveConfiguration
Write-Output ("TITLE: " + $doc.GetTitle())
Write-Output ("PATH: " + $doc.GetPathName())
Write-Output ("TYPE: " + $typeMap[$t] + " (" + $t + ") | CFG: " + $(if ($cfg) { $cfg.Name } else { "" }))
```

## 2. Leggere Custom Properties (`CustomPropertyManager`)

```powershell
$doc = $app.ActiveDoc
if ($null -eq $doc) { Write-Output "NO_ACTIVE_SW_DOC"; return }
# "" = proprietà globali file; passare $doc.ConfigurationManager.ActiveConfiguration.Name per quelle di configurazione
$cpm = $doc.Extension.CustomPropertyManager("")
$names = $cpm.GetNames()
if ($null -eq $names) { Write-Output "NO_CUSTOM_PROPS"; return }
foreach ($n in $names) {
  $val = ""; $res = ""
  [void]$cpm.Get4($n, $false, [ref]$val, [ref]$res)
  Write-Output ("PROP|" + $n + "|Raw:" + $val + "|Resolved:" + $res)
}
# Nota: in C#/PowerShell avanzato disponibile anche $cpm.GetAll3([ref]$pNames,[ref]$pTypes,[ref]$pVals,[ref]$pRes,[ref]$pLink)
```

## 3. Elenco Componenti di un Assieme (`GetComponents($true)`)

```powershell
$doc = $app.ActiveDoc
if ($null -eq $doc -or [int]$doc.GetType() -ne 2) { Write-Output "NOT_AN_ASSEMBLY"; return }
$comps = $doc.GetComponents($true) # $true = solo primo livello; $false = ricorsivo completo
Write-Output ("COMPONENTS_COUNT: " + $comps.Length)
$shown = 0
foreach ($c in $comps) {
  if ($shown -ge 80) { Write-Output "TRUNCATED_80"; break }
  Write-Output ("COMP|{0}|Suppressed:{1}|Path:{2}" -f $c.Name2, $c.IsSuppressed(), $c.GetPathName())
  $shown++
}
```

## 4. Export Sicuro Copia STEP e PDF (`Extension.SaveAs3` — Mai Sovrascrivere!)

```powershell
$doc = $app.ActiveDoc
if ($null -eq $doc) { Write-Output "NO_ACTIVE_SW_DOC"; return }
$orig = $doc.GetPathName()
# Export STEP (solo Part/Assembly) o PDF (Drawing/3D PDF) su percorso nuovo distinto:
$outPath = if ([int]$doc.GetType() -eq 3) { "C:\Temp\tavola_export.pdf" } else { "C:\Temp\modello_export.step" }
if ($outPath -eq $orig) { Write-Output "BLOCKED_OVERWRITE"; return }
$err = 0; $warn = 0
# version=0 (swSaveAsCurrentVersion), options=2 (swSaveAsOptions_Copy -> non altera il doc aperto!)
$ok = $doc.Extension.SaveAs3($outPath, 0, 2, $null, $null, [ref]$err, [ref]$warn)
Write-Output ("EXPORT_OK:{0} | ERR:{1} | WARN:{2} | FILE:{3}" -f $ok, $err, $warn, $outPath)
```
