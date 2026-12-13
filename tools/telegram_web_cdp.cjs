#!/usr/bin/env node
/**
 * telegram_web_cdp.cjs — Motore CDP sola lettura per Telegram Web K su ChromeBackOffice (:9223).
 * Estrae stato login, elenco chat, transcript, ricerca e audio/vocali (.ogg) direttamente
 * dai manager interni di Telegram Web K (rootScope.managers + appDownloadManager)
 * senza GUI, click, scroll, conferme di lettura o furto di focus.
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

function inferMimeType(filePath) {
  const ext = path.extname(String(filePath || "")).toLowerCase();
  const map = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".zip": "application/zip",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
    ".mp4": "video/mp4",
  };
  return map[ext] || "application/octet-stream";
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

async function acquireTelegramPage(browser, context, waitMs) {
  const navTimeout = Math.max(25000, waitMs);
  const existingTg = context.pages().find((p) => p.url().includes("web.telegram.org"));
  if (existingTg) {
    return existingTg;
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
    await blankPage.goto("https://web.telegram.org/k/", {
      waitUntil: "domcontentloaded",
      timeout: navTimeout,
    });
    return blankPage;
  }

  let page = null;
  try {
    const cdp = await browser.newBrowserCDPSession();
    await cdp.send("Target.createTarget", {
      url: "https://web.telegram.org/k/",
      background: true,
    });
    await cdp.detach().catch(() => {});

    const deadline = Date.now() + 6000;
    while (Date.now() < deadline) {
      page = context.pages().find((p) => p.url().includes("web.telegram.org"));
      if (page) break;
      await new Promise((r) => setTimeout(r, 150));
    }
    if (page) {
      await page.waitForLoadState("domcontentloaded", { timeout: navTimeout }).catch(() => {});
      return page;
    }
  } catch (_) {}

  page = await context.newPage();
  await page.goto("https://web.telegram.org/k/", {
    waitUntil: "domcontentloaded",
    timeout: navTimeout,
  });
  return page;
}

async function main() {
  const t0 = Date.now();
  const cfg = readConfigFromArgs();
  const port = Number(cfg.port || 9223);
  const waitMs = Number(cfg.waitMs || 15000);

  const { chromium } = loadPlaywright();
  const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`);
  let exitCode = 0;

  try {
    const contexts = browser.contexts();
    const context = contexts[0] || (await browser.newContext());
    const page = await acquireTelegramPage(browser, context, waitMs);

    const readyState = await page
      .waitForFunction(
        () => {
          const rs = window.rootScope;
          if (
            rs &&
            rs.myId &&
            rs.managers &&
            rs.managers.dialogsStorage &&
            rs.managers.appMessagesManager
          ) {
            return { status: "logged_in" };
          }
          const authEl = document.querySelector("#auth-pages, .page-signQR, canvas.qr-canvas");
          const bodyText = (document.body && document.body.innerText) || "";
          const hasLoginText = /Log in to Telegram|Accedi a Telegram|Sign in to Telegram/i.test(bodyText);
          if (authEl || hasLoginText) {
            return { status: "needs_login", hasQr: Boolean(authEl), hasLoginText };
          }
          return false;
        },
        null,
        { timeout: waitMs, polling: 400 }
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

    const evalCfg = { ...cfg };
    if (cfg.action === "send" && Array.isArray(cfg.files) && cfg.files.length > 0) {
      const payloads = [];
      for (const rawFile of cfg.files) {
        const absPath = path.resolve(String(rawFile || "").trim());
        if (!fs.existsSync(absPath) || !fs.statSync(absPath).isFile()) {
          throw new Error(`File allegato non trovato: ${absPath}`);
        }
        const buf = fs.readFileSync(absPath);
        payloads.push({
          name: path.basename(absPath),
          path: absPath,
          size: buf.length,
          mime: inferMimeType(absPath),
          base64: buf.toString("base64"),
          asPhoto: Boolean(cfg.asPhoto),
        });
      }
      evalCfg._filePayloads = payloads;
    } else if (cfg.action === "draft" && Array.isArray(cfg.files) && cfg.files.length > 0) {
      evalCfg._fileMeta = cfg.files.map((rawFile) => {
        const absPath = path.resolve(String(rawFile || "").trim());
        const exists = fs.existsSync(absPath) && fs.statSync(absPath).isFile();
        return {
          name: path.basename(absPath),
          path: absPath,
          size: exists ? fs.statSync(absPath).size : 0,
          mime: inferMimeType(absPath),
        };
      });
    }

    const evalStart = Date.now();
    const result = await page.evaluate(async (params) => {
      const rs = window.rootScope;
      const m = rs.managers;
      const myId = rs.myId;
      const proxy = window.apiManagerProxy;

      const peerCache = new Map();
      const getPeerCached = async (peerId) => {
        if (peerId == null) return null;
        if (peerCache.has(peerId)) return peerCache.get(peerId);
        let p = null;
        try {
          if (proxy && typeof proxy.getPeer === "function") {
            p = proxy.getPeer(peerId);
          }
        } catch (_) {}
        if (!p && m.appPeersManager && typeof m.appPeersManager.getPeer === "function") {
          try {
            p = await m.appPeersManager.getPeer(peerId);
          } catch (_) {}
        }
        peerCache.set(peerId, p || null);
        return p || null;
      };

      const formatPeerInfo = (peer, peerId) => {
        if (peerId === myId) {
          return {
            title: "Messaggi salvati",
            peerType: "saved",
            isGroup: false,
            username: (peer && (peer.username || (peer.usernames && peer.usernames[0] && peer.usernames[0].username))) || null,
            phone: (peer && peer.phone) || null,
          };
        }
        if (peer && peer._ === "channel") {
          return {
            title: peer.title || String(peerId),
            peerType: peer.pFlags && peer.pFlags.megagroup ? "group" : "channel",
            isGroup: true,
            username: peer.username || (peer.usernames && peer.usernames[0] && peer.usernames[0].username) || null,
            phone: null,
          };
        }
        if (peer && peer._ === "chat") {
          return {
            title: peer.title || String(peerId),
            peerType: "group",
            isGroup: true,
            username: null,
            phone: null,
          };
        }
        const fullName = peer
          ? [peer.first_name, peer.last_name].filter(Boolean).join(" ").trim()
          : "";
        const username =
          (peer && (peer.username || (peer.usernames && peer.usernames[0] && peer.usernames[0].username))) ||
          null;
        return {
          title: fullName || (username ? `@${username}` : String(peerId)),
          peerType: "user",
          isGroup: false,
          username,
          phone: (peer && peer.phone) || null,
        };
      };

      const loadDialogs = async (maxDialogs = 300, filterId = 0) => {
        const collected = [];
        const seenPeers = new Set();
        let offsetIndex;
        let safety = 0;

        while (collected.length < maxDialogs && safety < 20) {
          safety++;
          const batchLimit = Math.min(100, maxDialogs - collected.length);
          const args = { limit: batchLimit, filterId };
          if (offsetIndex !== undefined) {
            args.offsetIndex = offsetIndex;
          }
          const resp = await m.dialogsStorage.getDialogs(args);
          const rows = (resp && resp.dialogs) || [];
          if (rows.length === 0) break;

          let added = 0;
          for (const d of rows) {
            if (!d || d.peerId == null) continue;
            if (seenPeers.has(d.peerId)) continue;
            seenPeers.add(d.peerId);
            collected.push(d);
            added++;
          }

          const last = rows[rows.length - 1];
          const nextIdx =
            filterId === 1 && last && last.index_1 !== undefined
              ? last.index_1
              : last && last.index_0 !== undefined
              ? last.index_0
              : last && last.index_1;

          if ((resp && resp.isEnd) || added === 0 || nextIdx === undefined || nextIdx === offsetIndex) {
            break;
          }
          offsetIndex = nextIdx;
        }
        return collected;
      };

      const scoreDialogMatch = (row, queryRaw) => {
        if (!queryRaw) return 0;
        const q = String(queryRaw).toLowerCase().trim();
        if (!q) return 0;
        const tokens = q.split(/\s+/).filter(Boolean);
        const candidates = [
          row.title,
          row.username,
          row.username ? `@${row.username}` : null,
          row.phone,
          String(row.peerId),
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

      const classifyMessageMedia = (msg) => {
        if (!msg) return { type: "unknown", tag: "[media]" };
        if (msg._ === "messageService") {
          return { type: "service", tag: "[servizio]" };
        }
        const media = msg.media;
        if (!media) {
          return { type: "chat", tag: "" };
        }
        const mType = media._;
        if (mType === "messageMediaPhoto") {
          return { type: "image", tag: "[immagine]" };
        }
        if (mType === "messageMediaDocument") {
          const doc = media.document;
          const attrs = (doc && doc.attributes) || [];
          const audioAttr = attrs.find((a) => a && a._ === "documentAttributeAudio");
          if (audioAttr) {
            if (audioAttr.pFlags && audioAttr.pFlags.voice) {
              return { type: "ptt", tag: "[vocale]" };
            }
            return { type: "audio", tag: "[audio]" };
          }
          const videoAttr = attrs.find((a) => a && a._ === "documentAttributeVideo");
          if (videoAttr) {
            if (videoAttr.pFlags && videoAttr.pFlags.round_message) {
              return { type: "video_note", tag: "[videomessaggio]" };
            }
            return { type: "video", tag: "[video]" };
          }
          if (attrs.some((a) => a && a._ === "documentAttributeSticker")) {
            return { type: "sticker", tag: "[sticker]" };
          }
          const fnAttr = attrs.find((a) => a && a._ === "documentAttributeFilename");
          const fname = fnAttr && fnAttr.file_name ? fnAttr.file_name : null;
          return {
            type: "document",
            tag: fname ? `[documento: ${fname}]` : "[documento]",
          };
        }
        if (
          mType === "messageMediaGeo" ||
          mType === "messageMediaGeoLive" ||
          mType === "messageMediaVenue"
        ) {
          return { type: "location", tag: "[posizione]" };
        }
        if (mType === "messageMediaContact") {
          return { type: "vcard", tag: "[contatto]" };
        }
        if (mType === "messageMediaPoll") {
          return { type: "poll", tag: "[sondaggio]" };
        }
        if (mType === "messageMediaWebPage") {
          return { type: "chat", tag: "" };
        }
        return { type: mType || "media", tag: `[${mType || "media"}]` };
      };

      const pad = (n) => String(n).padStart(2, "0");

      const formatMessageRecord = async (msg, chatTitle, isGroup, peerId, msgMap, extraPeersById) => {
        const fromMe = Boolean((msg.pFlags && msg.pFlags.out) || msg.fromId === myId);
        let sender = "Tu";
        if (!fromMe) {
          if (!isGroup) {
            sender = chatTitle || "Contatto";
          } else {
            let fromPeer = null;
            if (msg.fromId != null) {
              fromPeer = (extraPeersById && extraPeersById.get(msg.fromId)) || (await getPeerCached(msg.fromId));
            }
            if (fromPeer) {
              sender = formatPeerInfo(fromPeer, msg.fromId).title;
            } else {
              sender = chatTitle || "Partecipante";
            }
          }
        }

        const { type, tag } = classifyMessageMedia(msg);
        const rawText = typeof msg.message === "string" ? msg.message.trim() : "";
        let bodyText = "";
        if (type === "chat") {
          bodyText = rawText || "[messaggio vuoto]";
        } else {
          bodyText = rawText ? `${tag} ${rawText}` : tag;
        }

        let quotedPreview = null;
        const replyId = msg.reply_to && msg.reply_to.reply_to_msg_id;
        if (replyId) {
          let qMsg = msgMap ? msgMap.get(replyId) : null;
          if (!qMsg && peerId != null) {
            try {
              if (proxy && typeof proxy.getMessageByPeer === "function") {
                qMsg = proxy.getMessageByPeer(peerId, replyId);
              }
              if (!qMsg && m.appMessagesManager && typeof m.appMessagesManager.getMessageByPeer === "function") {
                qMsg = await m.appMessagesManager.getMessageByPeer(peerId, replyId);
              }
            } catch (_) {}
          }
          if (qMsg) {
            const qClass = classifyMessageMedia(qMsg);
            const qRaw = typeof qMsg.message === "string" ? qMsg.message.trim().replace(/\s+/g, " ") : "";
            if (qClass.type === "chat" && qRaw) {
              quotedPreview = qRaw;
            } else if (qRaw) {
              quotedPreview = `${qClass.tag} ${qRaw}`;
            } else {
              quotedPreview = qClass.tag || "[messaggio]";
            }
            if (quotedPreview.length > 60) {
              quotedPreview = quotedPreview.slice(0, 60) + "…";
            }
          }
        }

        const d = new Date((msg.date || 0) * 1000);
        const dateLocal = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
        const timeLocal = `${pad(d.getHours())}:${pad(d.getMinutes())}`;

        return {
          id: String(msg.id),
          t: msg.date || 0,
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

      const buildDialogRows = async (dialogs) => {
        const rows = [];
        for (const d of dialogs) {
          const peer = await getPeerCached(d.peerId);
          const info = formatPeerInfo(peer, d.peerId);
          const topMsg = d.topMessage || null;
          const lastT = topMsg && typeof topMsg.date === "number" ? topMsg.date : 0;
          rows.push({
            id: String(d.peerId),
            peerId: d.peerId,
            title: info.title,
            username: info.username,
            phone: info.phone,
            peerType: info.peerType,
            isGroup: info.isGroup,
            unreadCount: Number(d.unread_count || 0),
            lastTimestamp: lastT,
            lastIso: lastT ? new Date(lastT * 1000).toISOString() : null,
          });
        }
        return rows;
      };

      if (params.action === "status") {
        const me = await getPeerCached(myId);
        const meInfo = formatPeerInfo(me, myId);
        const dResp = await m.dialogsStorage.getDialogs({ limit: 1, filterId: 0 });
        return {
          logged_in: true,
          needs_login: false,
          my_id: myId,
          me_name: meInfo.title,
          me_username: meInfo.username,
          chats_count: Number((dResp && dResp.count) || ((dResp && dResp.dialogs) || []).length),
        };
      }

      if (params.action === "chats") {
        const limit = Math.max(1, Number(params.limit || 20));
        const query = params.query ? String(params.query).trim() : "";
        const mainDialogs = await loadDialogs(300, 0);
        let rows = await buildDialogRows(mainDialogs);

        if (query) {
          let scored = rows
            .map((r) => ({ ...r, _score: scoreDialogMatch(r, query) }))
            .filter((r) => r._score > 0);
          if (scored.length === 0) {
            const archDialogs = await loadDialogs(150, 1);
            const archRows = await buildDialogRows(archDialogs);
            scored = archRows
              .map((r) => ({ ...r, _score: scoreDialogMatch(r, query) }))
              .filter((r) => r._score > 0);
          }
          scored.sort((a, b) => b._score - a._score || b.lastTimestamp - a.lastTimestamp);
          return {
            logged_in: true,
            chats_count: rows.length,
            matched_count: scored.length,
            chats: scored.slice(0, limit).map(({ _score, phone, ...rest }) => rest),
          };
        }

        rows.sort((a, b) => b.lastTimestamp - a.lastTimestamp);
        return {
          logged_in: true,
          chats_count: rows.length,
          matched_count: rows.length,
          chats: rows.slice(0, limit).map(({ phone, ...rest }) => rest),
        };
      }

      const sinceSec = Number(params.sinceSec || 0);
      const untilSec = Number(params.untilSec || Math.floor(Date.now() / 1000) + 86400);
      const maxPages = Math.max(1, Number(params.maxPages || 40));

      const resolveTargetChat = async (chatIdParam, chatQueryParam) => {
        if (chatIdParam != null && String(chatIdParam).trim() !== "") {
          const pid = Number(chatIdParam);
          if (!Number.isFinite(pid)) return { target: null, others: [] };
          const peer = await getPeerCached(pid);
          const info = formatPeerInfo(peer, pid);
          return {
            target: {
              id: String(pid),
              peerId: pid,
              title: info.title,
              username: info.username,
              peerType: info.peerType,
              isGroup: info.isGroup,
            },
            others: [],
          };
        }

        if (chatQueryParam) {
          const mainDialogs = await loadDialogs(300, 0);
          const mainRows = await buildDialogRows(mainDialogs);
          let scored = mainRows
            .map((r) => ({ row: r, score: scoreDialogMatch(r, chatQueryParam) }))
            .filter((x) => x.score > 0)
            .sort((a, b) => b.score - a.score || b.row.lastTimestamp - a.row.lastTimestamp);

          if (scored.length === 0) {
            const archDialogs = await loadDialogs(150, 1);
            const archRows = await buildDialogRows(archDialogs);
            scored = archRows
              .map((r) => ({ row: r, score: scoreDialogMatch(r, chatQueryParam) }))
              .filter((x) => x.score > 0)
              .sort((a, b) => b.score - a.score || b.row.lastTimestamp - a.row.lastTimestamp);
          }

          if (scored.length > 0) {
            const top = scored[0].row;
            return {
              target: {
                id: String(top.peerId),
                peerId: top.peerId,
                title: top.title,
                username: top.username,
                peerType: top.peerType,
                isGroup: top.isGroup,
              },
              bestScore: scored[0].score,
              secondScore: scored.length > 1 ? scored[1].score : 0,
              others: scored.slice(1, 6).map((x) => ({
                id: String(x.row.peerId),
                title: x.row.title,
                username: x.row.username,
                score: x.score,
              })),
            };
          }

          // Fallback per @username
          const qClean = String(chatQueryParam).trim();
          if (qClean.startsWith("@") && m.appUsersManager && typeof m.appUsersManager.resolveUsername === "function") {
            try {
              const resolved = await m.appUsersManager.resolveUsername(qClean.slice(1));
              if (resolved && resolved.id != null) {
                const pid = resolved._ === "channel" || resolved._ === "chat" ? -Number(resolved.id) : Number(resolved.id);
                const info = formatPeerInfo(resolved, pid);
                return {
                  target: {
                    id: String(pid),
                    peerId: pid,
                    title: info.title,
                    username: info.username,
                    peerType: info.peerType,
                    isGroup: info.isGroup,
                  },
                  others: [],
                };
              }
            } catch (_) {}
          }
        }
        return { target: null, others: [] };
      };

      const fetchHistoryInRange = async (peerId, pageCap) => {
        const msgMap = new Map();
        const orderedMsgs = [];
        let offsetId;
        let iterations = 0;

        while (iterations < pageCap) {
          iterations++;
          const args = { peerId, limit: 100 };
          if (offsetId !== undefined) args.offsetId = offsetId;
          const h = await m.appMessagesManager.getHistory(args);
          const mids = (h && h.history) || [];
          if (mids.length === 0) break;

          let oldestDate = Infinity;
          let added = 0;
          for (const mid of mids) {
            if (msgMap.has(mid)) continue;
            let msgObj = null;
            try {
              if (proxy && typeof proxy.getMessageByPeer === "function") {
                msgObj = proxy.getMessageByPeer(peerId, mid);
              }
              if (!msgObj && m.appMessagesManager && typeof m.appMessagesManager.getMessageByPeer === "function") {
                msgObj = await m.appMessagesManager.getMessageByPeer(peerId, mid);
              }
            } catch (_) {}
            if (!msgObj) continue;
            msgMap.set(mid, msgObj);
            orderedMsgs.push(msgObj);
            added++;
            if (typeof msgObj.date === "number" && msgObj.date < oldestDate) {
              oldestDate = msgObj.date;
            }
          }

          const lastMid = mids[mids.length - 1];
          if ((h && h.isEnd && h.isEnd.top) || added === 0 || lastMid === offsetId) {
            break;
          }
          if (oldestDate < sinceSec) {
            break;
          }
          offsetId = lastMid;
        }
        return { msgMap, orderedMsgs, iterations };
      };

      if (params.action === "transcript") {
        const { target, others } = await resolveTargetChat(params.chatId, params.chat);
        if (!target) {
          return {
            logged_in: true,
            error: `Nessuna chat trovata per "${params.chat || params.chatId || ""}".`,
          };
        }

        const { msgMap, orderedMsgs, iterations } = await fetchHistoryInRange(target.peerId, maxPages);
        const filtered = [];
        const rawAudioById = new Map();

        for (const msg of orderedMsgs) {
          if (!msg || typeof msg.date !== "number") continue;
          if (msg.date < sinceSec || msg.date > untilSec) continue;
          const rec = await formatMessageRecord(msg, target.title, target.isGroup, target.peerId, msgMap, null);
          if (rec.type === "ptt" || rec.type === "audio") {
            rawAudioById.set(rec.id, msg);
          }
          filtered.push(rec);
        }

        filtered.sort((a, b) => {
          if (a.t !== b.t) return a.t - b.t;
          return Number(a.id) - Number(b.id);
        });

        const limit = Number(params.limit || 0);
        const finalMessages = limit > 0 && filtered.length > limit ? filtered.slice(-limit) : filtered;

        let _audioBlobs = null;
        if (params.exportAudioDir) {
          const audioRecsAll = finalMessages.filter((r) => r.type === "ptt" || r.type === "audio");
          const audioLimit = Number(params.audioLimit ?? 20);
          const audioRecs =
            audioLimit > 0 && audioRecsAll.length > audioLimit ? audioRecsAll.slice(-audioLimit) : audioRecsAll;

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
            const msg = rawAudioById.get(rec.id);
            const doc = msg && msg.media && msg.media.document;
            if (!doc) {
              _audioBlobs.push({
                ok: false,
                id: rec.id,
                dateLocal: rec.dateLocal,
                timeLocal: rec.timeLocal,
                error: "Documento audio non trovato nel messaggio",
              });
              continue;
            }
            try {
              const blob = await window.appDownloadManager.downloadMedia({ media: doc }, "blob");
              if (!blob || typeof blob.arrayBuffer !== "function") {
                _audioBlobs.push({
                  ok: false,
                  id: rec.id,
                  dateLocal: rec.dateLocal,
                  timeLocal: rec.timeLocal,
                  error: "Blob audio non disponibile da appDownloadManager",
                });
                continue;
              }
              const ab = await blob.arrayBuffer();
              const attrs = doc.attributes || [];
              const audioAttr = attrs.find((a) => a && a._ === "documentAttributeAudio");
              _audioBlobs.push({
                ok: true,
                id: rec.id,
                dateLocal: rec.dateLocal,
                timeLocal: rec.timeLocal,
                fromMe: rec.fromMe,
                sender: rec.sender,
                type: rec.type,
                duration: audioAttr && audioAttr.duration != null ? audioAttr.duration : null,
                mimetype: doc.mime_type || blob.type || "audio/ogg",
                source: "appDownloadManager",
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
            id: target.id,
            peerId: target.peerId,
            title: target.title,
            username: target.username,
            peerType: target.peerType,
            isGroup: target.isGroup,
          },
          otherMatchedChats: others,
          loadIterations: iterations,
          totalLoadedInRam: orderedMsgs.length,
          totalInRange: filtered.length,
          messages_count: finalMessages.length,
          messages: finalMessages,
          _audioBlobs,
        };
      }

      if (params.action === "search") {
        const q = String(params.query || "").trim();
        if (!q) {
          return { logged_in: true, error: "Parametro query mancante per search." };
        }
        const qLow = q.toLowerCase();
        const limit = Math.max(1, Number(params.limit || 50));

        if (params.chatId || params.chat) {
          const { target } = await resolveTargetChat(params.chatId, params.chat);
          if (!target) {
            return {
              logged_in: true,
              error: `Nessuna chat trovata per "${params.chat || params.chatId || ""}".`,
            };
          }
          const { msgMap, orderedMsgs } = await fetchHistoryInRange(target.peerId, Math.min(maxPages, 20));
          const hits = [];
          for (const msg of orderedMsgs) {
            if (!msg || typeof msg.date !== "number") continue;
            if (msg.date < sinceSec || msg.date > untilSec) continue;
            const rec = await formatMessageRecord(msg, target.title, target.isGroup, target.peerId, msgMap, null);
            if (rec.text.toLowerCase().includes(qLow)) {
              hits.push({
                chatId: target.id,
                chatTitle: target.title,
                ...rec,
              });
            }
          }
          hits.sort((a, b) => b.t - a.t);
          return {
            logged_in: true,
            query: q,
            mode: "chat_history",
            chats_scanned: 1,
            hits_count: hits.length,
            hits: hits.slice(0, limit),
          };
        }

        // Ricerca globale server-side su tutte le chat (MTProto messages.searchGlobal)
        const res = await m.apiManager.invokeApi("messages.searchGlobal", {
          q,
          filter: { _: "inputMessagesFilterEmpty" },
          min_date: sinceSec,
          max_date: untilSec,
          offset_rate: 0,
          offset_peer: { _: "inputPeerEmpty" },
          offset_id: 0,
          limit: Math.min(limit, 100),
        });

        const usersById = new Map();
        for (const u of (res && res.users) || []) {
          if (u && u.id != null) usersById.set(Number(u.id), u);
        }
        const chatsById = new Map();
        for (const c of (res && res.chats) || []) {
          if (c && c.id != null) chatsById.set(Number(c.id), c);
        }

        const hits = [];
        for (const msg of (res && res.messages) || []) {
          if (!msg || typeof msg.date !== "number") continue;
          if (msg.date < sinceSec || msg.date > untilSec) continue;

          const pidObj = msg.peer_id || {};
          let chatPeer = null;
          let chatPeerId = null;
          if (pidObj._ === "peerUser") {
            chatPeerId = Number(pidObj.user_id);
            chatPeer = usersById.get(chatPeerId) || (await getPeerCached(chatPeerId));
          } else if (pidObj._ === "peerChat") {
            chatPeerId = -Number(pidObj.chat_id);
            chatPeer = chatsById.get(Number(pidObj.chat_id)) || (await getPeerCached(chatPeerId));
          } else if (pidObj._ === "peerChannel") {
            chatPeerId = -Number(pidObj.channel_id);
            chatPeer = chatsById.get(Number(pidObj.channel_id)) || (await getPeerCached(chatPeerId));
          }

          const chatInfo = formatPeerInfo(chatPeer, chatPeerId);
          // Normalizza fromId per messaggi globali grezzi se mancante
          if (msg.fromId == null && msg.from_id) {
            if (msg.from_id._ === "peerUser") msg.fromId = Number(msg.from_id.user_id);
            else if (msg.from_id._ === "peerChat") msg.fromId = -Number(msg.from_id.chat_id);
            else if (msg.from_id._ === "peerChannel") msg.fromId = -Number(msg.from_id.channel_id);
          }

          const rec = await formatMessageRecord(msg, chatInfo.title, chatInfo.isGroup, chatPeerId, null, usersById);
          hits.push({
            chatId: chatPeerId != null ? String(chatPeerId) : null,
            chatTitle: chatInfo.title,
            ...rec,
          });
        }

        hits.sort((a, b) => b.t - a.t);
        return {
          logged_in: true,
          query: q,
          mode: "searchGlobal",
          chats_scanned: "all",
          hits_count: hits.length,
          hits: hits.slice(0, limit),
        };
      }

      if (params.action === "draft" || params.action === "send") {
        const isSend = params.action === "send";
        const resolved = await resolveTargetChat(params.chatId, params.chat);
        const target = resolved.target;
        const others = resolved.others || [];
        if (!target) {
          return {
            logged_in: true,
            sent: false,
            error: `Nessuna chat trovata per "${params.chat || params.chatId || ""}".`,
          };
        }

        const bestScore = resolved.bestScore != null ? resolved.bestScore : 100;
        const secondScore = resolved.secondScore != null ? resolved.secondScore : 0;
        if (isSend && params.guardAmbiguousRecipient && !params.chatId && (bestScore < 95 || secondScore >= 60)) {
          return {
            logged_in: true,
            sent: false,
            blocked_reason: "ambiguous_recipient",
            chat: target,
            otherMatchedChats: others,
            message: `Destinatario potenzialmente ambiguo per "${params.chat || ""}". Conferma il contatto prima dell'invio.`,
          };
        }

        const textVal = typeof params.text === "string" ? params.text : "";

        if (!isSend) {
          let draftSynced = false;
          if (textVal.trim() && m.appDraftsManager && typeof m.appDraftsManager.syncDraft === "function") {
            try {
              await m.appDraftsManager.syncDraft({
                peerId: target.peerId,
                localDraft: {
                  _: "draftMessage",
                  message: textVal,
                  date: Math.floor(Date.now() / 1000),
                },
                saveOnServer: true,
                force: true,
              });
              draftSynced = true;
            } catch (_) {}
          }
          if (params.openChat && window.appImManager && typeof window.appImManager.setInnerPeer === "function") {
            try {
              await window.appImManager.setInnerPeer({ peerId: target.peerId });
            } catch (_) {}
          }
          return {
            logged_in: true,
            drafted: true,
            draft_synced: draftSynced,
            sent: false,
            chat: target,
            otherMatchedChats: others,
            text: textVal,
            files: params._fileMeta || [],
          };
        }

        const filePayloads = Array.isArray(params._filePayloads) ? params._filePayloads : [];
        if (!textVal.trim() && filePayloads.length === 0) {
          return {
            logged_in: true,
            sent: false,
            error: "Specifica almeno un testo (--text) oppure uno o più file (--file).",
          };
        }

        const b64ToFile = (b64, name, mime) => {
          const bin = atob(b64);
          const bytes = new Uint8Array(bin.length);
          for (let i = 0; i < bin.length; i++) {
            bytes[i] = bin.charCodeAt(i);
          }
          return new File([bytes], name, { type: mime || "application/octet-stream" });
        };

        let beforeTopMid = 0;
        try {
          const hBefore = await m.appMessagesManager.getHistory({ peerId: target.peerId, limit: 5 });
          const midsBefore = (hBefore && hBefore.history) || [];
          if (midsBefore.length > 0) {
            beforeTopMid = Math.max(...midsBefore.map((x) => Number(x) || 0));
          }
        } catch (_) {}

        let expectedCount = 0;
        if (filePayloads.length === 0) {
          await m.appMessagesManager.sendText({ peerId: target.peerId, text: textVal });
          expectedCount = 1;
        } else {
          let captionForFiles = textVal;
          if (captionForFiles.length > 1024) {
            await m.appMessagesManager.sendText({ peerId: target.peerId, text: captionForFiles });
            expectedCount += 1;
            captionForFiles = "";
            await new Promise((r) => setTimeout(r, 300));
          }
          for (let i = 0; i < filePayloads.length; i++) {
            const fp = filePayloads[i];
            const fileObj = b64ToFile(fp.base64, fp.name, fp.mime);
            const cap = i === filePayloads.length - 1 ? captionForFiles : "";
            await m.appMessagesManager.sendFile({
              peerId: target.peerId,
              file: fileObj,
              isMedia: Boolean(fp.asPhoto),
              caption: cap,
            });
            expectedCount += 1;
            if (i < filePayloads.length - 1) {
              await new Promise((r) => setTimeout(r, 400));
            }
          }
        }

        let sentMessageIds = [];
        const pollDeadline = Date.now() + 15000;
        while (Date.now() < pollDeadline) {
          try {
            const hAfter = await m.appMessagesManager.getHistory({
              peerId: target.peerId,
              limit: Math.max(6, expectedCount + 4),
            });
            const midsAfter = (hAfter && hAfter.history) || [];
            const newMids = midsAfter.filter((mid) => Number(mid) > beforeTopMid && Number.isInteger(Number(mid)));
            if (newMids.length >= expectedCount) {
              sentMessageIds = newMids.map((x) => Number(x));
              break;
            }
          } catch (_) {}
          await new Promise((r) => setTimeout(r, 500));
        }

        return {
          logged_in: true,
          sent: true,
          chat: target,
          otherMatchedChats: others,
          text_sent: Boolean(textVal.trim()),
          files_count: filePayloads.length,
          files_sent: filePayloads.map((f) => ({ name: f.name, size: f.size, mime: f.mime })),
          sent_message_ids: sentMessageIds,
        };
      }

      return { logged_in: true, error: `Azione non supportata: ${params.action}` };
    }, evalCfg);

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
          const filename = `tg_${datePart}_${timePart}_${String(idx + 1).padStart(2, "0")}${ext}`;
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
