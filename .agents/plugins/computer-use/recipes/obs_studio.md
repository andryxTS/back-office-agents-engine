<!-- RECIPE_META
STATO: BOZZA
INTERFACCIA: WEBSOCKET (obs-websocket v5 :4455) + CLI + UIA (Qt)
PROCESSI: obs64, obs32, obs
ENGINE_REV: 1
ULTIMO_UTILIZZO: Mai utilizzato
CHAT_ID: nessuno
-->

# Ricetta App: OBS Studio

- **Interfaccia**: `WEBSOCKET` nativo (`obs-websocket v5` su `ws://127.0.0.1:4455` da OBS 28+) + CLI + `UIA (Qt)`. **Nessun server COM** su Windows: non tentare `com_eval`.
- **Nota**: Bozza iniziale — verificare al primo utilizzo se `obs-websocket` è abilitato (`Strumenti -> Impostazioni Server WebSocket`).

## Flusso Operativo (Zero-Focus prima, UIA dopo)
1. **Livello WebSocket v5 (preferito, zero focus)**: se attivo su `:4455`, usa uno script Python/Node locale (via WebSocket JSON) per leggere stato (`GetSceneList`, `GetRecordStatus`, `GetStreamStatus`) o cambiare scena/avviare registrazione senza rubare il focus.
2. **CLI avvio**: `obs64.exe --scene "<NomeScena>" --startrecording` (solo se richiesto).
3. **Fallback UIA (`Qt`)**: trova `hwnd` con `cu_observe`, mappa i controlli con `cu_inspect(mode:"snapshot", interactive_only:true)` (pulsanti *Avvia registrazione*, *Avvia diretta*, lista *Scene*/*Fonti*).

## Safe Drafts Policy (Tier 2)
- **Conferma obbligatoria**: mai avviare/fermare uno streaming live (`StartStream`) o modificare chiavi di trasmissione/profili RTMP senza conferma esplicita dell'utente.
