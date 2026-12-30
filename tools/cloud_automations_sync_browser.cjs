#!/usr/bin/env node
'use strict';

/**
 * tools/cloud_automations_sync_browser.cjs
 * ----------------------------------------
 * Worker Playwright CDP (:9223) per ispezionare e sincronizzare in sicurezza
 * le Cloud Automations Telegram su Antigravity Web
 * (`https://antigravity.google.com/remote/sidecars`).
 *
 * Allineato al DOM reale di Antigravity Web (v2.43+):
 * - Pulsante creazione: `+ New` (filtro esatto che esclude `+ New Conversation` in sidebar).
 * - Editor inline (non `[role="dialog"]`, usato dai toast di notifica).
 * - Dropdown in portale Base UI (`[data-base-ui-portal]`), senza `button`/`li` generici.
 * - Eliminazione riga tramite hover + click Playwright su `⋮` (`Actions`/`More`) + `Delete`.
 * - Refresh sicuro 4h -> 2h dei prompt su slot omonimi dopo la creazione dei nuovi slot.
 *
 * - Default safe: `--dry-run` (solo diff, nessuna modifica).
 * - Tocca ESCLUSIVAMENTE le automazioni che corrispondono a `managed_name_regex`
 *   (default `/\btelegram\b/i`).
 * - Usa `tools/cdp_helper.cjs` (`connectHiddenPage`, zero focus steal).
 * - Output: singolo oggetto JSON UTF-8 su stdout + process.exit(0).
 */

const fs = require('fs');
const {
  DEFAULT_PORT,
  connectHiddenPage,
  isCdpReachable,
  loadPlaywright,
} = require('./cdp_helper.cjs');

const DEFAULT_URL = 'https://antigravity.google.com/remote/sidecars';
const URL_MATCH = 'antigravity.google.com/remote/sidecars';
const DEFAULT_MANAGED_RE = /\btelegram\b/i;

const LOGIN_HOST_RE = /(?:^|\.)accounts\.google\.com$/i;
const LOGIN_PATH_RE = /\/(?:signin|ServiceLogin|v3\/signin|oauth2?\/authorize)/i;
const EMAIL_PAREN_RE = /\(([^()\s]+@[^()\s]+)\)/;
const EMAIL_ANY_RE = /([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})/;

function parseArgs(argv) {
  const out = {
    mode: 'inspect',
    url: DEFAULT_URL,
    port: DEFAULT_PORT,
    dryRun: true,
    specFile: '',
    expectedEmail: '',
    timeoutMs: 30000,
  };
  for (let i = 2; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--mode' && argv[i + 1]) {
      out.mode = String(argv[++i]).trim().toLowerCase();
    } else if (a === '--url' && argv[i + 1]) {
      out.url = String(argv[++i]).trim();
    } else if (a === '--port' && argv[i + 1]) {
      out.port = parseInt(argv[++i], 10) || DEFAULT_PORT;
    } else if (a === '--spec-file' && argv[i + 1]) {
      out.specFile = String(argv[++i]).trim();
    } else if (a === '--expected-email' && argv[i + 1]) {
      out.expectedEmail = String(argv[++i]).trim();
    } else if (a === '--timeout-ms' && argv[i + 1]) {
      out.timeoutMs = parseInt(argv[++i], 10) || 30000;
    } else if (a === '--apply') {
      out.dryRun = false;
    } else if (a === '--dry-run') {
      out.dryRun = true;
    }
  }
  return out;
}

function emit(payload) {
  process.stdout.write(JSON.stringify(payload, null, 2) + '\n');
}

function escapeRe(s) {
  return String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function isLoginUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || ''));
    if (LOGIN_HOST_RE.test(u.hostname || '')) return true;
    if (LOGIN_PATH_RE.test(u.pathname || '')) return true;
    return false;
  } catch (_) {
    return false;
  }
}

function extractEmail(ariaLabel) {
  const txt = String(ariaLabel || '');
  if (!txt) return null;
  const mParen = txt.match(EMAIL_PAREN_RE);
  if (mParen && mParen[1]) return mParen[1].trim();
  const mAny = txt.match(EMAIL_ANY_RE);
  if (mAny && mAny[1]) return mAny[1].trim();
  return null;
}

