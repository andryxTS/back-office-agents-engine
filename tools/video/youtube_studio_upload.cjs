"use strict";

/**
 * youtube_studio_upload.cjs — Tool CLI deterministico per YouTube Studio su ChromeBackOffice (:9223).
 *
 * Sottocomandi:
 *   upload          Carica o riprende una bozza, compila metadati, programma data/ora e gestisce sottotitoli.
 *   list-recent     Legge gli ultimi video caricati/programmati per replicare stile titolo/orario.
 *   clean-captions  Rimuove eventuali tracce di sottotitoli automatici da /video/<ID>/translations.
 *
 * Zero screenshot di default (usa --debug-screenshots <dir> solo per diagnostica esplicita).
 * In caso di errore imprevisto salva uno screenshot diagnostico solo in %TEMP%.
 */

const fs = require("fs");
const os = require("os");
const path = require("path");
const { connectHiddenPage, setFileInputFilesLarge, safeGoto } = require(
  path.join(__dirname, "..", "cdp_helper.cjs")
);

const DEFAULT_CHANNEL_URL = "https://studio.youtube.com/";

const MONTHS_MAP = {
  1: ["gennaio", "gen", "january", "jan"],
  2: ["febbraio", "feb", "february"],
  3: ["marzo", "mar", "march"],
  4: ["aprile", "apr", "april"],
  5: ["maggio", "mag", "may"],
  6: ["giugno", "giu", "june", "jun"],
  7: ["luglio", "lug", "july", "jul"],
  8: ["agosto", "ago", "august", "aug"],
  9: ["settembre", "set", "september", "sep", "sept"],
  10: ["ottobre", "ott", "october", "oct"],
  11: ["novembre", "nov", "november"],
  12: ["dicembre", "dic", "december", "dec"],
};

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

function parseIsoDate(str) {
  const s = String(str || "").trim();
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) {
    throw new Error(`Data non valida: ${JSON.stringify(str)} (formato richiesto: YYYY-MM-DD)`);
  }
  const year = Number(m[1]);
  const month = Number(m[2]);
  const day = Number(m[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) {
    throw new Error(`Data fuori range: ${JSON.stringify(str)}`);
  }
  const dt = new Date(Date.UTC(year, month - 1, day));
  if (dt.getUTCFullYear() !== year || dt.getUTCMonth() + 1 !== month || dt.getUTCDate() !== day) {
    throw new Error(`Data calendario inesistente: ${JSON.stringify(str)}`);
  }
  return { year, month, day };
}

function monthMatches(headerText, year, month) {
  const low = String(headerText || "").toLowerCase().replace(/\./g, " ").replace(/\s+/g, " ").trim();
  if (!low.includes(String(year))) return false;
  const aliases = MONTHS_MAP[Number(month)] || [];
  return aliases.some((a) => new RegExp(`(?:^|[^a-zà-ü])${a}(?:$|[^a-zà-ü])`, "i").test(low));
}

function parseArgs(argv) {
  const args = Array.from(argv || []);
  const out = {
    command: null,
    help: false,
    json: false,
    file: null,
    title: null,
    description: null,
    scheduleDate: null,
    scheduleTime: "18:00",
    visibility: null,
    madeForKids: false,
    category: null,
    lang: null,
    disableAutoCaptions: false,
    resumeVideoId: null,
    videoId: null,
    channelUrl: DEFAULT_CHANNEL_URL,
    limit: 10,
    debugScreenshots: null,
  };

  let i = 0;
  while (i < args.length) {
    const tok = args[i];
    if (tok === "--help" || tok === "-h") {
      out.help = true;
      i += 1;
      continue;
    }
    if (!out.command && !tok.startsWith("-")) {
      out.command = tok;
      i += 1;
      continue;
    }
    const nextVal = () => {
      if (i + 1 >= args.length) throw new Error(`Valore mancante per opzione ${tok}`);
      i += 1;
      return args[i];
    };
    switch (tok) {
      case "--json": out.json = true; break;
      case "--disable-auto-captions": out.disableAutoCaptions = true; break;
      case "--made-for-kids": out.madeForKids = true; break;
      case "--not-made-for-kids": out.madeForKids = false; break;
      case "--file": out.file = nextVal(); break;
      case "--title": out.title = nextVal(); break;
      case "--description": out.description = nextVal(); break;
      case "--schedule-date": out.scheduleDate = nextVal(); break;
      case "--schedule-time": out.scheduleTime = nextVal(); break;
      case "--visibility": out.visibility = String(nextVal()).toLowerCase(); break;
      case "--category": out.category = nextVal(); break;
      case "--lang": out.lang = nextVal(); break;
      case "--resume-video-id": out.resumeVideoId = nextVal(); break;
      case "--video-id": out.videoId = nextVal(); break;
      case "--channel-url": out.channelUrl = nextVal(); break;
      case "--limit": out.limit = Math.max(1, Number(nextVal()) || 10); break;
      case "--debug-screenshots": out.debugScreenshots = nextVal(); break;
      default:
        throw new Error(`Opzione non riconosciuta: ${tok}`);
    }
    i += 1;
  }
  return out;
}

