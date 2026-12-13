# Ricetta COM: SAP GUI for Windows Scripting (`SapROTWr.CSapROTWrapper`)

- **ProgID**: `SapROTWr.CSapROTWrapper` (aggancio SAP GUI Scripting via ROT).
- **Requisiti**: SAP GUI aperto e loggato + RZ11 `sapgui/user_scripting = TRUE` + opzione client *Abilita scripting* attiva.
- **Safe Drafts Policy (ASSOLUTA)**: Solo **lettura** o **bozza**. **DIVIETO CATEGORICO** di inviare Salva (`sendVKey(11)`), registrare fatture/prima nota (`FB01`, `MIRO`), confermare ordini (`ME21N`, `VA01`) o movimenti merce (`MIGO`) senza conferma umana out-of-band.
- **Senza istanza aperta**: Se `$app.GetROTEntry("SAPGUI")` o `GetScriptingEngine()` è `$null`, uscire subito.

## 1. Aggancio Sessione Attiva e Info Schermata (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"SapROTWr.CSapROTWrapper", script:"...")`:
```powershell
$rot = $app.GetROTEntry("SAPGUI")
if ($null -eq $rot) { Write-Output "NO_SAP_GUI"; return }
$engine = $rot.GetScriptingEngine()
if ($null -eq $engine -or $engine.Children.Count -eq 0) { Write-Output "NO_SAP_CONNECTION"; return }
$conn = $engine.Children(0)
if ($conn.Children.Count -eq 0) { Write-Output "NO_SAP_SESSION"; return }
$sess = $conn.Children(0); $info = $sess.Info
Write-Output ("SYS:{0} | CLIENT:{1} | USER:{2} | TCODE:{3}" -f $info.SystemName, $info.Client, $info.User, $info.Transaction)
Write-Output ("TITLE: " + $sess.findById("wnd[0]/titl").Text + " | STATUS: " + $sess.findById("wnd[0]/sbar").Text)
```

## 2. Leggere Campi in `wnd[0]/usr/...` (`findById`)
```powershell
$rot = $app.GetROTEntry("SAPGUI"); if ($null -eq $rot) { Write-Output "NO_SAP_GUI"; return }
$sess = $rot.GetScriptingEngine().Children(0).Children(0)
$shown = 0
foreach ($c in $sess.findById("wnd[0]/usr").Children) {
  if ($shown -ge 40) { Write-Output "TRUNCATED_40"; break }
  Write-Output ("{0} | {1} | {2}" -f $c.Id, $c.Type, $c.Text); $shown++
}
```

## 3. Leggere Griglie ALV (`GuiGridView`: `RowCount`, `ColumnOrder`, `GetCellValue`)
```powershell
$rot = $app.GetROTEntry("SAPGUI"); if ($null -eq $rot) { Write-Output "NO_SAP_GUI"; return }
$sess = $rot.GetScriptingEngine().Children(0).Children(0)
$grid = $sess.findById("wnd[0]/usr/cntlGRID1/shellcont/shell") # Id dallo step 2
$cols = @(); for ($i = 0; $i -lt $grid.ColumnOrder.Count; $i++) { $cols += $grid.ColumnOrder.Item($i) }
Write-Output ("ROWS:{0} | COLS:{1}" -f $grid.RowCount, ($cols -join ", "))
for ($r = 0; $r -lt [Math]::Min(25, [int]$grid.RowCount); $r++) {
  $vals = foreach ($col in ($cols | Select-Object -First 8)) { $grid.GetCellValue($r, $col) }
  Write-Output ("R" + $r + ": " + ($vals -join " | "))
}
```

## 4. Navigazione Transazione in Sola Lettura / Bozza
```powershell
$rot = $app.GetROTEntry("SAPGUI"); if ($null -eq $rot) { Write-Output "NO_SAP_GUI"; return }
$sess = $rot.GetScriptingEngine().Children(0).Children(0)
$sess.findById("wnd[0]/tbar[0]/okcd").Text = "/nVA03" # VA03/FB03/MM03 sola visualizzazione
$sess.findById("wnd[0]").sendVKey(0)
Write-Output ("NOW_TCODE: " + $sess.Info.Transaction + " | " + $sess.findById("wnd[0]/titl").Text)
# SAFE DRAFT: MAI sendVKey(11) (Salva) o registrazioni senza OK umano!
```