function formatHour12(hour24) {
  const h = ((parseInt(hour24, 10) % 24) + 24) % 24;
  const suffix = h < 12 ? 'AM' : 'PM';
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}:00 ${suffix}`;
}

function formatHour24(hour24) {
  const h = ((parseInt(hour24, 10) % 24) + 24) % 24;
  return `${String(h).padStart(2, '0')}:00`;
}

function parseScheduleHour24(text) {
  const s = String(text || '');
  const m12 = s.match(/\b(\d{1,2}):00\s*(AM|PM)\b/i);
  if (m12) {
    let h = parseInt(m12[1], 10);
    const ap = m12[2].toUpperCase();
    if (ap === 'AM') {
      if (h === 12) h = 0;
    } else if (h !== 12) {
      h += 12;
    }
    return h;
  }
  const m24 = s.match(/\b(\d{1,2}):00\b/);
  if (m24) {
    const h = parseInt(m24[1], 10);
    if (h >= 0 && h <= 23) return h;
  }
  return null;
}

async function hasExistingSidecarsTab(port) {
  const up = await isCdpReachable(port, 1500);
  if (!up) return false;
  let browser = null;
  try {
    const { chromium } = loadPlaywright();
    browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`, { timeout: 5000 });
    for (const ctx of browser.contexts()) {
      for (const p of ctx.pages()) {
        if ((p.url() || '').toLowerCase().includes(URL_MATCH)) return true;
      }
    }
  } catch (_) {
    return false;
  } finally {
    if (browser) await browser.close().catch(() => {});
  }
  return false;
}

async function closeModalIfOpen(page) {
  await page.keyboard.press('Escape').catch(() => {});
  await page.waitForTimeout(200);
  const cancelBtn = page.locator('button:has-text("Cancel"), button:has-text("Annulla")').first();
  if (await cancelBtn.isVisible().catch(() => false)) {
    await cancelBtn.click({ timeout: 3000 }).catch(() => {});
    await page.waitForTimeout(400);
  }
}

async function waitForEditorClose(page, maxWaitMs = 6000) {
  const deadline = Date.now() + maxWaitMs;
  while (Date.now() < deadline) {
    const stillInEditor = await page
      .locator('button:has-text("Cancel"), button:has-text("Annulla")')
      .first()
      .isVisible()
      .catch(() => false);
    const hasSwitches = await page.locator('button[role="switch"]').count().catch(() => 0);
    if (!stillInEditor && hasSwitches > 0) return true;
    await page.waitForTimeout(250);
  }
  return false;
}

async function waitForPageReady(page, maxWaitMs = 15000) {
  // Dismiss any stale inline editor or open dropdown before polling readiness.
  await closeModalIfOpen(page);

  const deadline = Date.now() + maxWaitMs;
  while (Date.now() < deadline) {
    const curUrl = page.url() || '';
    if (isLoginUrl(curUrl)) return { state: 'login_url', url: curUrl };
    const snap = await page
      .evaluate(() => {
        const hasPwd = Boolean(document.querySelector('input[type="password"]:not([disabled])'));
        const bodyText = (document.body && document.body.innerText) || '';
        const hasHeading = /\bautomations\b|\bautomazioni\b/i.test(bodyText);
        const hasAdd = Array.from(document.querySelectorAll('button')).some((b) =>
          /^\s*\+?\s*(New|Add automation|Aggiungi automazione)\s*$/i.test(
            (b.innerText || b.getAttribute('aria-label') || '').trim()
          )
        );
        const hasSwitches = document.querySelectorAll('button[role="switch"]').length > 0;
        return { hasPwd, hasHeading, hasAdd, hasSwitches };
      })
      .catch(() => null);
    if (snap) {
      if (snap.hasPwd) return { state: 'login_form', url: curUrl };
      if (snap.hasHeading && (snap.hasAdd || snap.hasSwitches)) return { state: 'ready', url: curUrl };
    }
    await page.waitForTimeout(400);
  }
  return { state: 'timeout', url: page.url() || '' };
}

