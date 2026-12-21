---
name: ottimizzazione-pc
description: Diagnostica in sola lettura e ottimizzazione sicura delle prestazioni di Windows 11 (avvio, servizi/task residui, memoria WebView2, cache/ibernazione, Event Log, DNS ed esclusioni Defender selettive). Workflow sicuro a 2 livelli (utente immediato + 1 script Admin .ps1 trasparente).
---

# Salute & Ottimizzazione PC Windows (Back-Office Agents)

> [!IMPORTANT]
> **Capacità secondaria on-demand**: attivala quando l'utente chiede un controllo salute/velocità del PC, pulizia di file temporanei/cache, riduzione dei programmi in avvio o diagnosi di rallentamenti ed errori Windows.

## 1. Principi di Sicurezza & Tono
1. **Sempre Fase 1 Read-Only prima di agire**: esegui una fotografia completa senza modificare nulla, presenta risultati e proposte in ordine di priorità e applica **solo** gli interventi esplicitamente approvati dall'utente.
2. **Tono italiano da ufficio (Zero-Tech per Utilizzatore)**: spiega cosa conviene migliorare e perché con parole chiare (es. *"programmi che restano attivi in sottofondo"*, *"file temporanei accumulati"*, *"ricerca web integrata nel menu Start"*), evitando gergo tecnico salvo richiesta esplicita.
3. **Limiti rigidi di sicurezza**:
   - **MAI** cancellare documenti personali, cartelle di lavoro o `Downloads`.
   - **MAI** suggerire o avviare aggiornamenti BIOS se il sistema è stabile.
   - **MAI** disabilitare utility OEM essenziali (es. limite carica batteria, tasti `Fn`) senza prima verificare quale singolo servizio/driver causa il problema.
   - **Isolamento desktop (`WinSta0\exebox-*`)**: **NON** terminare o riavviare app GUI dell'utente (es. `AutoHotkey64.exe`, Esplora Risorse) da `run_command`; chiedi all'utente di ricaricarle dalla tray icon.
   - **Zero elevazioni forzate**: raccogli tutte le operazioni che richiedono privilegi di Amministratore in **1 unico script `.ps1`** trasparente, salvato in UTF-8 con BOM e validato sintatticamente prima della consegna.

---

## 2. Checklist Diagnostica Read-Only (7 punti)
Esegui in 1–2 comandi PowerShell UTF-8 (`[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`):

1. **Hardware, OS & Disco**: versione/build Windows, CPU, RAM totale/libera, stato SSD/NVMe (`Healthy`), spazio libero in % su `C:` e `D:`, stato TRIM (`fsutil behavior query DisableDeleteNotify`), profilo energetico (`powercfg /getactivescheme`).
2. **RAM & Processi**: `%CommittedBytesInUse`, `Memory Compression`, top processi raggruppati per nome e **`msedgewebview2.exe` raggruppati per processo padre** (es. `SearchHost`, `WhatsApp`, `GoogleDriveFS`) per individuare il consumo reale nascosto.
3. **Avvio reale**: incrocia **sempre** le chiavi `Run` (`HKCU`/`HKLM`/`WOW6432Node`) con `Explorer\StartupApproved\*` così da **non** proporre la disattivazione di voci già disabilitate dall'utente, più il contenuto delle cartelle `Startup`.
4. **Servizi & Task residui**: elenca i servizi di terze parti in esecuzione automatica e i task pianificati non-Microsoft abilitati (updater/diagnostiche di software vecchi o già spenti all'avvio).
5. **Event Log & Gestione Dispositivi**: raggruppa errori critici/errori degli ultimi 7 giorni in `System` e `Application` (cercando errori ripetitivi di driver/servizi o crash recenti) e controlla `Win32_PnPEntity` con `ConfigManagerErrorCode != 0`.
6. **Spazio recuperabile & Ibernazione**: misura `%TEMP%`, `CrashDumps`, cache sviluppo (`npm-cache`, `pip\cache`), verifica `C:\hiberfil.sys` e gli stati di sospensione supportati (`powercfg /a`, utile per distinguere Standby S3 da S0).
7. **Sicurezza & Rete**: stato `WinDefend`, VBS/HVCI (su PC aziendali consigliare di mantenerlo attivo salvo problemi di latenza audio/ASIO), benchmark DNS live (confronto DNS attuale vs `1.1.1.1` / `8.8.8.8` / `9.9.9.9` su 3 domini).

---

## 3. Esecuzione Sicura a 2 Livelli (solo previa conferma)

### Livello Utente (immediato, senza privilegi Admin)
- **Pulizia cache temporanee**: `%TEMP%`, `npm-cache`, `pip\cache`, `CrashDumps/*.dmp` (saltando silenziosamente file bloccati) con misura esatta **prima → dopo (MB liberati)**.
- **Ricerca web Bing & Widget**:
  - `HKCU:\Software\Microsoft\Windows\CurrentVersion\Search\BingSearchEnabled = 0` e `SearchSettings\IsDynamicSearchBoxEnabled = 0` (riavviando `SearchHost`).
  - Disinstallazione del pacchetto `MicrosoftWindows.Client.WebExperience` se i Widget non servono.
- **Task pianificati utente**: `Disable-ScheduledTask` su task di livello utente (es. updater residui `AdobeAAMUpdater*`, `ZoomUpdateTaskUser*`).
- **Backup prima di ogni edit**: salva sempre una copia `.bak` prima di modificare script o configurazioni dell'utente (es. AutoHotkey).

### Livello Amministratore (1 solo script `.ps1` da lanciare in Terminale Admin)
Salva uno script idempotente (es. `<cartella_documenti>\ottimizza_windows_admin.ps1`) con UTF-8 BOM, controllo privilegi Admin in testa e log `[OK]`/`[SKIP]`/`[ERRORE]` per ogni punto:
1. Eventuale disabilitazione del singolo servizio/driver in errore (`Start = 4`), preservando il resto del software OEM.
2. Policy ricerca/Widget (`HKCU:\Software\Policies\Microsoft\Windows\Explorer\DisableSearchBoxSuggestions = 1`, opzionale `HKLM\...\Dsh\AllowNewsAndInterests = 0`).
3. Servizi e task di sistema residui (`Disabled` o `Manual` in base al caso).
4. Riduzione `hiberfil.sys` mantenendo l'Avvio Rapido: `powercfg /h /type reduced` (se supportato Standby S3 e l'utente non usa l'ibernazione).
5. **Esclusioni selettive Windows Defender**: **solo** se richieste/concordate e limitate a cartelle di codice fidate e cache dev (mai `Downloads` o cartelle generiche).
6. **Cambio DNS opzionale (`[S/N]`)**: mostra la latenza misurata, imposta `1.1.1.1` / `8.8.8.8` solo su conferma, esegue `Clear-DnsClientCache` e stampa il comando di ripristino DHCP (`Set-DnsClientServerAddress -InterfaceAlias "Wi-Fi" -ResetServerAddresses`) per eventuali reti pubbliche con pagina di login (*captive portal*).

---

## 4. Verifica & Chiusura
1. Valida sempre la sintassi dello script `.ps1` con `[System.Management.Automation.Language.Parser]::ParseFile(...)` (richiesti `0` errori).
2. Consegna il comando pronto da incollare in **Terminale (Amministratore)** (`Win+X`) in blocco da 4 backtick:
   ````powershell
   powershell -ExecutionPolicy Bypass -File "<percorso_script.ps1>"
   ````
3. Riporta con chiarezza: cosa è già stato fatto, lo spazio liberato e l'eventuale riavvio consigliato per rendere effettive modifiche a driver/servizi.