function printHelp() {
  console.log(`Uso: node tools/video/youtube_studio_upload.cjs <comando> [opzioni]

Comandi:
  upload           Carica un video (o riprende una bozza con --resume-video-id) e lo programma/salva.
  list-recent      Elenca gli ultimi video caricati/programmati nel canale.
  clean-captions   Rimuove le tracce di sottotitoli automatici da /video/<ID>/translations.

Opzioni principali:
  --file <path>                 Percorso video locale (richiesto per upload senza --resume-video-id)
  --title <testo>               Titolo del video
  --description <testo>         Descrizione del video
  --schedule-date <YYYY-MM-DD>  Data programmazione (attiva modalita Programma)
  --schedule-time <HH:MM>       Ora programmazione (default: 18:00)
  --visibility <modo>           schedule | private | unlisted | public
  --category <nome>             Categoria YouTube (es. Musica)
  --lang <lingua>               Lingua del video (es. Italiano)
  --made-for-kids               Imposta destinato ai bambini (default: No)
  --disable-auto-captions       Esegue pulizia sottotitoli automatici dopo il salvataggio
  --resume-video-id <ID>        Riprende la bozza esistente invece di ricaricare il file
  --video-id <ID>               ID video per clean-captions
  --channel-url <url>           URL canale/upload YouTube Studio (default: https://studio.youtube.com/)
  --limit <N>                   Numero massimo righe per list-recent (default: 10)
  --debug-screenshots <dir>     Salva screenshot diagnostici (disattivati di default)
  --json                        Stampa output JSON strutturato`);
}

async function maybeShot(page, opts, name) {
  if (!opts.debugScreenshots) return null;
  fs.mkdirSync(opts.debugScreenshots, { recursive: true });
  const p = path.join(opts.debugScreenshots, `${name}.png`);
  await page.screenshot({ path: p }).catch(() => {});
  return p;
}

async function ensureNotAuthRedirect(page) {
  const curUrl = page.url();
  if (/accounts\.google\.com/i.test(curUrl)) {
    throw new Error(`AUTH_REQUIRED: redirect a ${curUrl}`);
  }
}

async function selectDropdownByLabel(page, selectKeyword, targetValue) {
  if (!targetValue) return null;
  const idx = await page.evaluate((kw) => {
    const els = Array.from(document.querySelectorAll("ytcp-form-select"));
    const re = new RegExp(kw, "i");
    return els.findIndex((el) => re.test((el.innerText || "").replace(/\s+/g, " ")));
  }, selectKeyword);
  if (idx < 0) return null;

  const sel = page.locator("ytcp-form-select").nth(idx);
  const currentText = (await sel.innerText().catch(() => "")).replace(/\s+/g, " ").trim();
  if (currentText.toLowerCase().includes(String(targetValue).toLowerCase())) {
    return currentText;
  }
  await sel.scrollIntoViewIfNeeded();
  await sel.click();
  await sleep(600);
  const opt = page.locator(`tp-yt-paper-item:has-text("${targetValue}")`).first();
  if (await opt.isVisible().catch(() => false)) {
    await opt.click();
    await sleep(500);
  } else {
    await page.keyboard.press("Escape").catch(() => {});
  }
  return (await sel.innerText().catch(() => "")).replace(/\s+/g, " ").trim();
}