async function inspectPage(page) {
  return page.evaluate(() => {
    const accountEls = Array.from(
      document.querySelectorAll(
        'a[aria-label*="Google Account" i], a[aria-label*="Account Google" i], button[aria-label*="Google Account" i], button[aria-label*="Account Google" i]'
      )
    );
    let accountAria = '';
    for (const el of accountEls) {
      const a = (el.getAttribute('aria-label') || '').trim();
      if (a) {
        accountAria = a;
        break;
      }
    }

    const switches = Array.from(document.querySelectorAll('button[role="switch"]'));
    const items = switches.map((sw, idx) => {
      const active = String(sw.getAttribute('aria-checked') || '').toLowerCase() === 'true';
      let rowEl = sw.closest('tr, li, [role="row"]');
      if (!rowEl) {
        let cur = sw.parentElement;
        for (let d = 0; d < 6 && cur; d += 1) {
          const txt = (cur.innerText || '').trim();
          if (txt.length > 0 && cur.querySelectorAll('button[role="switch"]').length === 1) {
            rowEl = cur;
            break;
          }
          cur = cur.parentElement;
        }
      }
      const rawText = ((rowEl && rowEl.innerText) || '').trim();
      const lines = rawText
        .split('\n')
        .map((l) => l.trim())
        .filter(Boolean);
      const name = lines[0] || (sw.getAttribute('aria-label') || '').trim() || `automation_${idx}`;
      const isRemote = /\bremote\b|\bremoto\b/i.test(rawText);
      return {
        index: idx,
        name,
        active,
        is_remote: isRemote,
        summary: lines.join(' | ').slice(0, 260),
      };
    });
    return { url: location.href, accountAria, items };
  });
}

async function selectDropdownOption(page, triggerLocator, optionTexts) {
  const candidates = Array.isArray(optionTexts) ? optionTexts : [optionTexts];
  await triggerLocator.click({ timeout: 5000 });
  await page.waitForTimeout(300);

  // Scoped strictly to portal/listbox/menu options so left-sidebar project buttons are never matched.
  const optScope = page.locator(
    '[data-base-ui-portal] [role="option"], [data-base-ui-portal] [role="menuitem"], [role="listbox"] [role="option"], [role="menu"] [role="menuitem"], [role="option"], [role="menuitem"]'
  );
  for (const text of candidates) {
    const exactOpt = optScope
      .filter({ hasText: new RegExp(`^\\s*${escapeRe(text)}\\s*$`, 'i') })
      .last();
    if (await exactOpt.isVisible().catch(() => false)) {
      await exactOpt.click({ timeout: 5000 });
      await page.waitForTimeout(250);
      return true;
    }
  }
  for (const text of candidates) {
    const subOpt = optScope
      .filter({ hasText: new RegExp(escapeRe(text), 'i') })
      .last();
    if (await subOpt.isVisible().catch(() => false)) {
      await subOpt.click({ timeout: 5000 });
      await page.waitForTimeout(250);
      return true;
    }
  }
  await page.keyboard.press('Escape').catch(() => {});
  return false;
}

