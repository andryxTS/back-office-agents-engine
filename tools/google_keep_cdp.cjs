#!/usr/bin/env node
/**
 * google_keep_cdp.cjs — Connettore CDP in background invisibile per Google Keep su ChromeBackOffice (:9223).
 * Non chiama mai bringToFront(): opera silenziosamente via connectOverCDP.
 */

const fs = require("fs");
const os = require("os");
const path = require("path");

function loadPlaywright() {
  const candidates = [];
  if (process.env.BACKOFFICE_PLAYWRIGHT_PATH) {
    candidates.push(process.env.BACKOFFICE_PLAYWRIGHT_PATH);
  }
  candidates.push(path.join(os.homedir(), ".antigravity-tools", "node_modules", "playwright"));
  candidates.push("playwright");

  for (const candidate of candidates) {
    try {
      return require(candidate);
    } catch (_) {}
  }
  throw new Error(
    "Modulo playwright non trovato. Imposta BACKOFFICE_PLAYWRIGHT_PATH o installa in ~/.antigravity-tools/node_modules/playwright."
  );
}

function readConfigFromArgs() {
  const args = process.argv.slice(2);
  const idx = args.indexOf("--config-json");
  if (idx !== -1 && args[idx + 1]) {
    return JSON.parse(args[idx + 1]);
  }
  const stdinBuf = fs.readFileSync(0, "utf8").trim();
  if (stdinBuf) {
    return JSON.parse(stdinBuf);
  }
  return {};
}

async function waitForKeepOrLogin(page, waitMs) {
  const deadline = Date.now() + Math.max(8000, waitMs);
  while (Date.now() < deadline) {
    const url = page.url();
    if (url.includes("accounts.google.com")) {
      return { status: "login_required", url };
    }
    const state = await page.evaluate(() => {
      const txt = (document.body && document.body.innerText) || "";
      const hasLoginForm = Boolean(document.querySelector('input[type="email"], input[type="password"]'));
      if (hasLoginForm) return { status: "login_required" };
      const takeNote = document.querySelector(
        '[aria-label*="Prendi una nota"], [aria-label*="Take a note"], [aria-label*="Crea una nota"], div[role="textbox"][aria-multiline="true"]'
      );
      if (takeNote || txt.includes("Keep") || document.querySelector('[role="main"]')) {
        return { status: "logged_in" };
      }
      return null;
    });
    if (state) {
      return { ...state, url };
    }
    await page.waitForTimeout(450);
  }
  return { status: page.url().includes("accounts.google.com") ? "login_required" : "timeout", url: page.url() };
}

async function dismissKeepOverlays(page) {
  for (let attempt = 0; attempt < 2; attempt++) {
    const hasOverlay = await page
      .locator('div.VIpgJd-TUo6Hb-xJ5Hnf:visible, div[role="dialog"]:visible')
      .count()
      .catch(() => 0);
    if (!hasOverlay) break;

    const closeBtn = page
      .locator(
        'button:has-text("Chiudi"):visible, button:has-text("Close"):visible, button:has-text("Ho capito"):visible, button:has-text("Got it"):visible, [aria-label="Chiudi"]:visible, [aria-label="Close"]:visible'
      )
      .first();
    if (await closeBtn.count().catch(() => 0)) {
      await closeBtn.click({ timeout: 2000 }).catch(() => {});
    } else {
      await page.keyboard.press("Escape").catch(() => {});
    }
    await page.waitForTimeout(250);
  }
}

async function findNoteCard(page, noteTitle) {
  const idx = await page.evaluate((targetTitle) => {
    const clean = (s) => String(s || "").trim().toLowerCase();
    const targetLow = clean(targetTitle);
    const cards = Array.from(document.querySelectorAll("div.IZ65Hb-WsjYwc-nUpftc, div.IZ65Hb-n0tgWb"));
    for (let i = 0; i < cards.length; i++) {
      const card = cards[i];
      if (card.classList.contains("di8rgd-r4nke")) continue;
      const lines = (card.innerText || "").split(/\r?\n/).map(clean).filter(Boolean);
      if (lines[0] && lines[0] === targetLow) {
        card.setAttribute("data-bo-keep-match", "1");
        return i;
      }
    }
    return -1;
  }, noteTitle);
  if (idx < 0) return null;
  return page.locator('[data-bo-keep-match="1"]').first();
}

