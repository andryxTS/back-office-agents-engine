#!/usr/bin/env node
/**
 * Back-Office Remote Support Client (CLI Fallback — PC Beta Tester / Cliente)
 * Zero external npm dependencies (Node 20+ native fetch).
 * Opt-in temporary session with read_only (default) or full (shell) permission mode.
 */

import readline from 'node:readline';
import { DEFAULT_RELAY_URL, RemoteSupportSession } from './session_core.mjs';

function parseArgs(argv) {
  const args = {
    mode: null,
    relayUrl: process.env.REMOTE_SUPPORT_RELAY_URL || DEFAULT_RELAY_URL,
    nonInteractive: false,
  };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--mode' && argv[i + 1]) {
      args.mode = argv[++i].toLowerCase();
    } else if (a.startsWith('--mode=')) {
      args.mode = a.slice('--mode='.length).toLowerCase();
    } else if (a === '--relay' && argv[i + 1]) {
      args.relayUrl = argv[++i];
    } else if (a.startsWith('--relay=')) {
      args.relayUrl = a.slice('--relay='.length);
    } else if (a === '--non-interactive') {
      args.nonInteractive = true;
    }
  }
  args.relayUrl = args.relayUrl.replace(/\/+$/, '');
  return args;
}

async function askModeInteractive() {
  console.log('');
  console.log('==============================================================');
  console.log('   ASSISTENZA REMOTA BACK-OFFICE SUITE (Sessione Temporanea)  ');
  console.log('==============================================================');
  console.log('Questa finestra apre una sessione sicura e temporanea (60 min)');
  console.log('per permettere al manutentore di verificare log e configurazione.');
  console.log('');
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  const answer = await new Promise((resolve) => {
    rl.question(
      'Premi INVIO per SOLA LETTURA (diagnostica/log/screenshot) oppure scrivi S per consentire anche interventi/terminale: ',
      (ans) => {
        rl.close();
        resolve(ans.trim().toLowerCase());
      }
    );
  });
  return answer === 's' || answer === 'si' || answer === 'sì' || answer === 'y' ? 'full' : 'read_only';
}

async function main() {
  const opts = parseArgs(process.argv);
  let mode = opts.mode;
  if (!mode) {
    mode = opts.nonInteractive ? 'read_only' : await askModeInteractive();
  }
  if (mode !== 'full' && mode !== 'read_only') {
    mode = 'read_only';
  }

  const session = new RemoteSupportSession(opts.relayUrl);

  session.on('command', (ev) => {
    console.log(`[${ev.timeLabel}] ${ev.label} (${ev.method}): ${ev.ok ? 'OK' : `ERRORE (${ev.error})`}`);
  });

  session.on('ended', () => {
    console.log('Sessione chiusa dal manutentore o scaduta. Disconnessione completata.');
    process.exit(0);
  });

  const snap = await session.start({ mode, relayUrl: opts.relayUrl });

  console.log('');
  console.log('==============================================================');
  console.log(`  CODICE SESSIONE:  ${snap.code}`);
  console.log(`  MODALITA':        ${snap.mode === 'full' ? 'INTERVENTO COMPLETO (terminale attivo)' : 'SOLA LETTURA (diagnostica/screenshot)'}`);
  console.log(`  SCADENZA:         ${snap.expiresAt}`);
  console.log('--------------------------------------------------------------');
  console.log('  Invia questo codice al manutentore.');
  console.log('  Premi CTRL+C in qualsiasi momento per disconnetterti subito.');
  console.log('==============================================================');
  console.log('');

  let closing = false;
  async function handleExit() {
    if (closing) return;
    closing = true;
    console.log('\nChiusura sessione di assistenza...');
    await session.stop('sigint');
    process.exit(0);
  }

  process.on('SIGINT', handleExit);
  process.on('SIGTERM', handleExit);
}

main().catch((err) => {
  console.error('[ERRORE FATALE]', err?.message || err);
  process.exit(1);
});