async function createAutomation(page, item) {
  await closeModalIfOpen(page);

  // Exact match excludes sidebar `+ New Conversation`.
  const addBtn = page
    .locator('button')
    .filter({ hasText: /^\s*\+?\s*(New|Add automation|Aggiungi automazione)\s*$/i })
    .first();
  if (!(await addBtn.isVisible().catch(() => false))) {
    return { ok: false, action: 'create_failed', name: item.name, error: 'new_button_not_found' };
  }
  await addBtn.click({ timeout: 6000 });

  // Wait for inline create form inputs (ignore toast [role="dialog"]).
  const formReady = await page
    .locator('input[aria-label="Name"], input[placeholder="Untitled"], textarea[aria-label="Prompt"], textarea')
    .first()
    .waitFor({ state: 'visible', timeout: 6000 })
    .then(() => true)
    .catch(() => false);
  await page.waitForTimeout(350);
  if (!formReady) {
    return { ok: false, action: 'create_failed', name: item.name, error: 'inline_form_did_not_open' };
  }

  // Name
  const nameInput = page
    .locator('input[aria-label="Name"], input[aria-label="Nome"], input[placeholder="Untitled"], input[type="text"]')
    .first();
  if (!(await nameInput.isVisible().catch(() => false))) {
    await closeModalIfOpen(page);
    return { ok: false, action: 'create_failed', name: item.name, error: 'name_input_not_found' };
  }
  await nameInput.fill(item.name, { timeout: 5000 });

  // Model (default Gemini Flash)
  const desiredModel = String(item.model || 'Gemini Flash');
  const modelBtn = page.locator('[role="combobox"]').filter({ hasText: /Gemini/i }).first();
  if (await modelBtn.isVisible().catch(() => false)) {
    const curModelTxt = (await modelBtn.innerText().catch(() => '')) || '';
    if (!curModelTxt.toLowerCase().includes(desiredModel.toLowerCase())) {
      await selectDropdownOption(page, modelBtn, [desiredModel]);
    }
  }

  // Project (required for Back-Office Remoto; abort safely before deleting anything if missing)
  const desiredProject = String(item.project || '').trim();
  if (desiredProject) {
    const alreadyProj = page
      .locator('[role="combobox"]')
      .filter({ hasText: new RegExp(escapeRe(desiredProject), 'i') })
      .first();
    if (!(await alreadyProj.isVisible().catch(() => false))) {
      const combos = page.locator('[role="combobox"]');
      const count = await combos.count();
      let projBtn = null;
      for (let i = 0; i < count; i += 1) {
        const c = combos.nth(i);
        const txt = ((await c.innerText().catch(() => '')) || '').trim();
        const aria = ((await c.getAttribute('aria-label').catch(() => '')) || '').trim();
        if (/standalone/i.test(txt) || /project|progetto/i.test(aria)) {
          projBtn = c;
          break;
        }
      }
      if (!projBtn) {
        await closeModalIfOpen(page);
        return {
          ok: false,
          action: 'create_failed',
          name: item.name,
          error: `project_combobox_not_found:${desiredProject}`,
        };
      }
      const selected = await selectDropdownOption(page, projBtn, [desiredProject]);
      if (!selected) {
        await closeModalIfOpen(page);
        return {
          ok: false,
          action: 'create_failed',
          name: item.name,
          error: `project_select_failed:${desiredProject}`,
        };
      }
    }
  }

  // Schedule
  const addScheduleBtn = page
    .locator('button:has-text("Add schedule"), button:has-text("Aggiungi pianificazione")')
    .first();
  if (await addScheduleBtn.isVisible().catch(() => false)) {
    await addScheduleBtn.click({ timeout: 5000 });
    await page.waitForTimeout(300);
  }

  // Frequency -> Every day / Ogni giorno
  const freqSelect = page.locator('select').first();
  if (await freqSelect.isVisible().catch(() => false)) {
    const okDaily = await freqSelect.selectOption('daily').then(() => true).catch(() => false);
    if (!okDaily) {
      await freqSelect.selectOption({ label: 'Every day' }).catch(() => {});
    }
  } else {
    const freqBtn = page
      .locator(
        'button:has-text("Every"), [role="combobox"]:has-text("Every"), button:has-text("Ogni"), [role="combobox"]:has-text("Ogni")'
      )
      .first();
    if (await freqBtn.isVisible().catch(() => false)) {
      await selectDropdownOption(page, freqBtn, ['Every day', 'Ogni giorno']);
    }
  }
  await page.waitForTimeout(250);

  // Hour slot (12h primary, 24h fallback)
  const h12 = formatHour12(item.hour_24);
  const h24 = formatHour24(item.hour_24);
  const hourSelect = page.locator('select').nth(1);
  if (await hourSelect.isVisible().catch(() => false)) {
    const ok12 = await hourSelect.selectOption({ label: h12 }).then(() => true).catch(() => false);
    if (!ok12) {
      const ok24 = await hourSelect.selectOption({ label: h24 }).then(() => true).catch(() => false);
      if (!ok24) {
        await closeModalIfOpen(page);
        return {
          ok: false,
          action: 'create_failed',
          name: item.name,
          error: `hour_select_failed:${h12}/${h24}`,
        };
      }
    }
  } else {
    const hourBtn = page
      .locator(
        'button:has-text("AM"), button:has-text("PM"), [role="combobox"]:has-text("AM"), [role="combobox"]:has-text("PM"), [role="combobox"]:has-text(":00")'
      )
      .first();
    if (await hourBtn.isVisible().catch(() => false)) {
      const selected = await selectDropdownOption(page, hourBtn, [h12, h24]);
      if (!selected) {
        await closeModalIfOpen(page);
        return {
          ok: false,
          action: 'create_failed',
          name: item.name,
          error: `hour_dropdown_failed:${h12}/${h24}`,
        };
      }
    } else {
      await closeModalIfOpen(page);
      return {
        ok: false,
        action: 'create_failed',
        name: item.name,
        error: `hour_control_not_found:${h12}`,
      };
    }
  }

  // Prompt
  const promptBox = page.locator('textarea[aria-label="Prompt"], textarea').first();
  if (!(await promptBox.isVisible().catch(() => false))) {
    await closeModalIfOpen(page);
    return { ok: false, action: 'create_failed', name: item.name, error: 'prompt_textarea_not_found' };
  }
  await promptBox.fill(item.prompt, { timeout: 5000 });

  // Submit Create
  const createBtn = page
    .locator('button')
    .filter({ hasText: /^\s*(Create|Crea|Save|Salva)\s*$/i })
    .last();
  if (!(await createBtn.isVisible().catch(() => false))) {
    await closeModalIfOpen(page);
    return { ok: false, action: 'create_failed', name: item.name, error: 'create_button_not_found' };
  }
  await createBtn.click({ timeout: 6000 });
  const closed = await waitForEditorClose(page, 6000);
  await page.waitForTimeout(900);
  if (!closed) {
    return {
      ok: false,
      action: 'create_failed',
      name: item.name,
      error: 'editor_did_not_close_after_create',
    };
  }
  return { ok: true, action: 'created', name: item.name, hour_24: item.hour_24, project: desiredProject || null };
}