async function syncSingleItem(page, noteTitle, item) {
  const itemText = String(item.itemText || "").trim();
  const ref = String(item.ref || "").trim();
  const done = Boolean(item.done);
  if (!itemText && !ref) return { ok: true, skipped: true };

  await dismissKeepOverlays(page);

  // Ripulisci marker precedenti
  await page.evaluate(() => {
    document.querySelectorAll('[data-bo-keep-match]').forEach((el) => el.removeAttribute('data-bo-keep-match'));
  });

  let card = await findNoteCard(page, noteTitle);
  if (!card && done) {
    return { ok: true, status: "note_not_found_for_done" };
  }

  if (!card) {
    const newListBtn = page.locator('[aria-label="Nuovo elenco"], [aria-label="New list"]').first();
    if (await newListBtn.count()) {
      await newListBtn.click({ timeout: 6000 });
    } else {
      await page.locator('div.IZ65Hb-n0tgWb.di8rgd-r4nke').first().click({ timeout: 6000 });
    }
    await page.waitForTimeout(350);

    const titleBox = page.locator(
      'div[role="textbox"][aria-label="Titolo"]:visible, div[role="textbox"][aria-label="Title"]:visible, div.vIzZGf-r4nke-YPqjbf:visible'
    ).first();
    if (await titleBox.count()) {
      await titleBox.click();
      await page.keyboard.type(noteTitle, { delay: 6 });
    }

    const listCombo = page.locator('[aria-label="voce di elenco"]:visible, [aria-label="list item"]:visible').first();
    const addRowBtn = page.locator('[aria-label="Aggiungi voce elenco"]:visible, [aria-label="List item"]:visible').first();
    if (await listCombo.count()) {
      await listCombo.click();
    } else if (await addRowBtn.count()) {
      await addRowBtn.click();
    } else {
      await page.locator('div[contenteditable="true"]:visible').last().click();
    }
    await page.keyboard.type(itemText, { delay: 4 });
    await page.waitForTimeout(250);

    const closeBtn = page.locator('button:has-text("Chiudi"), button:has-text("Close"), [aria-label="Chiudi"], [aria-label="Close"]').locator(':visible').first();
    if (await closeBtn.count()) {
      await closeBtn.click();
    } else {
      await page.keyboard.press("Escape");
    }
    await page.waitForTimeout(1000);
    return { ok: true, status: "created_note", noteTitle };
  }

  try {
    await card.click({ timeout: 6000 });
  } catch (_) {
    await dismissKeepOverlays(page);
    await card.click({ force: true, timeout: 4000 });
  }
  await page.waitForTimeout(450);

  const modal = page.locator('div.VIpgJd-TUo6Hb:visible, div[role="dialog"]:visible').last();
  const alreadyPresent = await page.evaluate(
    ({ txt, rf }) => {
      const norm = (s) =>
        String(s || "")
          .toLowerCase()
          .replace(/[\u2013\u2014]/g, "-")
          .replace(/\s+/g, " ")
          .trim();
      const coreTxt = norm(String(txt || "").replace(/\s*\(entro\s+[^)]+\)\s*$/i, ""));
      const dlg =
        Array.from(document.querySelectorAll('div.VIpgJd-TUo6Hb, div[role="dialog"]')).find(
          (el) => el.offsetParent !== null
        ) || document.body;
      const full = norm(dlg.innerText || "");
      if (coreTxt) return full.includes(coreTxt);
      return Boolean(rf && full.includes(norm(rf)));
    },
    { txt: itemText, rf: ref }
  );

  if (!done && !alreadyPresent) {
    const emptyCombo = modal.locator('[aria-label="voce di elenco"]:visible, [aria-label="list item"]:visible').filter({ hasText: /^$/ }).first();
    const addBtn = modal.locator('[aria-label="Aggiungi voce elenco"]:visible, [aria-label="List item"]:visible').first();
    if (await emptyCombo.count()) {
      await emptyCombo.click();
    } else if (await addBtn.count()) {
      await addBtn.click();
      await page.waitForTimeout(200);
    } else {
      await modal.locator('div[contenteditable="true"]:visible').last().click();
    }
    await page.keyboard.type(itemText, { delay: 4 });
    await page.waitForTimeout(200);
  } else if (done && alreadyPresent) {
    await page.evaluate(
      ({ txt, rf }) => {
        const norm = (s) =>
          String(s || "")
            .toLowerCase()
            .replace(/[\u2013\u2014]/g, "-")
            .replace(/\s+/g, " ")
            .trim();
        const coreTxt = norm(String(txt || "").replace(/\s*\(entro\s+[^)]+\)\s*$/i, ""));
        const rfNorm = norm(rf);
        const dlg =
          Array.from(document.querySelectorAll('div.VIpgJd-TUo6Hb, div[role="dialog"]')).find(
            (el) => el.offsetParent !== null
          ) || document.body;
        const rows = Array.from(dlg.querySelectorAll('div.CmABtb, [role="listitem"]'));
        const targetRow =
          (coreTxt && rows.find((r) => norm(r.innerText).includes(coreTxt))) ||
          (rfNorm && rows.find((r) => norm(r.innerText).includes(rfNorm))) ||
          null;
        if (targetRow) {
          const cb = targetRow.querySelector('[role="checkbox"]');
          if (cb && cb.getAttribute("aria-checked") !== "true") {
            cb.click();
          }
        }
      },
      { txt: itemText, rf: ref }
    );
  }

  const closeModal = modal.locator('button:has-text("Chiudi"), button:has-text("Close"), [aria-label="Chiudi"], [aria-label="Close"]').locator(':visible').first();
  if (await closeModal.count()) {
    await closeModal.click();
  } else {
    await page.keyboard.press("Escape");
  }
  await page.waitForTimeout(1000);
  return { ok: true, status: done ? "checked_item" : (alreadyPresent ? "already_synced" : "appended_item"), noteTitle };
}