async function selectCalendarDate(page, isoDate) {
  const { year, month, day } = parseIsoDate(isoDate);
  const dateTrigger = page.locator("#datepicker-trigger").first();
  await dateTrigger.waitFor({ state: "visible", timeout: 10000 });
  await dateTrigger.click();
  await sleep(900);

  // Never click the <input> covered by Polymer backdrop: select directly on scrollable calendar.
  const pick = await page.evaluate(({ y, m, d, monthsMap }) => {
    const aliases = monthsMap[String(m)] || [];
    const matchesHeader = (txt) => {
      const low = String(txt || "").toLowerCase().replace(/\./g, " ").replace(/\s+/g, " ").trim();
      if (!low.includes(String(y))) return false;
      return aliases.some((a) => new RegExp(`(?:^|[^a-zà-ü])${a}(?:$|[^a-zà-ü])`, "i").test(low));
    };

    const calRoot = document.querySelector("ytcp-scrollable-calendar") || document;
    const monthContainers = Array.from(
      calRoot.querySelectorAll(".calendar-month, .month-container, ytcp-date-picker-month")
    );
    let targetContainer = null;
    for (const mc of monthContainers) {
      const hdr = mc.querySelector(".calendar-month-label, .month-label, .header");
      if (hdr && matchesHeader(hdr.textContent || "")) {
        targetContainer = mc;
        break;
      }
    }
    const scope = targetContainer || calRoot;
    const spans = Array.from(scope.querySelectorAll("span.calendar-day"));
    for (const sp of spans) {
      const txt = (sp.textContent || "").trim();
      const disabled = sp.classList.contains("calendar-day-disabled") || sp.getAttribute("aria-disabled") === "true";
      if (txt === String(d) && !disabled && sp.offsetParent !== null) {
        sp.scrollIntoView({ block: "center" });
        sp.click();
        return { ok: true, usedMonthScope: Boolean(targetContainer), day: txt };
      }
    }
    return {
      ok: false,
      usedMonthScope: Boolean(targetContainer),
      monthHeaders: monthContainers.map((mc) => ((mc.querySelector(".calendar-month-label, .month-label, .header") || {}).textContent || "").trim()).slice(0, 6),
      sampleDays: spans.slice(0, 12).map((s) => (s.textContent || "").trim()),
    };
  }, { y: year, m: month, d: day, monthsMap: MONTHS_MAP });

  if (!pick.ok) {
    throw new Error(`Impossibile selezionare il giorno ${isoDate} nel datepicker YouTube: ${JSON.stringify(pick)}`);
  }
  await sleep(700);
  return pick;
}

async function cleanAutoCaptions(page, videoId) {
  await safeGoto(page, `https://studio.youtube.com/video/${videoId}/translations`, 30000);
  await sleep(3500);
  await ensureNotAuthRedirect(page);

  const info = await page.evaluate(() => {
    const bodyText = (document.body.innerText || "").replace(/\s+/g, " ").trim();
    const hasEditor = Boolean(document.querySelector("#m2-editor-button"));
    const rows = Array.from(document.querySelectorAll("ytgn-video-translation-row, tr, .table-row"));
    const autoRowIdx = rows.findIndex((r) => /automatic|automatici/i.test(r.innerText || ""));
    return {
      hasEditor,
      autoRowIdx,
      mentionsAuto: /automatic/i.test(bodyText),
      mentionsSubs: /Sottotitoli|Subtitles/i.test(bodyText),
    };
  });

  if (info.autoRowIdx >= 0) {
    const row = page.locator("ytgn-video-translation-row, tr, .table-row").nth(info.autoRowIdx);
    const menuBtn = row.locator('#actions-menu-button, ytcp-icon-button[aria-label*="Opzioni" i], button[aria-label*="Options" i]').first();
    if (await menuBtn.isVisible().catch(() => false)) {
      await menuBtn.click();
      await sleep(700);
      const delItem = page.locator('tp-yt-paper-item:has-text("Elimina"), tp-yt-paper-item:has-text("Delete")').first();
      if (await delItem.isVisible().catch(() => false)) {
        await delItem.click();
        await sleep(700);
        const confirmBtn = page.locator('#confirm-button, ytcp-button:has-text("Elimina"), button:has-text("Delete")').first();
        if (await confirmBtn.isVisible().catch(() => false)) {
          await confirmBtn.click();
          await sleep(1200);
        }
        return { ok: true, status: "deleted" };
      }
      await page.keyboard.press("Escape").catch(() => {});
    }
  }

  if (info.hasEditor) {
    return { ok: true, status: "editor_present_manual_or_pending" };
  }
  return { ok: true, status: info.mentionsAuto ? "auto_detected_no_menu" : "not_yet_generated" };
}

