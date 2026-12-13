<!-- RECIPE_META
STATO: BOZZA
INTERFACCIA: NO-COM (UIA - verificare COM al 1o avvio)
PROCESSI: bioteknaplus, biotekna
ENGINE_REV: 1
ULTIMO_UTILIZZO: Mai utilizzato
CHAT_ID: nessuno
-->

# Ricetta App: Biotekna Plus

- **Interfaccia**: `NO-COM (UIA)` — verificare con `cu_script(mode:"com_discover")` al primo avvio reale se il software espone eventuali oggetti COM/OLE; verificare anche il nome esatto dell'eseguibile `.exe` in `cu_observe` e aggiornare `PROCESSI` in Tier 3.
- **Nota**: Bozza iniziale — mappare menu, griglie pazienti e pulsanti export con `cu_inspect` al primo utilizzo.

## Flusso Operativo
1. Rileva finestra con `cu_observe`; se `com_discover` non mostra ProgID utili, procedi via **L1 (`cu_inspect` + `cu_run`)**.
2. Ispeziona i controlli con `cu_inspect(mode:"snapshot", interactive_only:true)` (e `mode:"grid"` se presenti tabelle/elenchi pazienti).
3. **Strategia Export-First (L0A)**: appena possibile esporta referti/storico in **PDF o CSV** su cartella locale e analizzali in Python o aprili nella suite `:3016`.

## Sicurezza & GDPR Art. 9 (Dati Sanitari)
- **Dati particolari/clinici**: trattare anagrafiche e referti bioimpedenziometrici con la massima riservatezza; **mai** trasmettere o caricare dati sanitari verso servizi esterni non espressamente autorizzati dall'utente.
- **Safe Drafts**: nessuna modifica, cancellazione scheda paziente o invio referti senza conferma umana esplicita.
