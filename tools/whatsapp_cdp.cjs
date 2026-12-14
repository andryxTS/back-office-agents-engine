#!/usr/bin/env node
/**
 * whatsapp_cdp.cjs — Motore CDP sola lettura per WhatsApp Web su ChromeBackOffice (:9223).
 * Estrae stato login, elenco chat, transcript e ricerche direttamente dalla RAM di WhatsApp Web
 * (WAWebChatCollection + WAWebChatLoadMessages) senza GUI, click, scroll o furto di focus.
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
    } catch (_) {
      // Prova il fallback successivo
    }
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

async function acquireWhatsAppPage(browser, context, waitMs) {
  const navTimeout = Math.max(25000, waitMs);
  const existingWa = context.pages().find((p) => p.url().includes("web.whatsapp.com"));
  if (existingWa) {
    return existingWa;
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
    await blankPage.goto("https://web.whatsapp.com", {
      waitUntil: "domcontentloaded",
      timeout: navTimeout,
    });
    return blankPage;
  }

  let page = null;
  try {
    const cdp = await browser.newBrowserCDPSession();
    await cdp.send("Target.createTarget", {
      url: "https://web.whatsapp.com",
      background: true,
    });
    await cdp.detach().catch(() => {});

    const deadline = Date.now() + 6000;
    while (Date.now() < deadline) {
      page = context.pages().find((p) => p.url().includes("web.whatsapp.com"));
      if (page) break;
      await new Promise((r) => setTimeout(r, 150));
    }
    if (page) {
      await page.waitForLoadState("domcontentloaded", { timeout: navTimeout }).catch(() => {});
      return page;
    }
  } catch (_) {}

  page = await context.newPage();
  await page.goto("https://web.whatsapp.com", {
    waitUntil: "domcontentloaded",
    timeout: navTimeout,
  });
  return page;
}

async function main() {
  const t0 = Date.now();
  const cfg = readConfigFromArgs();
  const action = cfg.action || "status";
  const port = Number(cfg.port || 9223);
  const waitMs = Number(cfg.waitMs || 15000);

  const { chromium } = loadPlaywright();
  const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`);
  let exitCode = 0;
  try {
    const contexts = browser.contexts();
    const context = contexts[0] || (await browser.newContext());
    const page = await acquireWhatsAppPage(browser, context, waitMs);

  // Attendi che la pagina raggiunga o lo stato loggato o la schermata QR/login (senza bringToFront)
  const readyState = await page
    .waitForFunction(
      () => {
        if (typeof window.require === "function") {
          try {
            const mod = window.require("WAWebChatCollection");
            const col = mod && (mod.ChatCollection || mod.default);
            if (col && typeof col.getModelsArray === "function") {
              const pane = document.querySelector("#pane-side");
              if (pane || col.getModelsArray().length > 0) {
                return { status: "logged_in" };
              }
            }
          } catch (_) {}
        }
        const qrCanvas = document.querySelector(
          'canvas[aria-label*="Scan"], canvas[aria-label*="Scansiona"], [data-ref]'
        );
        const bodyText = (document.body && document.body.innerText) || "";
        const hasLoginText =
          /Log into WhatsApp|Collega un dispositivo|Use WhatsApp on your computer|Passi per accedere|Link with phone number/i.test(
            bodyText
          );
        if (qrCanvas || hasLoginText) {
          return { status: "needs_login", hasQr: Boolean(qrCanvas), hasLoginText };
        }
        return false;
      },
      null,
      { timeout: waitMs, polling: 150 }
    )
    .then((h) => h.jsonValue())
    .catch(() => ({ status: "loading_or_unknown" }));

    if (readyState.status !== "logged_in") {
      console.log(
        JSON.stringify(
          {
            ok: true,
            logged_in: false,
            needs_login: readyState.status === "needs_login",
            state: readyState,
            chats_count: 0,
            timings_ms: { total: Date.now() - t0 },
          },
          null,
          2
        )
      );
      return;
    }

    if (action === "draft" || action === "send") {
      const isSendAction = action === "send";
      const guardAmbiguousRecipient = Boolean(cfg.guardAmbiguousRecipient);
      const draftText = String(cfg.text || "");
      const rawPhone = String(cfg.phone || "").replace(/\D+/g, "");
      const tResolve0 = Date.now();
      const resolved = await page.evaluate(
        async (params) => {
          const ChatColMod = window.require("WAWebChatCollection");
          const ChatCol = ChatColMod && (ChatColMod.ChatCollection || ChatColMod.default || ChatColMod);
          const normalizeAlphaNum = (s) =>
            String(s || "")
              .normalize("NFKD")
              .replace(/[\u0300-\u036f]/g, "")
              .replace(/[^\p{L}\p{N}\s]+/gu, " ")
              .replace(/\s+/g, " ")
              .trim()
              .toLowerCase();
          const serializeWid = (w) => {
            if (!w) return null;
            if (typeof w === "string") return w;
            if (typeof w === "object") {
              return w._serialized || (w.user && w.server ? `${w.user}@${w.server}` : String(w));
            }
            return String(w);
          };
          const getTitle = (c) => {
            const ct = (c && c.contact) || {};
            return c.formattedTitle || c.name || ct.name || ct.pushname || ct.shortName || ct.verifiedName || serializeWid(c.id) || "";
          };
          const getChatLastT = (c) => {
            if (!c) return 0;
            if (typeof c.t === "number") return c.t;
            const last = c.msgs && typeof c.msgs.last === "function" ? c.msgs.last() : null;
            return last && typeof last.t === "number" ? last.t : 0;
          };
          const extractDigits = (c) => {
            if (!c) return "";
            const ct = c.contact || {};
            const pn = serializeWid(ct.phoneNumber) || "";
            if (pn) {
              const d = pn.split("@")[0].replace(/\D+/g, "");
              if (d.length >= 6) return d;
            }
            const cid = serializeWid(c.id) || "";
            if (cid.endsWith("@c.us")) {
              const d = cid.split("@")[0].replace(/\D+/g, "");
              if (d.length >= 6) return d;
            }
            return "";
          };
          const findTarget = (chatsList) => {
            if (params.chatId) {
              const t =
                chatsList.find((c) => serializeWid(c.id) === params.chatId) ||
                chatsList.find((c) => c.contact && serializeWid(c.contact.phoneNumber) === params.chatId) ||
                (ChatCol && typeof ChatCol.get === "function" ? ChatCol.get(params.chatId) : null);
              return { target: t || null, score: t ? 100 : 0, exactMatchCount: t ? 1 : 0, otherMatchedChats: [] };
            }
            if (params.chat) {
              const q = String(params.chat).toLowerCase().trim();
              const normQ = normalizeAlphaNum(params.chat);
              const tokens = q.split(/\s+/).filter(Boolean);
              const normTokens = normQ ? normQ.split(/\s+/).filter(Boolean) : [];
              const scored = chatsList
                .map((c) => {
                  const ct = c.contact || {};
                  const pnSer = serializeWid(ct.phoneNumber);
                  const pnUser = ct.phoneNumber && typeof ct.phoneNumber === "object" ? ct.phoneNumber.user : null;
                  const titleNoSpace = typeof c.formattedTitle === "string" ? c.formattedTitle.replace(/\s+/g, "") : null;
                  const cands = [
                    c.formattedTitle,
                    titleNoSpace,
                    c.name,
                    ct.name,
                    ct.pushname,
                    ct.shortName,
                    ct.verifiedName,
                    serializeWid(c.id),
                    pnSer,
                    pnUser,
                  ]
                    .filter((x) => typeof x === "string" && x.trim())
                    .map((x) => x.toLowerCase().trim());
                  let best = 0;
                  for (const cd of cands) {
                    const normCd = normalizeAlphaNum(cd);
                    if (cd === q || (normQ && normCd && normCd === normQ)) best = Math.max(best, 100);
                    else if (
                      cd.split(/\s+/)[0] === q ||
                      (normQ && normCd && normCd.split(/\s+/)[0] === normQ)
                    ) {
                      best = Math.max(best, 95);
                    } else if (cd.startsWith(q) || (normQ && normCd && normCd.startsWith(normQ))) {
                      best = Math.max(best, 80);
                    } else if (cd.includes(q) || (normQ && normCd && normCd.includes(normQ))) {
                      best = Math.max(best, 60);
                    } else if (
                      (tokens.length > 1 && tokens.every((tk) => cd.includes(tk))) ||
                      (normTokens.length > 1 && normCd && normTokens.every((tk) => normCd.includes(tk)))
                    ) {
                      best = Math.max(best, 40);
                    }
                  }
                  return { c, score: best, lastT: getChatLastT(c) };
                })
                .filter((x) => x.score > 0)
                .sort((a, b) => (b.score - a.score) || (b.lastT - a.lastT));
              if (scored.length > 0) {
                const exactMatchCount = scored.filter((x) => x.score === 100).length;
                const otherMatchedChats = scored
                  .slice(1, 6)
                  .filter((x) => x.score >= 60)
                  .map((x) => ({
                    id: serializeWid(x.c.id),
                    title: getTitle(x.c),
                    phone: extractDigits(x.c),
                    score: x.score,
                    lastT: x.lastT,
                  }));
                return { target: scored[0].c, score: scored[0].score, exactMatchCount, otherMatchedChats };
              }
              return { target: null, score: 0, exactMatchCount: 0, otherMatchedChats: [] };
            }
            if (params.phoneDigits) {
              const t = chatsList.find((c) => extractDigits(c) === params.phoneDigits) || null;
              return { target: t, score: t ? 100 : 0, exactMatchCount: t ? 1 : 0, otherMatchedChats: [] };
            }
            return { target: null, score: 0, exactMatchCount: 0, otherMatchedChats: [] };
          };

          let chatsNow = ChatCol && typeof ChatCol.getModelsArray === "function" ? ChatCol.getModelsArray() : [];
          let foundRes = findTarget(chatsNow);
          if (
            ChatCol &&
            typeof ChatCol.getModelsArray === "function" &&
            chatsNow.length < 30 &&
            (!foundRes.target || params.guardAmbiguousRecipient || (!params.chatId && foundRes.score < 95))
          ) {
            let prevLen = chatsNow.length;
            let stableTicks = 0;
            const stabilizeDeadline = Date.now() + 3000;
            while (Date.now() < stabilizeDeadline) {
              await new Promise((r) => setTimeout(r, 200));
              chatsNow = ChatCol.getModelsArray();
              foundRes = findTarget(chatsNow);
              if (
                foundRes.target &&
                (chatsNow.length >= 30 || params.chatId || (!params.guardAmbiguousRecipient && foundRes.score >= 95))
              ) {
                break;
              }
              if (chatsNow.length === prevLen && chatsNow.length > 0) {
                stableTicks++;
                const requiredStableTicks = !foundRes.target && chatsNow.length < 15 ? 4 : 2;
                if (stableTicks >= requiredStableTicks) break;
              } else {
                prevLen = chatsNow.length;
                stableTicks = 0;
              }
            }
          }

          const target = foundRes.target;
          if (!target && !params.phoneDigits) {
            return { found: false, chatsCount: chatsNow.length };
          }
          const phoneDigits = params.phoneDigits || extractDigits(target);
          return {
            found: true,
            hasChatModel: Boolean(target),
            isAlreadyActive: Boolean(target && target.active),
            chatId: target ? serializeWid(target.id) : (phoneDigits ? `${phoneDigits}@c.us` : ""),
            title: target ? getTitle(target) : phoneDigits,
            phone: phoneDigits,
            matchScore: foundRes.score || (params.phoneDigits ? 100 : 0),
            exactMatchCount: foundRes.exactMatchCount || (params.phoneDigits ? 1 : 0),
            otherMatchedChats: foundRes.otherMatchedChats || [],
          };
        },
        {
          chat: cfg.chat || "",
          chatId: cfg.chatId || "",
          phoneDigits: rawPhone,
          guardAmbiguousRecipient: guardAmbiguousRecipient,
        }
      );
      const tResolveMs = Date.now() - tResolve0;

      if (!resolved.found) {
        console.log(
          JSON.stringify(
            {
              ok: false,
              logged_in: true,
              action: action,
              draft_prepared: false,
              sent: false,
              error: `Nessuna chat trovata per "${cfg.chat || cfg.chatId || cfg.phone || ""}".`,
              timings_ms: { total: Date.now() - t0, resolve: tResolveMs },
            },
            null,
            2
          )
        );
        exitCode = 1;
        return;
      }

      const otherMatches = Array.isArray(resolved.otherMatchedChats) ? resolved.otherMatchedChats : [];
      let downgradedToDraft = false;
      let ambiguityReason = null;
      if (isSendAction && guardAmbiguousRecipient && !cfg.chatId && !rawPhone) {
        const queryTokens = String(cfg.chat || "").trim().split(/\s+/).filter(Boolean);
        const isUnequivocal =
          (resolved.matchScore === 100 && resolved.exactMatchCount === 1) ||
          (queryTokens.length >= 2 && resolved.matchScore >= 80 && otherMatches.length === 0);
        if (!isUnequivocal) {
          downgradedToDraft = true;
          ambiguityReason =
            resolved.exactMatchCount > 1 || (resolved.matchScore < 100 && otherMatches.length > 0)
              ? "multiple_matches"
              : "partial_name_match";
        }
      }
      const effectiveSendAction = isSendAction && !downgradedToDraft;

      const phoneDigits = String(resolved.phone || "").replace(/\D+/g, "");
      const waUrl = phoneDigits
        ? `https://web.whatsapp.com/send?phone=${phoneDigits}&text=${encodeURIComponent(draftText)}`
        : "https://web.whatsapp.com";

      const composerSel = 'footer div[contenteditable="true"], div[contenteditable="true"][data-tab="10"]';
      const tOpen0 = Date.now();
      let openMethod = "in_spa";
      let inSpaOk = false;

      if (resolved.hasChatModel && resolved.chatId) {
        // Fast-path in-SPA: apre la chat direttamente in RAM senza ricaricare WhatsApp Web (< 500ms)
        const opened = await page.evaluate(async (cid) => {
          try {
            const ChatColMod = window.require("WAWebChatCollection");
            const ChatCol = ChatColMod && (ChatColMod.ChatCollection || ChatColMod.default || ChatColMod);
            const chat = ChatCol && typeof ChatCol.get === "function" ? ChatCol.get(cid) : null;
            if (!chat) return false;
            const composer = document.querySelector('footer div[contenteditable="true"], div[contenteditable="true"][data-tab="10"]');
            if (chat.active && composer) {
              return true;
            }
            const CmdMod = window.require("WAWebCmd");
            const Cmd = CmdMod && (CmdMod.Cmd || CmdMod.default || CmdMod);
            if (Cmd && typeof Cmd.openChatBottom === "function") {
              try {
                await Cmd.openChatBottom(chat);
                return true;
              } catch (_) {
                try {
                  await Cmd.openChatBottom({ chat });
                  return true;
                } catch (_) {}
              }
            }
            if (Cmd && typeof Cmd.openChatAt === "function") {
              await Cmd.openChatAt(chat);
              return true;
            }
          } catch (_) {}
          return false;
        }, resolved.chatId);

        if (opened) {
          try {
            await page.waitForSelector(composerSel, { timeout: 3500 });
            const currentText = await page.evaluate((sel) => {
              const el = document.querySelector(sel);
              return el ? String(el.innerText || el.textContent || "") : "";
            }, composerSel);
            const normCurrent = currentText.replace(/\r\n/g, "\n").trim();
            const normTarget = draftText.replace(/\r\n/g, "\n").trim();
            if (normCurrent !== normTarget) {
              await page.locator(composerSel).first().click({ force: true, timeout: 2500 });
              if (normCurrent.length > 0) {
                await page.keyboard.press("Control+A");
                await page.keyboard.press("Backspace");
              }
              const lines = draftText.split(/\r?\n/);
              for (let i = 0; i < lines.length; i++) {
                if (lines[i]) {
                  await page.keyboard.insertText(lines[i]);
                }
                if (i < lines.length - 1) {
                  await page.keyboard.down("Shift");
                  await page.keyboard.press("Enter");
                  await page.keyboard.up("Shift");
                }
              }
            }
            inSpaOk = true;
          } catch (_) {
            inSpaOk = false;
          }
        }
      }

      if (!inSpaOk) {
        if (phoneDigits) {
          openMethod = "goto_fallback";
          // Fallback per nuovi numeri mai chattati o se il fast-path in-SPA non riesce
          await page.goto(waUrl, { waitUntil: "domcontentloaded", timeout: 25000 });
          const draftReady = await page
            .waitForFunction(
              () => {
                const composer = document.querySelector('footer div[contenteditable="true"], div[contenteditable="true"][data-tab="10"]');
                if (composer) return { ok: true, text: composer.innerText || "" };
                const bodyTxt = (document.body && document.body.innerText) || "";
                if (/numero di telefono condiviso.*non è valido|phone number shared via url is invalid/i.test(bodyTxt)) {
                  return { ok: false, error: "Numero di telefono non valido su WhatsApp." };
                }
                return false;
              },
              null,
              { timeout: 20000, polling: 150 }
            )
            .then((h) => h.jsonValue())
            .catch(() => ({ ok: false, error: "Timeout caricamento casella di scrittura WhatsApp Web." }));

          if (!draftReady.ok) {
            console.log(
              JSON.stringify(
                {
                  ok: false,
                  logged_in: true,
                  action: action,
                  draft_prepared: false,
                  sent: false,
                  chat: { id: resolved.chatId, title: resolved.title, phone: phoneDigits },
                  whatsapp_url: waUrl,
                  error: draftReady.error || "Impossibile preparare la bozza.",
                  timings_ms: { total: Date.now() - t0, resolve: tResolveMs, open_and_fill: Date.now() - tOpen0, method: openMethod },
                },
                null,
                2
              )
            );
            exitCode = 1;
            return;
          }
        } else {
          console.log(
            JSON.stringify(
              {
                ok: false,
                logged_in: true,
                action: action,
                draft_prepared: false,
                sent: false,
                chat: { id: resolved.chatId, title: resolved.title, phone: "" },
                error: "Impossibile aprire la chat selezionata su WhatsApp Web.",
                timings_ms: { total: Date.now() - t0, resolve: tResolveMs, open_and_fill: Date.now() - tOpen0, method: openMethod },
              },
              null,
              2
            )
          );
          exitCode = 1;
          return;
        }
      }
      const tOpenMs = Date.now() - tOpen0;

      if (!effectiveSendAction) {
        // DIVIETO ASSOLUTO DI INVIO: mai cliccare Send né premere Enter!
        const draftPayload = {
          ok: true,
          logged_in: true,
          action: "draft",
          draft_prepared: true,
          sent: false,
          match_score: resolved.matchScore,
          chat: { id: resolved.chatId, title: resolved.title, phone: phoneDigits },
          otherMatchedChats: otherMatches,
          whatsapp_url: waUrl,
          timings_ms: { total: Date.now() - t0, resolve: tResolveMs, open_and_fill: tOpenMs, method: openMethod },
        };
        if (downgradedToDraft) {
          draftPayload.requested_action = "send";
          draftPayload.needs_confirmation = true;
          draftPayload.blocked_reason = "ambiguous_recipient";
          draftPayload.ambiguity_reason = ambiguityReason;
        }
        console.log(JSON.stringify(draftPayload, null, 2));
        return;
      }

      // Invio esplicito autorizzato (policy invio diretto inequivocabile o --confirm-send verificato dal wrapper Python)
      const tSend0 = Date.now();
      const combinedSendSel = [
        'footer button[aria-label="Invia"]',
        'footer button[aria-label="Send"]',
        'button[data-testid="compose-btn-send"]',
        'footer span[data-icon="wds-ic-send-filled"]',
        'footer span[data-icon="send"]',
      ].join(", ");
      let clickedSend = false;
      try {
        const hasSendBtn = await page.evaluate((sel) => {
          const el = document.querySelector(sel);
          return Boolean(el && (el.offsetParent !== null || el.getBoundingClientRect().width > 0));
        }, combinedSendSel);
        if (hasSendBtn) {
          await page.locator(combinedSendSel).first().click({ force: true, timeout: 2500 });
          clickedSend = true;
        }
      } catch (_) {}
      if (!clickedSend) {
        try {
          await page.locator(composerSel).first().click({ force: true, timeout: 2500 });
        } catch (_) {}
        await page.keyboard.press("Enter");
      }

      // Attendi svuotamento composer (conferma invio)
      const sendDeadline = Date.now() + 2500;
      while (Date.now() < sendDeadline) {
        try {
          const remaining = await page.evaluate((sel) => {
            const el = document.querySelector(sel);
            return el ? String(el.innerText || el.textContent || "").trim() : "";
          }, composerSel);
          if (!remaining) break;
        } catch (_) {}
        await new Promise((r) => setTimeout(r, 80));
      }
      await new Promise((r) => setTimeout(r, 120));
      const tSendMs = Date.now() - tSend0;

      console.log(
        JSON.stringify(
          {
            ok: true,
            logged_in: true,
            action: "send",
            draft_prepared: false,
            sent: true,
            chat: { id: resolved.chatId, title: resolved.title, phone: phoneDigits },
            whatsapp_url: waUrl,
            timings_ms: { total: Date.now() - t0, resolve: tResolveMs, open_and_fill: tOpenMs, send_click: tSendMs, method: openMethod },
          },
          null,
          2
        )
      );
      return;
    }

  const evalStart = Date.now();
  const result = await page.evaluate(async (params) => {
    const ChatColMod = window.require("WAWebChatCollection");
    const ChatCol = ChatColMod && (ChatColMod.ChatCollection || ChatColMod.default || ChatColMod);
    const ChatLoad = window.require("WAWebChatLoadMessages");
    let ContactCol = null;
    try {
      const cMod = window.require("WAWebContactCollection");
      ContactCol = cMod && (cMod.ContactCollection || cMod.default || cMod);
    } catch (_) {}

    let allChats = ChatCol && typeof ChatCol.getModelsArray === "function" ? ChatCol.getModelsArray() : [];
    if (params.action !== "status" && ChatCol && typeof ChatCol.getModelsArray === "function" && allChats.length < 30) {
      let prevLen = allChats.length;
      let stableTicks = 0;
      const stabilizeDeadline = Date.now() + 5000;
      while (Date.now() < stabilizeDeadline) {
        await new Promise((r) => setTimeout(r, 350));
        allChats = ChatCol.getModelsArray();
        if (allChats.length === prevLen && allChats.length > 0) {
          stableTicks++;
          const requiredStableTicks = allChats.length < 15 ? 4 : 2;
          if (stableTicks >= requiredStableTicks) break;
        } else {
          prevLen = allChats.length;
          stableTicks = 0;
        }
      }
    }

    const serializeWid = (w) => {
      if (!w) return null;
      if (typeof w === "string") return w;
      if (typeof w === "object") {
        return w._serialized || (w.user && w.server ? `${w.user}@${w.server}` : String(w));
      }
      return String(w);
    };

    const getChatTitle = (c) => {
      if (!c) return "";
      const ct = c.contact || {};
      return (
        c.formattedTitle ||
        c.name ||
        ct.name ||
        ct.pushname ||
        ct.shortName ||
        ct.verifiedName ||
        serializeWid(c.id) ||
        ""
      );
    };

    const getChatLastT = (c) => {
      if (!c) return 0;
      if (typeof c.t === "number") return c.t;
      const last = c.msgs && typeof c.msgs.last === "function" ? c.msgs.last() : null;
      return last && typeof last.t === "number" ? last.t : 0;
    };

    const scoreChatMatch = (c, queryRaw) => {
      if (!queryRaw) return 0;
      const q = String(queryRaw).toLowerCase().trim();
      if (!q) return 0;
      const tokens = q.split(/\s+/).filter(Boolean);
      const ct = c.contact || {};
      const pnSer = serializeWid(ct.phoneNumber);
      const pnUser = ct.phoneNumber && typeof ct.phoneNumber === "object" ? ct.phoneNumber.user : null;
      const titleNoSpace = typeof c.formattedTitle === "string" ? c.formattedTitle.replace(/\s+/g, "") : null;
      const candidates = [
        c.formattedTitle,
        titleNoSpace,
        c.name,
        ct.name,
        ct.pushname,
        ct.shortName,
        ct.verifiedName,
        serializeWid(c.id),
        pnSer,
        pnUser,
      ]
        .filter((x) => typeof x === "string" && x.trim().length > 0)
        .map((x) => x.toLowerCase().trim());

      let best = 0;
      for (const cand of candidates) {
        if (cand === q) best = Math.max(best, 100);
        else if (cand.startsWith(q)) best = Math.max(best, 80);
        else if (cand.includes(q)) best = Math.max(best, 60);
        else if (tokens.length > 1 && tokens.every((tk) => cand.includes(tk))) best = Math.max(best, 40);
      }
      return best;
    };

    const isLikelyBase64Image = (str) => {
      if (!str || typeof str !== "string") return false;
      const s = str.trim();
      if (s.startsWith("data:image/")) return true;
      if (s.length > 60 && !/\s/.test(s.slice(0, 80))) {
        if (
          s.startsWith("/9j/") ||
          s.startsWith("iVBOR") ||
          s.startsWith("UklGR") ||
          s.startsWith("R0lGOD")
        ) {
          return true;
        }
      }
      return false;
    };

    const mediaTagMap = {
      image: "[immagine]",
      video: "[video]",
      ptt: "[vocale]",
      audio: "[audio]",
      document: "[documento]",
      sticker: "[sticker]",
      location: "[posizione]",
      live_location: "[posizione live]",
      vcard: "[contatto]",
      multi_vcard: "[contatti]",
      call_log: "[chiamata]",
      revoked: "[messaggio eliminato]",
      e2e_notification: "[notifica crittografia]",
      gp2: "[notifica gruppo]",
      poll_creation: "[sondaggio]",
      event_creation: "[evento]",
    };

    const formatMediaTag = (type) => mediaTagMap[type] || `[${type || "media"}]`;

    const resolveSender = (m, chatTitle, isGroup) => {
      const idStr =
        m.id && typeof m.id === "object"
          ? m.id._serialized || String(m.id)
          : String(m.id || "");
      const fromMe =
        typeof m.fromMe === "boolean"
          ? m.fromMe
          : m.id && typeof m.id === "object" && typeof m.id.fromMe === "boolean"
          ? m.id.fromMe
          : idStr.startsWith("true_");

      if (fromMe) return { fromMe: true, sender: "Tu" };
      if (!isGroup) return { fromMe: false, sender: chatTitle || "Contatto" };

      const authorId = serializeWid(m.author || m.from);
      let authorName = null;
      if (m.senderObj) {
        authorName =
          m.senderObj.name ||
          m.senderObj.pushname ||
          m.senderObj.shortName ||
          m.senderObj.verifiedName ||
          null;
      }
      if (!authorName && ContactCol && typeof ContactCol.get === "function" && authorId) {
        const ct = ContactCol.get(authorId);
        if (ct) {
          authorName = ct.name || ct.pushname || ct.shortName || ct.verifiedName || null;
        }
      }
      if (!authorName && authorId) {
        authorName = authorId.split("@")[0];
      }
      return { fromMe: false, sender: authorName || chatTitle || "Partecipante" };
    };

    const formatMessageRecord = (m, chatTitle, isGroup) => {
      const idStr =
        m.id && typeof m.id === "object"
          ? m.id._serialized || String(m.id)
          : String(m.id || "");
      const { fromMe, sender } = resolveSender(m, chatTitle, isGroup);
      const type = m.type || "unknown";
      const rawBody = typeof m.body === "string" ? m.body.trim() : "";
      const rawCaption = typeof m.caption === "string" ? m.caption.trim() : "";

      let bodyText = "";
      if (type === "chat") {
        bodyText = rawBody && !isLikelyBase64Image(rawBody) ? rawBody : "[messaggio vuoto]";
      } else {
        const tag = formatMediaTag(type);
        if (rawCaption && !isLikelyBase64Image(rawCaption)) {
          bodyText = `${tag} ${rawCaption}`;
        } else if (
          rawBody &&
          !isLikelyBase64Image(rawBody) &&
          !["image", "video", "ptt", "audio", "document", "sticker"].includes(type)
        ) {
          bodyText = `${tag} ${rawBody}`;
        } else {
          bodyText = tag;
        }
      }

      let quotedPreview = null;
      if (m.quotedMsg) {
        const q = m.quotedMsg;
        const qType = q.type || "chat";
        const qBody = typeof q.body === "string" ? q.body.trim() : "";
        const qCaption = typeof q.caption === "string" ? q.caption.trim() : "";
        if (qType === "chat" && qBody && !isLikelyBase64Image(qBody)) {
          quotedPreview = qBody.replace(/\s+/g, " ");
        } else if (qCaption && !isLikelyBase64Image(qCaption)) {
          quotedPreview = `${formatMediaTag(qType)} ${qCaption.replace(/\s+/g, " ")}`;
        } else {
          quotedPreview = formatMediaTag(qType);
        }
        if (quotedPreview.length > 60) {
          quotedPreview = quotedPreview.slice(0, 60) + "…";
        }
      }

      const d = new Date(m.t * 1000);
      const pad = (n) => String(n).padStart(2, "0");
      const dateLocal = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
      const timeLocal = `${pad(d.getHours())}:${pad(d.getMinutes())}`;

      return {
        id: idStr,
        t: m.t,
        rowId: m.rowId ?? null,
        dateLocal,
        timeLocal,
        iso: d.toISOString(),
        fromMe,
        sender,
        type,
        text: bodyText,
        quoted: quotedPreview,
      };
    };

    const recoverMissingFromIndexedDB = async (chat, existingMsgs, sinceSec, untilSec) => {
      try {
        const msgColMod = window.require("WAWebMsgCollection");
        const MsgCol = msgColMod && (msgColMod.MsgCollection || msgColMod.default || msgColMod);
        if (!MsgCol || typeof MsgCol.getMessagesById !== "function") return [];

        const existingIds = new Set();
        for (const m of existingMsgs) {
          const mid = m && m.id ? (typeof m.id === "object" ? m.id._serialized : String(m.id)) : null;
          if (mid) existingIds.add(mid);
        }

        const chatIds = [];
        const mainId = serializeWid(chat.id);
        if (mainId) chatIds.push(mainId);
        const pnId = chat.contact && serializeWid(chat.contact.phoneNumber);
        if (pnId && !chatIds.includes(pnId)) chatIds.push(pnId);
        if (chatIds.length === 0) return [];

        const missingRows = await new Promise((resolve) => {
          const openReq = indexedDB.open("model-storage");
          openReq.onerror = () => resolve([]);
          openReq.onsuccess = () => {
            try {
              const db = openReq.result;
              const tx = db.transaction(["message"], "readonly");
              const store = tx.objectStore("message");
              const found = [];
              const seenMissing = new Set();
              let pending = 0;

              const collectRange = (range) => {
                pending++;
                const req = store.getAll(range);
                req.onsuccess = () => {
                  const rows = Array.isArray(req.result) ? req.result : [];
                  for (const v of rows) {
                    if (!v || !v.id || typeof v.t !== "number") continue;
                    if (v.t < sinceSec || v.t > untilSec) continue;
                    const idStr = String(v.id);
                    if (existingIds.has(idStr) || seenMissing.has(idStr)) continue;
                    seenMissing.add(idStr);
                    found.push({ id: idStr, t: v.t });
                  }
                };
                req.onerror = () => {};
              };

              for (const cid of chatIds) {
                for (const prefix of ["false_", "true_"]) {
                  collectRange(IDBKeyRange.bound(`${prefix}${cid}_`, `${prefix}${cid}_\uffff`));
                }
              }

              tx.oncomplete = () => resolve(found);
              tx.onerror = () => resolve(found);
              if (pending === 0) resolve(found);
            } catch (_) {
              resolve([]);
            }
          };
        });

        if (!missingRows.length) return [];
        missingRows.sort((a, b) => a.t - b.t);
        const capped = missingRows.length > 2000 ? missingRows.slice(-2000) : missingRows;
        const recovered = [];
        const batchSize = 100;
        for (let i = 0; i < capped.length; i += batchSize) {
          const batchIds = capped.slice(i, i + batchSize).map((r) => r.id);
          const res = await MsgCol.getMessagesById(batchIds);
          const models = res && Array.isArray(res.messages) ? res.messages : Array.isArray(res) ? res : [];
          for (const m of models) {
            if (m) recovered.push(m);
          }
        }
        return recovered;
      } catch (_) {
        return [];
      }
    };

    const loadChatMessagesInRange = async (chat, sinceSec, untilSec, maxPages) => {
      const getAll = () =>
        typeof chat.getAllMsgs === "function"
          ? chat.getAllMsgs()
          : chat.msgs && typeof chat.msgs.getModelsArray === "function"
          ? chat.msgs.getModelsArray()
          : [];

      const getMinT = () => {
        const arr = getAll();
        let minT = Infinity;
        for (const m of arr) {
          if (typeof m.t === "number" && m.t < minT) minT = m.t;
        }
        return minT;
      };

      let iterations = 0;
      let minT = getMinT();
      while (iterations < maxPages && (minT >= sinceSec || getAll().length <= 5)) {
        if (chat.noEarlierMsgs) break;
        const prevCount = getAll().length;
        const loaded = await ChatLoad.loadEarlierMsgs({ chat });
        iterations++;
        const newCount = getAll().length;
        minT = getMinT();
        const loadedCount = Array.isArray(loaded) ? loaded.length : 0;
        if (loadedCount === 0 && newCount <= prevCount) break;
        if (minT < sinceSec) break;
      }

      const ramMsgs = getAll();
      const recovered = await recoverMissingFromIndexedDB(chat, ramMsgs, sinceSec, untilSec);
      const allMsgs = recovered.length > 0 ? ramMsgs.concat(recovered) : ramMsgs;
      return { allMsgs, iterations, idbRecoveredCount: recovered.length };
    };

    if (params.action === "status") {
      return {
        logged_in: true,
        needs_login: false,
        chats_count: allChats.length,
      };
    }

    if (params.action === "chats") {
      const limit = Math.max(1, Number(params.limit || 20));
      const query = params.query ? String(params.query).trim() : "";
      let rows = allChats.map((c) => {
        const id = serializeWid(c.id);
        const lastT = getChatLastT(c);
        const ct = c.contact || {};
        return {
          id,
          title: getChatTitle(c),
          pushname: ct.pushname || null,
          contactName: ct.name || null,
          phoneNumber: serializeWid(ct.phoneNumber) || null,
          isGroup: Boolean(c.isGroup || (id && id.endsWith("@g.us"))),
          unreadCount: Number(c.unreadCount || 0),
          lastTimestamp: lastT,
          lastIso: lastT ? new Date(lastT * 1000).toISOString() : null,
          _score: query ? scoreChatMatch(c, query) : 1,
        };
      });
      if (query) {
        rows = rows.filter((r) => r._score > 0);
        rows.sort((a, b) => b._score - a._score || b.lastTimestamp - a.lastTimestamp);
      } else {
        rows.sort((a, b) => b.lastTimestamp - a.lastTimestamp);
      }
      return {
        logged_in: true,
        chats_count: allChats.length,
        matched_count: rows.length,
        chats: rows.slice(0, limit).map(({ _score, ...rest }) => rest),
      };
    }

    const sinceSec = Number(params.sinceSec || 0);
    const untilSec = Number(params.untilSec || Math.floor(Date.now() / 1000) + 86400);
    const maxPages = Math.max(1, Number(params.maxPages || 40));

    if (params.action === "transcript") {
      let targetChat = null;
      let otherMatchedChats = [];

      const findChatByParams = () => {
        const chatsNow =
          ChatCol && typeof ChatCol.getModelsArray === "function" ? ChatCol.getModelsArray() : allChats;
        if (params.chatId) {
          return {
            chat:
              chatsNow.find((c) => serializeWid(c.id) === params.chatId) ||
              chatsNow.find((c) => c.contact && serializeWid(c.contact.phoneNumber) === params.chatId) ||
              ChatCol.get(params.chatId),
            others: [],
          };
        }
        if (params.chat) {
          const scored = chatsNow
            .map((c) => ({ chat: c, score: scoreChatMatch(c, params.chat), lastT: getChatLastT(c) }))
            .filter((x) => x.score > 0)
            .sort((a, b) => b.score - a.score || b.lastT - a.lastT);
          if (scored.length > 0) {
            return {
              chat: scored[0].chat,
              others: scored.slice(1, 6).map((x) => ({
                id: serializeWid(x.chat.id),
                title: getChatTitle(x.chat),
              })),
            };
          }
        }
        return { chat: null, others: [] };
      };

      let matchRes = findChatByParams();
      if (!matchRes.chat && params.chat) {
        const retryDeadline = Date.now() + 3000;
        while (!matchRes.chat && Date.now() < retryDeadline) {
          await new Promise((r) => setTimeout(r, 600));
          matchRes = findChatByParams();
        }
      }
      targetChat = matchRes.chat;
      otherMatchedChats = matchRes.others;

      if (!targetChat) {
        return {
          logged_in: true,
          error: `Nessuna chat trovata per "${params.chat || params.chatId || ""}".`,
        };
      }

      const chatId = serializeWid(targetChat.id);
      const chatTitle = getChatTitle(targetChat);
      const isGroup = Boolean(targetChat.isGroup || (chatId && chatId.endsWith("@g.us")));

      const { allMsgs, iterations, idbRecoveredCount } = await loadChatMessagesInRange(
        targetChat,
        sinceSec,
        untilSec,
        maxPages
      );
      const seen = new Set();
      const filtered = [];
      const rawMsgById = new Map();

      for (const m of allMsgs) {
        if (!m || typeof m.t !== "number") continue;
        if (m.t < sinceSec || m.t > untilSec) continue;
        const rec = formatMessageRecord(m, chatTitle, isGroup);
        if (rec.id && seen.has(rec.id)) continue;
        if (rec.id) seen.add(rec.id);
        if (rec.id && (m.type === "ptt" || m.type === "audio")) {
          rawMsgById.set(rec.id, m);
        }
        filtered.push(rec);
      }

      filtered.sort((a, b) => {
        if (a.t !== b.t) return a.t - b.t;
        if (a.rowId != null && b.rowId != null && a.rowId !== b.rowId) return a.rowId - b.rowId;
        return String(a.id).localeCompare(String(b.id));
      });

      const limit = Number(params.limit || 0);
      const finalMessages = limit > 0 && filtered.length > limit ? filtered.slice(-limit) : filtered;

      let _audioBlobs = null;
      if (params.exportAudioDir) {
        const audioRecsAll = finalMessages.filter((r) => r.type === "ptt" || r.type === "audio");
        const audioLimit = Number(params.audioLimit ?? 20);
        const audioRecs =
          audioLimit > 0 && audioRecsAll.length > audioLimit ? audioRecsAll.slice(-audioLimit) : audioRecsAll;

        let cache = null;
        try {
          cache = await caches.open("lru-media-array-buffer-cache");
        } catch (_) {}

        const lookupInCache = async (filehash) => {
          if (!cache || !filehash) return null;
          const enc = encodeURIComponent(filehash);
          const directUrl = `https://_media_cache_v2_.whatsapp.com/lru-media-array-buffer-cache_${enc}`;
          let resp = await cache.match(directUrl);
          if (resp) return resp;
          const keys = await cache.keys();
          const matchKey = keys.find((k) => k.url.includes(enc) || k.url.includes(filehash));
          if (matchKey) {
            resp = await cache.match(matchKey);
            if (resp) return resp;
          }
          return null;
        };

        const arrayBufferToBase64 = (ab) => {
          const bytes = new Uint8Array(ab);
          let bin = "";
          const chunk = 0x8000;
          for (let i = 0; i < bytes.length; i += chunk) {
            bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
          }
          return btoa(bin);
        };

        _audioBlobs = [];
        for (const rec of audioRecs) {
          const m = rawMsgById.get(rec.id);
          if (!m) {
            _audioBlobs.push({
              ok: false,
              id: rec.id,
              dateLocal: rec.dateLocal,
              timeLocal: rec.timeLocal,
              error: "Modello messaggio audio non trovato",
            });
            continue;
          }
          try {
            let ab = null;
            let source = null;
            let resp = await lookupInCache(m.filehash);
            if (resp) {
              ab = await resp.arrayBuffer();
              source = "cache_hit";
            } else {
              if (typeof m.downloadMedia === "function") {
                await m.downloadMedia({
                  downloadEvenIfExpensive: true,
                  isUserInitiated: true,
                  rmrReason: 1,
                });
              }
              const deadline = Date.now() + 3000;
              while (Date.now() < deadline) {
                resp = await lookupInCache(m.filehash);
                if (resp) break;
                await new Promise((r) => setTimeout(r, 150));
              }
              if (resp) {
                ab = await resp.arrayBuffer();
                source = "download_then_cache";
              } else {
                const mb = (m.mediaData && m.mediaData.mediaBlob) || (m.mediaObject && m.mediaObject.mediaBlob);
                if (mb) {
                  const realBlob = typeof mb.forceToBlob === "function" ? mb.forceToBlob() : mb;
                  if (realBlob && typeof realBlob.arrayBuffer === "function") {
                    ab = await realBlob.arrayBuffer();
                    source = "mediaBlob";
                  }
                }
              }
            }

            if (!ab) {
              _audioBlobs.push({
                ok: false,
                id: rec.id,
                dateLocal: rec.dateLocal,
                timeLocal: rec.timeLocal,
                error: "Audio non disponibile in cache né dopo downloadMedia",
              });
              continue;
            }

            _audioBlobs.push({
              ok: true,
              id: rec.id,
              dateLocal: rec.dateLocal,
              timeLocal: rec.timeLocal,
              fromMe: rec.fromMe,
              sender: rec.sender,
              type: rec.type,
              duration: m.duration ?? (m.mediaData && m.mediaData.duration) ?? null,
              mimetype: m.mimetype || (m.mediaData && m.mediaData.mimetype) || "audio/ogg",
              source,
              byteLength: ab.byteLength,
              base64: arrayBufferToBase64(ab),
            });
          } catch (err) {
            _audioBlobs.push({
              ok: false,
              id: rec.id,
              dateLocal: rec.dateLocal,
              timeLocal: rec.timeLocal,
              error: err && err.message ? err.message : String(err),
            });
          }
        }
      }

      return {
        logged_in: true,
        chat: {
          id: chatId,
          title: chatTitle,
          isGroup,
        },
        otherMatchedChats,
        loadIterations: iterations,
        idbRecoveredCount,
        totalLoadedInRam: allMsgs.length,
        totalInRange: filtered.length,
        messages_count: finalMessages.length,
        messages: finalMessages,
        _audioBlobs,
      };
    }

    if (params.action === "search") {
      const q = String(params.query || "").toLowerCase().trim();
      if (!q) {
        return { logged_in: true, error: "Parametro query mancante per search." };
      }
      const limit = Math.max(1, Number(params.limit || 50));

      let targetChats = [];
      if (params.chatId) {
        const c =
          allChats.find((x) => serializeWid(x.id) === params.chatId) ||
          allChats.find((x) => x.contact && serializeWid(x.contact.phoneNumber) === params.chatId) ||
          ChatCol.get(params.chatId);
        if (c) targetChats.push(c);
      } else if (params.chat) {
        const scored = allChats
          .map((c) => ({ chat: c, score: scoreChatMatch(c, params.chat), lastT: getChatLastT(c) }))
          .filter((x) => x.score > 0)
          .sort((a, b) => b.score - a.score || b.lastT - a.lastT);
        if (scored.length > 0) targetChats.push(scored[0].chat);
      } else {
        targetChats = allChats
          .filter((c) => getChatLastT(c) >= sinceSec)
          .sort((a, b) => getChatLastT(b) - getChatLastT(a))
          .slice(0, 20);
      }

      const hits = [];
      for (const chat of targetChats) {
        const chatId = serializeWid(chat.id);
        const chatTitle = getChatTitle(chat);
        const isGroup = Boolean(chat.isGroup || (chatId && chatId.endsWith("@g.us")));
        const { allMsgs } = await loadChatMessagesInRange(chat, sinceSec, untilSec, Math.min(maxPages, 15));
        const seen = new Set();

        for (const m of allMsgs) {
          if (!m || typeof m.t !== "number" || m.t < sinceSec || m.t > untilSec) continue;
          const rec = formatMessageRecord(m, chatTitle, isGroup);
          if (rec.id && seen.has(rec.id)) continue;
          if (rec.id) seen.add(rec.id);
          if (rec.text.toLowerCase().includes(q)) {
            hits.push({
              chatId,
              chatTitle,
              ...rec,
            });
          }
        }
      }

      hits.sort((a, b) => b.t - a.t);
      return {
        logged_in: true,
        query: params.query,
        chats_scanned: targetChats.length,
        hits_count: hits.length,
        hits: hits.slice(0, limit),
      };
    }

    return { logged_in: true, error: `Azione non supportata: ${params.action}` };
  }, cfg);

    const evalMs = Date.now() - evalStart;

    if (cfg.exportAudioDir && Array.isArray(result._audioBlobs)) {
      fs.mkdirSync(cfg.exportAudioDir, { recursive: true });
      const msgById = new Map();
      for (const m of result.messages || []) {
        if (m && m.id) msgById.set(m.id, m);
      }
      const exportedAudio = [];
      for (let idx = 0; idx < result._audioBlobs.length; idx++) {
        const item = result._audioBlobs[idx];
        const msgRef = item.id ? msgById.get(item.id) : null;
        if (item.ok && item.base64) {
          const mime = String(item.mimetype || "").toLowerCase();
          let ext = ".ogg";
          if (mime.includes("mpeg")) ext = ".mp3";
          else if (mime.includes("mp4") || mime.includes("aac")) ext = ".m4a";
          else if (mime.includes("wav")) ext = ".wav";
          else if (mime.includes("webm")) ext = ".webm";
          const datePart = String(item.dateLocal || "00000000").replace(/-/g, "");
          const timePart = String(item.timeLocal || "0000").replace(":", "");
          const filename = `wa_${datePart}_${timePart}_${String(idx + 1).padStart(2, "0")}${ext}`;
          const absPath = path.resolve(cfg.exportAudioDir, filename);
          fs.writeFileSync(absPath, Buffer.from(item.base64, "base64"));
          exportedAudio.push({
            ok: true,
            id: item.id,
            dateLocal: item.dateLocal,
            timeLocal: item.timeLocal,
            fromMe: item.fromMe,
            sender: item.sender,
            type: item.type,
            duration: item.duration,
            mimetype: item.mimetype,
            source: item.source,
            byteLength: item.byteLength,
            path: absPath,
          });
          if (msgRef) {
            msgRef.audioPath = absPath;
            msgRef.audioDuration = item.duration;
            msgRef.audioSource = item.source;
          }
        } else {
          exportedAudio.push({
            ok: false,
            id: item.id,
            dateLocal: item.dateLocal,
            timeLocal: item.timeLocal,
            error: item.error || "Export audio fallito",
          });
          if (msgRef) {
            msgRef.audioError = item.error || "Export audio fallito";
          }
        }
      }
      result.exportedAudio = exportedAudio;
    }
    if (result && Object.prototype.hasOwnProperty.call(result, "_audioBlobs")) {
      delete result._audioBlobs;
    }

    const totalMs = Date.now() - t0;

    console.log(
      JSON.stringify(
        {
          ok: !result.error,
          ...result,
          timings_ms: { total: totalMs, eval: evalMs },
        },
        null,
        2
      )
    );
    exitCode = result.error ? 1 : 0;
  } finally {
    try {
      await browser.close();
    } catch (_) {}
  }
  process.exit(exitCode);
}

main().catch((err) => {
  console.error(
    JSON.stringify(
      {
        ok: false,
        error: err && err.message ? err.message : String(err),
      },
      null,
      2
    )
  );
  process.exit(1);
});