async function clickActionsOnRow(page, index) {
  const switchLoc = page.locator('button[role="switch"]').nth(index);
  await switchLoc.scrollIntoViewIfNeeded().catch(() => {});
  await switchLoc.hover({ timeout: 4000 }).catch(() => {});
  await page.waitForTimeout(200);

  const actionBtn = await page.evaluateHandle((idx) => {
    const sw = document.querySelectorAll('button[role="switch"]')[idx];
    if (!sw) return null;
    let rowEl = sw.closest('tr, li, [role="row"]');
    if (!rowEl) {
      let cur = sw.parentElement;
      for (let d = 0; d < 6 && cur; d += 1) {
        const txt = (cur.innerText || '').trim();
        if (txt.length > 0 && cur.querySelectorAll('button[role="switch"]').length === 1) {
          rowEl = cur;
          break;
        }
        cur = cur.parentElement;
      }
    }
    if (!rowEl) return null;
    const btns = Array.from(rowEl.querySelectorAll('button'));
    const byLabel = btns.find((b) => {
      const label = (b.getAttribute('aria-label') || b.getAttribute('title') || b.innerText || '').trim();
      return /actions|more|azioni|altro|opzioni|⋮/i.test(label);
    });
    if (byLabel) return byLabel;
    return (
      btns.find(
        (b) =>
          b.getAttribute('role') !== 'switch' &&
          (b.getAttribute('aria-haspopup') === 'menu' || b.getAttribute('aria-expanded') !== null)
      ) || null
    );
  }, index);

  const el = actionBtn.asElement();
  if (!el) return false;
  await el.click({ timeout: 5000 });
  await page.waitForTimeout(450);
  return true;
}

async function ensureSwitchActive(page, rowIndex) {
  const switchLoc = page.locator('button[role="switch"]').nth(rowIndex);
  const checked = (await switchLoc.getAttribute('aria-checked').catch(() => '')) === 'true';
  if (!checked) {
    await switchLoc.click({ timeout: 4000 });
    await page.waitForTimeout(600);
    return true;
  }
  return false;
}

async function deleteAutomationByName(page, name) {
  const info = await inspectPage(page);
  const target = info.items.find((it) => it.name === name);
  if (!target) {
    return { ok: false, action: 'delete_failed', name, error: 'row_not_found' };
  }
  return deleteRowByIndex(page, target.index, target.name);
}