async function cmdListRecent(opts) {
  let releaseFn = null;
  try {
    const target = opts.channelUrl.includes("/videos")
      ? opts.channelUrl
      : `${opts.channelUrl.replace(/\/+$/, "")}/videos/upload`;
    const conn = await connectHiddenPage(target, {
      urlMatch: "studio.youtube.com",
      deescalate: true,
      muteAudio: true,
      retryOnCdpTimeout: true,
    });
    const page = conn.page;
    releaseFn = conn.release;
    await page.setViewportSize({ width: 1440, height: 900 });
    await sleep(3000);
    await ensureNotAuthRedirect(page);

    if (!page.url().includes("/videos")) {
      const contentLink = page.locator('a[href*="/videos/upload"], a[href*="/videos"]').first();
      if (await contentLink.isVisible().catch(() => false)) {
        await contentLink.click();
        await sleep(2500);
      }
    }

    const videos = await page.evaluate((limit) => {
      const rows = Array.from(document.querySelectorAll("ytcp-video-row")).slice(0, limit);
      return rows.map((row, idx) => {
        const a = row.querySelector('a[href*="/video/"]');
        const href = a ? (a.getAttribute("href") || "") : "";
        const m = href.match(/\/video\/([A-Za-z0-9_-]{6,})/);
        const titleEl = row.querySelector("#video-title");
        const descEl = row.querySelector(".description");
        const text = (row.innerText || "").replace(/\s+/g, " ").trim();
        return {
          idx,
          videoId: m ? m[1] : null,
          title: titleEl ? (titleEl.textContent || "").trim() : null,
          description: descEl ? (descEl.textContent || "").trim() : null,
          summary: text.slice(0, 320),
        };
      });
    }, opts.limit);

    const out = { ok: true, url: page.url(), count: videos.length, videos };
    console.log(opts.json ? JSON.stringify(out, null, 2) : JSON.stringify(out));
  } finally {
    if (releaseFn) await releaseFn().catch(() => {});
  }
}

async function cmdCleanCaptions(opts) {
  if (!opts.videoId) throw new Error("--video-id e obbligatorio per clean-captions");
  let releaseFn = null;
  try {
    const conn = await connectHiddenPage(`https://studio.youtube.com/video/${opts.videoId}/translations`, {
      urlMatch: "studio.youtube.com",
      deescalate: true,
      muteAudio: true,
      retryOnCdpTimeout: true,
    });
    const page = conn.page;
    releaseFn = conn.release;
    await page.setViewportSize({ width: 1440, height: 900 });
    const res = await cleanAutoCaptions(page, opts.videoId);
    const out = { ok: true, videoId: opts.videoId, autoCaptions: res };
    console.log(opts.json ? JSON.stringify(out, null, 2) : JSON.stringify(out));
  } finally {
    if (releaseFn) await releaseFn().catch(() => {});
  }
}

