<!-- RECIPE_META
STATO: BOZZA
INTERFACCIA: NO-COM (UIA + Shortcut + L0A .prproj/ffmpeg)
PROCESSI: adobe premiere pro, premiere
ENGINE_REV: 1
ULTIMO_UTILIZZO: Mai utilizzato
CHAT_ID: nessuno
-->

# Ricetta App: Adobe Premiere Pro

- **Interfaccia**: `NO-COM` — a differenza di Photoshop e Illustrator, Premiere Pro su Windows **non** espone un server COM (`Premiere.Application`) né supporta `adobe_jsx` via COM. **Non sprecare turni su `com_eval` o `adobe_jsx`.**
- **Nota**: Bozza iniziale — verificare pannelli e scorciatoie attive con `cu_inspect` / `cu_screenshot` al primo utilizzo.

## Flusso Operativo
1. **L0A per media e progetti chiusi (preferito)**:
   - Conversioni, tagli, estrazione audio, concatenazioni e thumbnail: usa `ffmpeg` / `ffprobe` in Python/shell (zero UI).
   - Ispezione struttura progetto `.prproj`: è un file **XML compresso gzip** — leggibile in sola lettura con Python `gzip` + `xml.etree.ElementTree`.
2. **L1/L2 su Premiere aperto**:
   - Verifica `hwnd` con `cu_observe` e mappa pannelli con `cu_inspect(mode:"snapshot", interactive_only:true)`.
   - Usa shortcut standard affidabili: `Ctrl+S` (salva), `Ctrl+Z` (annulla), `Ctrl+M` (Esporta Media), `Space` (play/pausa), `I`/`O` (Mark In/Out).
   - Per la timeline (canvas non-UIA), usa `cu_screenshot(grid:true)` solo quando indispensabile.

## Safe Drafts Policy
- Mai sovrascrivere file sorgente originali, eliminare sequenze o avviare export/pubblicazioni finali senza conferma esplicita (`Ctrl+S` o copia progetto).