async function deleteRowByIndex(page, rowIndex, name) {
  const opened = await clickActionsOnRow(page, rowIndex);
  if (!opened) {
    return { ok: false, action: 'delete_failed', name, error: `actions_button_not_found_row_${rowIndex}` };
  }
  const delItem = page
    .locator('[role="menuitem"], [role="option"], [role="menu"] button, button')
    .filter({ hasText: /^\s*(Delete|Elimina)\s*$/i })
    .last();
  if (!(await delItem.isVisible().catch(() => false))) {
    await page.keyboard.press('Escape').catch(() => {});
    return { ok: false, action: 'delete_failed', name, error: 'delete_menuitem_not_found' };
  }
  await delItem.click({ timeout: 5000 });
  await page.waitForTimeout(450);
  const confirmBtn = page
    .locator('button')
    .filter({ hasText: /^\s*(Delete|Confirm|Elimina|Conferma)\s*$/i })
    .last();
  if (await confirmBtn.isVisible().catch(() => false)) {
    await confirmBtn.click({ timeout: 4000 }).catch(() => {});
  }
  await page.waitForTimeout(900);
  return { ok: true, action: 'deleted', name };
}

async function clickRefreshAllCredentials(page) {
  const btn = page
    .locator('button[aria-label*="Refresh all credentials" i], button:has-text("Refresh all credentials")')
    .first();
  if (!(await btn.isVisible().catch(() => false))) {
    return { ok: false, skipped: true, reason: 'button_not_found' };
  }
  await btn.click({ timeout: 5000 });
  await page.waitForTimeout(1500);
  return { ok: true, clicked: true };
}