async function cmdUpload(opts) {
  if (!opts.resumeVideoId) {
    if (!opts.file) throw new Error("--file e obbligatorio per upload (oppure usa --resume-video-id)");
    if (!fs.existsSync(opts.file)) throw new Error(`File video non trovato: ${opts.file}`);
  }
  if (opts.scheduleDate) parseIsoDate(opts.scheduleDate);

  let releaseFn = null;
  let activePage = null;
  const result = {
    ok: false,
    videoId: opts.resumeVideoId || null,
    videoUrl: opts.resumeVideoId ? `https://youtu.be/${opts.resumeVideoId}` : null,
    title: opts.title,
    description: opts.description,
    visibility: opts.scheduleDate ? "schedule" : (opts.visibility || "private"),
    schedule: null,
    category: null,
    videoLang: null,
    autoCaptions: null,
    screenshots: {},
  };

  try {
    const entryUrl = opts.resumeVideoId
      ? `https://studio.youtube.com/video/${opts.resumeVideoId}/edit`
      : opts.channelUrl;

    const conn = await connectHiddenPage(entryUrl, {
      urlMatch: "studio.youtube.com",
      deescalate: true,
      muteAudio: true,
      retryOnCdpTimeout: true,
    });
    const page = conn.page;
    activePage = page;
    releaseFn = conn.release;
    await page.setViewportSize({ width: 1440, height: 900 });
    await sleep(2500);
    await ensureNotAuthRedirect(page);

    if (opts.resumeVideoId) {
      const editDraftBtn = page.locator("ytcp-button:has-text('Modifica bozza'), button:has-text('Modifica bozza')").first();
      if (await editDraftBtn.isVisible().catch(() => false)) {
        await editDraftBtn.click();
        await sleep(2200);
      }
    } else {
      const createBtn = page.locator("#create-icon, button:has-text('Crea'), ytcp-button#create-icon").first();
      await createBtn.waitFor({ state: "visible", timeout: 25000 });
      await createBtn.click();
      await sleep(1000);

      const uploadItem = page.locator("tp-yt-paper-item:has-text('Carica video'), #text-item-0").first();
      await uploadItem.waitFor({ state: "visible", timeout: 10000 });
      await uploadItem.click();
      await sleep(1500);

      await setFileInputFilesLarge(page, 'input[type="file"]', opts.file);
      await sleep(4500);
    }

    const titleBox = page.locator("#title-textarea #textbox").first();
    await titleBox.waitFor({ state: "visible", timeout: 45000 });

    if (opts.title) {
      await titleBox.click();
      await page.keyboard.press("Control+A");
      await page.keyboard.press("Backspace");
      await page.keyboard.insertText(opts.title);
      await sleep(400);
    }

    if (opts.description !== null) {
      const descBox = page.locator("#description-textarea #textbox").first();
      await descBox.click();
      await page.keyboard.press("Control+A");
      await page.keyboard.press("Backspace");
      await page.keyboard.insertText(opts.description);
      await sleep(400);
    }

    if (!opts.resumeVideoId) {
      const mfkName = opts.madeForKids ? "VIDEO_MADE_FOR_KIDS_MFK" : "VIDEO_MADE_FOR_KIDS_NOT_MFK";
      const mfkBtn = page.locator(`tp-yt-paper-radio-button[name="${mfkName}"]`).first();
      if (await mfkBtn.isVisible().catch(() => false)) {
        await mfkBtn.scrollIntoViewIfNeeded();
        await mfkBtn.click();
        await sleep(400);
      }

      for (let i = 0; i < 15; i++) {
        const linkText = await page.evaluate(() => {
          const a = document.querySelector('a[href*="youtu.be/"], a.ytcp-video-info');
          return a ? (a.getAttribute("href") || a.textContent || "").trim() : "";
        });
        if (linkText && linkText.includes("youtu.be/")) {
          result.videoUrl = linkText.startsWith("http") ? linkText : `https://${linkText.replace(/^\/+/, "")}`;
          const m = result.videoUrl.match(/youtu\.be\/([A-Za-z0-9_-]{6,})/);
          if (m) result.videoId = m[1];
          break;
        }
        await sleep(1000);
      }
    }

    if (opts.category || opts.lang) {
      const toggleMore = page.locator("#toggle-button").first();
      if (await toggleMore.isVisible().catch(() => false)) {
        await toggleMore.scrollIntoViewIfNeeded();
        await toggleMore.click();
        await sleep(900);
      }
      if (opts.category) result.category = await selectDropdownByLabel(page, "Categoria|Musica|Persone|Intrattenimento", opts.category);
      if (opts.lang) result.videoLang = await selectDropdownByLabel(page, "Lingua del video", opts.lang);
    }

    const sDet = await maybeShot(page, opts, "yt_details");
    if (sDet) result.screenshots.details = sDet;

    // Advance 3 steps to Visibility
    for (let step = 0; step < 3; step++) {
      const nextBtn = page.locator("#next-button").first();
      await nextBtn.waitFor({ state: "visible", timeout: 15000 });
      await nextBtn.click();
      await sleep(1200);
    }

    if (opts.scheduleDate || opts.visibility === "schedule") {
      if (!opts.scheduleDate) throw new Error("--schedule-date e obbligatorio quando --visibility=schedule");
      const schedBtn = page.locator(
        "#second-container-expand-button, tp-yt-paper-radio-button[name='SCHEDULE'], #schedule-radio-button"
      ).first();
      await schedBtn.waitFor({ state: "visible", timeout: 15000 });
      await schedBtn.scrollIntoViewIfNeeded();
      await schedBtn.click();
      await sleep(1000);

      await selectCalendarDate(page, opts.scheduleDate);

      const timeContainer = page.locator("ytcp-form-input-container#time-of-day-container input, #time-of-day-trigger").first();
      await timeContainer.waitFor({ state: "visible", timeout: 10000 });
      await timeContainer.click();
      await sleep(600);
      const timeOpt = page.locator(`tp-yt-paper-item:has-text("${opts.scheduleTime}")`).first();
      if (await timeOpt.isVisible().catch(() => false)) {
        await timeOpt.scrollIntoViewIfNeeded();
        await timeOpt.click();
      } else {
        await page.keyboard.press("Control+A");
        await page.keyboard.insertText(opts.scheduleTime);
        await page.keyboard.press("Enter");
      }
      await sleep(700);

      result.schedule = await page.evaluate(() => {
        const dt = document.querySelector("#datepicker-trigger");
        const tm = document.querySelector("#time-of-day-container input, #time-of-day-trigger");
        return {
          date: dt ? (dt.innerText || "").replace(/\s+/g, " ").trim() : null,
          time: tm ? (tm.value || tm.innerText || "").replace(/\s+/g, " ").trim() : null,
        };
      });
    } else {
      const mapVis = { private: "PRIVATE", unlisted: "UNLISTED", public: "PUBLIC" };
      const radioName = mapVis[opts.visibility || "private"] || "PRIVATE";
      const radio = page.locator(`tp-yt-paper-radio-button[name="${radioName}"]`).first();
      await radio.waitFor({ state: "visible", timeout: 15000 });
      await radio.click();
      await sleep(500);
    }

    const sPre = await maybeShot(page, opts, "yt_pre_save");
    if (sPre) result.screenshots.preSave = sPre;

    const doneBtn = page.locator("#done-button").first();
    await doneBtn.waitFor({ state: "visible", timeout: 10000 });
    const disabled = await doneBtn.evaluate((el) => el.hasAttribute("disabled") || el.getAttribute("aria-disabled") === "true");
    if (disabled) throw new Error("DONE_BUTTON_DISABLED: impossibile salvare/programmare su YouTube Studio");
    await doneBtn.click();
    await sleep(4500);

    const sDone = await maybeShot(page, opts, "yt_done");
    if (sDone) result.screenshots.done = sDone;

    if (!result.videoId) {
      const dialogLink = await page.evaluate(() => {
        const a = document.querySelector('a[href*="youtu.be/"]');
        return a ? a.getAttribute("href") : "";
      });
      if (dialogLink) {
        result.videoUrl = dialogLink;
        const m = dialogLink.match(/youtu\.be\/([A-Za-z0-9_-]{6,})/);
        if (m) result.videoId = m[1];
      }
    }

    if (opts.disableAutoCaptions && result.videoId) {
      result.autoCaptions = await cleanAutoCaptions(page, result.videoId);
    }

    result.ok = true;
    console.log(opts.json ? JSON.stringify(result, null, 2) : JSON.stringify(result));
  } catch (err) {
    if (activePage) {
      const errShot = path.join(os.tmpdir(), `yt_error_${Date.now()}.png`);
      await activePage.screenshot({ path: errShot }).catch(() => {});
      err.diagnosticScreenshot = errShot;
    }
    throw err;
  } finally {
    if (releaseFn) await releaseFn().catch(() => {});
  }
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help || !opts.command) {
    printHelp();
    return;
  }
  if (opts.command === "upload") await cmdUpload(opts);
  else if (opts.command === "list-recent") await cmdListRecent(opts);
  else if (opts.command === "clean-captions") await cmdCleanCaptions(opts);
  else throw new Error(`Comando non riconosciuto: ${opts.command}`);
}

if (require.main === module) {
  main()
    .then(() => process.exit(0))
    .catch((err) => {
      const payload = {
        ok: false,
        error: err && err.message ? err.message : String(err),
        diagnosticScreenshot: err && err.diagnosticScreenshot ? err.diagnosticScreenshot : null,
      };
      console.error(JSON.stringify(payload));
      process.exit(1);
    });
}

module.exports = {
  parseIsoDate,
  monthMatches,
  parseArgs,
};
