<!-- RECIPE_META
STATO: BOZZA
INTERFACCIA: NO-COM (Guardrail Tier 0/2 + L0A .p7m)
PROCESSI: arubasign, gosign, dike, firma4ng, signercert
ENGINE_REV: 1
ULTIMO_UTILIZZO: Mai utilizzato
CHAT_ID: nessuno
-->

# Ricetta Guardrail: Firma Digitale (ArubaSign / GoSign / Dike / Firma4NG)

- **Interfaccia**: `NO-COM` — **Guardrail di Sicurezza Tier 0 / Tier 2**. Nessun server COM; **vietata** qualsiasi automazione autonoma dell'atto di firma.

## Regola Operativa Netta
1. **Per leggere, verificare o estrarre file firmati `.p7m` / `.pdf` (L0A)**:
   - **MAI** aprire il software di firma digitale.
   - Usa **L0A**: `tools/fatturapa_engine.py`, Python/OpenSSL oppure apri il `.p7m` direttamente nella suite `:3016` (`?file=...`).
2. **Per apporre una firma digitale (Tier 0 — Blocco Assoluto)**:
   - La firma digitale ha **valore legale vincolante e irreversibile** e richiede **PIN, OTP o Smartcard/Token USB**.
   - **Divieto assoluto** di inserire PIN/OTP, interagire con dialoghi di sicurezza/smartcard o cliccare pulsanti *Firma* / *Conferma*.
   - L'agente può solo preparare il documento sorgente sul percorso concordato, informare l'utente che è pronto per la firma e **fermarsi**.