async function main() {
  const args = parseArgs(process.argv);
  let spec = { desired: [], managed_name_regex: DEFAULT_MANAGED_RE.source, refresh_credentials: true };
  if (args.specFile) {
    spec = JSON.parse(fs.readFileSync(args.specFile, 'utf-8'));
  }
  const managedRe = new RegExp(spec.managed_name_regex || DEFAULT_MANAGED_RE.source, 'i');
  const hadTabBefore = await hasExistingSidecarsTab(args.port);

  let session = null;
  try {
    session = await connectHiddenPage(args.url, {
      port: args.port,
      urlMatch: URL_MATCH,
      navigateIfDifferent: true,
      navTimeout: args.timeoutMs,
      autoStart: true,
    });
  } catch (err) {
    emit({
      ok: false,
      status: 'browser_connect_error',
      error: err && err.message ? err.message : String(err),
    });
    process.exit(0);
  }

  const { page, release } = session;
  const createdTabByUs = !hadTabBefore;

  try {
    const readiness = await waitForPageReady(page, 15000);
    if (readiness.state === 'login_url' || readiness.state === 'login_form') {
      emit({ ok: false, status: 'login_required', url: readiness.url });
      return;
    }

    await page.waitForTimeout(800);
    const info = await inspectPage(page);
    const accountEmail = extractEmail(info.accountAria);

    if (args.expectedEmail) {
      const expLow = args.expectedEmail.toLowerCase();
      const gotLow = String(accountEmail || '').toLowerCase();
      if (!gotLow || gotLow !== expLow) {
        emit({
          ok: false,
          status: 'wrong_account',
          account_email: accountEmail,
          expected_email: args.expectedEmail,
        });
        return;
      }
    }

    if (args.mode === 'inspect') {
      emit({
        ok: true,
        status: 'inspected',
        account_email: accountEmail,
        url: info.url,
        automations: info.items,
      });
      return;
    }

    const existingManaged = info.items.filter((it) => managedRe.test(it.name));
    const desiredList = Array.isArray(spec.desired) ? spec.desired : [];
    const desiredByName = new Map(desiredList.map((d) => [d.name, d]));
    const existingByName = new Map(existingManaged.map((e) => [e.name, e]));
    const forceRefreshSameName =
      Boolean(spec.force_recreate) || existingManaged.length !== desiredList.length;

    const toCreateNew = [];
    const toRefreshSameName = [];
    const toKeep = [];
    const obsoleteDeletes = [];

    for (const d of desiredList) {
      const cur = existingByName.get(d.name);
      if (!cur) {
        toCreateNew.push(d);
      } else {
        const curHour = parseScheduleHour24(cur.summary);
        if (curHour === d.hour_24 && cur.active && !forceRefreshSameName) {
          toKeep.push({ name: d.name, hour_24: d.hour_24 });
        } else {
          toRefreshSameName.push(d);
        }
      }
    }
    for (const e of existingManaged) {
      if (!desiredByName.has(e.name)) {
        obsoleteDeletes.push(e);
      }
    }

    const toCreateAll = [...toCreateNew, ...toRefreshSameName];
    const toDeleteAll = [
      ...toRefreshSameName.map((d) => existingByName.get(d.name)).filter(Boolean),
      ...obsoleteDeletes,
    ];

    const diff = {
      keep: toKeep,
      create: toCreateAll.map((d) => ({ name: d.name, hour_24: d.hour_24 })),
      delete: toDeleteAll.map((e) => ({ name: e.name, summary: e.summary })),
    };

    if (args.dryRun) {
      emit({
        ok: true,
        status: 'dry_run',
        account_email: accountEmail,
        diff,
        existing_managed_count: existingManaged.length,
        desired_count: desiredList.length,
      });
      return;
    }

    const results = [];
    let allCreatedOk = true;

    // 1. Create all brand-new slots first (strictly create-before-delete).
    for (const crItem of toCreateNew) {
      const crRes = await createAutomation(page, crItem);
      results.push(crRes);
      if (!crRes.ok) {
        allCreatedOk = false;
        break;
      }
    }

    // 2. Only if all brand-new creations succeeded, replace same-name slots one-by-one so prompts update to 2h.
    if (allCreatedOk) {
      for (const rfItem of toRefreshSameName) {
        const delRes = await deleteAutomationByName(page, rfItem.name);
        results.push(delRes);
        if (!delRes.ok) {
          allCreatedOk = false;
          break;
        }
        const crRes = await createAutomation(page, rfItem);
        results.push(crRes);
        if (!crRes.ok) {
          allCreatedOk = false;
          break;
        }
      }
    }

    // 3. Verify all desired target automations exist & are active BEFORE deleting obsolete rows.
    if (allCreatedOk && desiredList.length > 0) {
      let verifyInfo = await inspectPage(page);
      for (const d of desiredList) {
        const row = verifyInfo.items.find((it) => it.name === d.name);
        if (row && !row.active) {
          await ensureSwitchActive(page, row.index);
        }
      }
      verifyInfo = await inspectPage(page);
      const missingOrInactive = desiredList
        .map((d) => d.name)
        .filter((name) => !verifyInfo.items.some((it) => it.name === name && it.active));
      if (missingOrInactive.length > 0) {
        allCreatedOk = false;
        results.push({ ok: false, action: 'verify_failed', missing_or_inactive: missingOrInactive });
      }
    }

    // 4. Delete obsolete managed automations (and any duplicate target rows).
    if (allCreatedOk) {
      const targetNameSet = new Set(desiredList.map((d) => d.name));
      while (true) {
        const curInfo = await inspectPage(page);
        const seenTargets = new Set();
        let candidate = null;
        for (const it of curInfo.items) {
          if (!managedRe.test(it.name)) continue;
          if (!targetNameSet.has(it.name)) {
            candidate = it;
            break;
          }
          if (seenTargets.has(it.name)) {
            candidate = it;
            break;
          }
          seenTargets.add(it.name);
        }
        if (!candidate) break;
        const delRes = await deleteRowByIndex(page, candidate.index, candidate.name);
        results.push(delRes);
        if (!delRes.ok) break;
      }
    }

    let refreshRes = null;
    if (allCreatedOk && spec.refresh_credentials !== false && desiredList.length > 0) {
      refreshRes = await clickRefreshAllCredentials(page);
    }

    emit({
      ok: allCreatedOk,
      status: allCreatedOk ? 'synced' : 'create_failed',
      account_email: accountEmail,
      existing_managed_count: existingManaged.length,
      all_created_ok: allCreatedOk,
      diff,
      results,
      refresh_credentials: refreshRes,
    });
  } catch (err) {
    emit({
      ok: false,
      status: 'runtime_error',
      error: err && err.message ? err.message : String(err),
    });
  } finally {
    if (createdTabByUs && page) {
      await page.close().catch(() => {});
    }
    await release({ idleStopMinutes: 10, armedBy: 'cloud_automations_sync' });
    process.exit(0);
  }
}

main();