async function syncBatchItems(page, noteTitle, items) {
  const list = Array.isArray(items) ? items : [];
  if (!list.length) {
    return { ok: true, status: "synced_keep_cdp", count: 0, results: [], noteTitle };
  }

  await dismissKeepOverlays(page);
  await page.evaluate(() => {
    document.querySelectorAll('[data-bo-keep-match]').forEach((el) => el.removeAttribute('data-bo-keep-match'));
  });

  const results = [];
  let remaining = list;
  let card = await findNoteCard(page, noteTitle);

  if (!card) {
    const firstOpenIdx = list.findIndex((it) => !Boolean(it && it.done) && (String((it && it.itemText) || "").trim() || String((it && it.ref) || "").trim()));
    if (firstOpenIdx < 0) {
      return {
        ok: true,
        status: "synced_keep_cdp",
        count: list.length,
        results: list.map(() => ({ ok: true, status: "note_not_found_for_done" })),
        noteTitle,
      };
    }
    const createdRes = await syncSingleItem(page, noteTitle, list[firstOpenIdx]);
    results.push(createdRes);
    remaining = list.filter((_, idx) => idx !== firstOpenIdx);
    if (!remaining.length) {
      return { ok: true, status: "synced_keep_cdp", count: results.length, results, noteTitle };
    }
    await page.evaluate(() => {
      document.querySelectorAll('[data-bo-keep-match]').forEach((el) => el.removeAttribute('data-bo-keep-match'));
    });
    card = await findNoteCard(page, noteTitle);
    if (!card) {
      return { ok: false, status: "note_not_found_after_create", noteTitle, results };
    }
  }

  try {
    await card.click({ timeout: 6000 });
  } catch (_) {
    await dismissKeepOverlays(page);
    await card.click({ force: true, timeout: 4000 });
  }
  await page.waitForTimeout(450);

  const modal = page.locator('div.VIpgJd-TUo6Hb:visible, div[role="dialog"]:visible').last();

  for (const item of remaining) {
    const itemText = String((item && item.itemText) || "").trim();
    const ref = String((item && item.ref) || "").trim();
    const done = Boolean(item && item.done);
    if (!itemText && !ref) {
      results.push({ ok: true, skipped: true });
      continue;
    }

    const alreadyPresent = await page.evaluate(
      ({ txt, rf }) => {
        const norm = (s) =>
          String(s || "")
            .toLowerCase()
            .replace(/[\u2013\u2014]/g, "-")
            .replace(/\s+/g, " ")
            .trim();
        const coreTxt = norm(String(txt || "").replace(/\s*\(entro\s+[^)]+\)\s*$/i, ""));
        const dlg =
          Array.from(document.querySelectorAll('div.VIpgJd-TUo6Hb, div[role="dialog"]')).find(
            (el) => el.offsetParent !== null
          ) || document.body;
        const full = norm(dlg.innerText || "");
        if (coreTxt) return full.includes(coreTxt);
        return Boolean(rf && full.includes(norm(rf)));
      },
      { txt: itemText, rf: ref }
    );

    if (!done && !alreadyPresent) {
      const emptyCombo = modal.locator('[aria-label="voce di elenco"]:visible, [aria-label="list item"]:visible').filter({ hasText: /^$/ }).first();
      const addBtn = modal.locator('[aria-label="Aggiungi voce elenco"]:visible, [aria-label="List item"]:visible').first();
      if (await emptyCombo.count()) {
        await emptyCombo.click();
      } else if (await addBtn.count()) {
        await addBtn.click();
        await page.waitForTimeout(150);
      } else {
        await modal.locator('div[contenteditable="true"]:visible').last().click();
      }
      await page.keyboard.type(itemText, { delay: 3 });
      await page.waitForTimeout(150);
      results.push({ ok: true, status: "appended_item", noteTitle });
    } else if (done && alreadyPresent) {
      await page.evaluate(
        ({ txt, rf }) => {
          const norm = (s) =>
            String(s || "")
              .toLowerCase()
              .replace(/[\u2013\u2014]/g, "-")
              .replace(/\s+/g, " ")
              .trim();
          const coreTxt = norm(String(txt || "").replace(/\s*\(entro\s+[^)]+\)\s*$/i, ""));
          const rfNorm = norm(rf);
          const dlg =
            Array.from(document.querySelectorAll('div.VIpgJd-TUo6Hb, div[role="dialog"]')).find(
              (el) => el.offsetParent !== null
            ) || document.body;
          const rows = Array.from(dlg.querySelectorAll('div.CmABtb, [role="listitem"]'));
          const targetRow =
            (coreTxt && rows.find((r) => norm(r.innerText).includes(coreTxt))) ||
            (rfNorm && rows.find((r) => norm(r.innerText).includes(rfNorm))) ||
            null;
          if (targetRow) {
            const cb = targetRow.querySelector('[role="checkbox"]');
            if (cb && cb.getAttribute("aria-checked") !== "true") {
              cb.click();
            }
          }
        },
        { txt: itemText, rf: ref }
      );
      await page.waitForTimeout(120);
      results.push({ ok: true, status: "checked_item", noteTitle });
    } else {
      results.push({ ok: true, status: done ? "checked_item" : "already_synced", noteTitle });
    }
  }

  const closeModal = modal.locator('button:has-text("Chiudi"), button:has-text("Close"), [aria-label="Chiudi"], [aria-label="Close"]').locator(':visible').first();
  if (await closeModal.count()) {
    await closeModal.click();
  } else {
    await page.keyboard.press("Escape");
  }
  await page.waitForTimeout(1000);
  return { ok: true, status: "synced_keep_cdp", count: results.length, results, noteTitle };
}

