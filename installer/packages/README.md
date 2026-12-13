# Pacchetti Offline Pre-Scaricati (`installer/packages/`)

Questa cartella (esclusa da Git tramite `.gitignore`) può contenere gli installer ufficiali Windows x64 già scaricati, così durante l'installazione sui PC dei clienti (da chiavetta USB `BackOffice_Installer\installer\packages\`) **l'Installer GUI installa tutto in locale a zero attesa**, usando `winget` solo come fallback per eventuali pacchetti mancanti.

## Struttura riconosciuta automaticamente
- `git/` — Git for Windows x64 (`Git-*-64-bit.exe`)
- `python/` — Python 3.12 x64 (`python-3.12.*-amd64.exe`)
- `node/` — Node.js LTS x64 (`node-v*-x64.msi`)
- `ahk/` — AutoHotkey v2 (`AutoHotkey_2.*_setup.exe`)
- `chrome/` — Google Chrome x64 (`.msi` o `.exe`)
- `gdrive/` — Google Drive for Desktop (`GoogleDriveSetup.exe`)
- `antigravity/` — Antigravity 2.0 (`Antigravity*.exe`)

## Come popolare la cache in 1 comando (dal PC Manutentore)
```powershell
powershell -ExecutionPolicy Bypass -File "installer\download_offline_packages.ps1"
```
Per scaricare direttamente sulla chiavetta USB (es. `E:`):
```powershell
powershell -ExecutionPolicy Bypass -File "installer\download_offline_packages.ps1" -TargetDir "E:\BackOffice_Installer\installer\packages"
```