async function readNoteItems(page, noteTitle) {
  await dismissKeepOverlays(page);
  await page.evaluate(() => {
    document.querySelectorAll('[data-bo-keep-match]').forEach((el) => el.removeAttribute('data-bo-keep-match'));
  });

  const card = await findNoteCard(page, noteTitle);
  if (!card) {
    return { ok: true, status: "note_not_found", noteTitle, items: [] };
  }

  try {
    await card.click({ timeout: 6000 });
  } catch (_) {
    await dismissKeepOverlays(page);
    await card.click({ force: true, timeout: 4000 });
  }
  await page.waitForTimeout(450);

  const modal = page.locator('div.VIpgJd-TUo6Hb:visible, div[role="dialog"]:visible').last();
  const items = await page.evaluate(() => {
    const dlg =
      Array.from(document.querySelectorAll('div.VIpgJd-TUo6Hb, div[role="dialog"]')).find(
        (el) => el.offsetParent !== null
      ) || document.body;
    const rows = Array.from(dlg.querySelectorAll('div.CmABtb, [role="listitem"]'));
    const out = [];
    const seen = new Set();
    for (const row of rows) {
      const cb = row.querySelector('[role="checkbox"]');
      if (!cb) continue;
      const checked = cb.getAttribute("aria-checked") === "true";
      const txtEl = row.querySelector('[role="textbox"], div[contenteditable="true"], .notranslate');
      const raw = (txtEl ? txtEl.innerText : row.innerText) || "";
      const text = raw.replace(/\s+/g, " ").trim();
      if (!text) continue;
      const key = `${checked ? "1" : "0"}::${text}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({ text, checked });
    }
    return out;
  });

  const closeModal = modal
    .locator('button:has-text("Chiudi"), button:has-text("Close"), [aria-label="Chiudi"], [aria-label="Close"]')
    .locator(":visible")
    .first();
  if (await closeModal.count()) {
    await closeModal.click().catch(() => {});
  } else {
    await page.keyboard.press("Escape").catch(() => {});
  }
  await page.waitForTimeout(400);

  return { ok: true, status: "read_keep_cdp", noteTitle, items };
}

async function acquireKeepPage(browser, context, waitMs) {
  const navTimeout = Math.max(20000, waitMs);
  const existingKeep = context.pages().find((p) => p.url().includes("keep.google.com"));
  if (existingKeep) {
    const curUrl = existingKeep.url();
    const hasSubHash = curUrl.includes("#") && !curUrl.endsWith("#") && !curUrl.endsWith("#home");
    if (hasSubHash) {
      await existingKeep.goto("https://keep.google.com/#home", { waitUntil: "domcontentloaded", timeout: navTimeout }).catch(() => {});
    } else {
      await existingKeep.reload({ waitUntil: "domcontentloaded", timeout: navTimeout }).catch(() => {});
    }
    return existingKeep;
  }

  const isBlankOrNewTab = (u) => {
    const low = String(u || "").trim().toLowerCase();
    return (
      !low ||
      low === "about:blank" ||
      low.startsWith("chrome://newtab") ||
      low.startsWith("chrome://new-tab-page")
    );
  };

  const blankPage = context.pages().find((p) => isBlankOrNewTab(p.url()));
  if (blankPage) {
    await blankPage.goto("https://keep.google.com/", {
      waitUntil: "domcontentloaded",
      timeout: navTimeout,
    });
    return blankPage;
  }

  let page = null;
  try {
    const cdp = await browser.newBrowserCDPSession();
    await cdp.send("Target.createTarget", {
      url: "https://keep.google.com/",
      background: true,
    });
    await cdp.detach().catch(() => {});

    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
      page = context.pages().find((p) => p.url().includes("keep.google.com"));
      if (page) break;
      await new Promise((r) => setTimeout(r, 150));
    }
    if (page) {
      await page.waitForLoadState("domcontentloaded", { timeout: navTimeout }).catch(() => {});
      return page;
    }
  } catch (_) {}

  page = await context.newPage();
  await page.goto("https://keep.google.com/", {
    waitUntil: "domcontentloaded",
    timeout: navTimeout,
  });
  return page;
}

async function main() {
  const cfg = readConfigFromArgs();
  const action = cfg.action || "status";
  const port = Number(cfg.port || 9223);
  const waitMs = Number(cfg.waitMs || 15000);
  const noteTitle = String(cfg.noteTitle || "ToDo Back-Office");

  const { chromium } = loadPlaywright();
  const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`);
  try {
    const contexts = browser.contexts();
    const context = contexts[0] || (await browser.newContext());
    const page = await acquireKeepPage(browser, context, waitMs);

    const ready = await waitForKeepOrLogin(page, waitMs);
    if (ready.status !== "logged_in") {
      console.log(JSON.stringify({ ok: false, status: ready.status, url: ready.url, noteTitle }));
      return;
    }

    if (action === "status") {
      const card = await findNoteCard(page, noteTitle);
      console.log(JSON.stringify({ ok: true, status: "logged_in", noteFound: Boolean(card), noteTitle, url: page.url() }));
      return;
    }

    if (action === "sync_item") {
      const res = await syncSingleItem(page, noteTitle, cfg);
      console.log(JSON.stringify({ ok: true, status: "synced_keep_cdp", detail: res, noteTitle }));
      return;
    }

    if (action === "sync_batch") {
      const items = Array.isArray(cfg.items) ? cfg.items : [];
      const res = await syncBatchItems(page, noteTitle, items);
      console.log(JSON.stringify(res));
      return;
    }

    if (action === "read_note") {
      const res = await readNoteItems(page, noteTitle);
      console.log(JSON.stringify(res));
      return;
    }

    console.log(JSON.stringify({ ok: false, error: `Azione sconosciuta: ${action}` }));
  } finally {
    try {
      await browser.close();
    } catch (_) {}
  }
  process.exit(0);
}

main().catch((err) => {
  console.log(JSON.stringify({ ok: false, status: "error", error: String(err && err.message ? err.message : err) }));
  process.exit(1);
});
