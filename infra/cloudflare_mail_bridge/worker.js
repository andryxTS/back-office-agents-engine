import { connect } from "cloudflare:sockets";
import {
  DEFAULT_TIMEOUT_MS,
  BridgeValidationError,
  timingSafeEqualSha256,
  bytesToBase64,
  base64ToBytes,
  concatBytes,
  withTimeout,
  validateHostAndPort,
  sanitizeImapFolder,
  sanitizeImapQuery,
  sanitizeImapFlags,
  sanitizeSmtpAddress,
  sanitizeImapSection,
  sanitizeUid,
  sanitizeErrorMessage,
  dotStuffAndTerminateSmtp,
  ByteStream,
  parseBodyStructure,
  handlePresenceHeartbeat,
  handlePresenceStatus,
  handlePresenceRelease,
  handleSeqNext,
  handleKvGet,
  handleKvPut,
  BridgeStateSqlCore,
  resolveStateBackend,
  MAIL_ACTIONS,
  shouldRouteMailViaEuDo,
  utf8Enc,
  utf8Dec,
} from "./bridge_core.js";

const SERVICE_NAME = "ag-cf-mail-bridge";
const SERVICE_VERSION = "2.6.0";

const SEARCH_HEADER_FIELDS =
  "FROM TO CC SUBJECT DATE MESSAGE-ID IN-REPLY-TO CONTENT-TYPE X-RICEVUTA X-TRASPORTO";
const BODYSTRUCTURE_HEADER_FIELDS =
  "FROM TO CC SUBJECT DATE MESSAGE-ID CONTENT-TYPE X-RICEVUTA X-TRASPORTO X-RIFERIMENTO-MESSAGE-ID";

const ALLOWED_STORE_MODES = new Set(["+FLAGS", "-FLAGS", "FLAGS"]);

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204 });
    }

    if (request.method !== "POST") {
      return jsonResponse({ ok: false, error: "Metodo consentito: POST" }, 405);
    }

    // 1. Verifica Secret configurato su Cloudflare
    if (!env.BRIDGE_SECRET || env.BRIDGE_SECRET.length < 16) {
      return jsonResponse(
        {
          ok: false,
          error: "BRIDGE_SECRET non configurato (o troppo corto) nelle variabili Secret del Worker.",
        },
        500
      );
    }

    // 2. Autenticazione Bearer constant-time (SHA-256)
    const authHeader = request.headers.get("Authorization") || "";
    const token = authHeader.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";
    const validAuth = await timingSafeEqualSha256(token, env.BRIDGE_SECRET);
    if (!validAuth) {
      return jsonResponse({ ok: false, error: "Unauthorized: BRIDGE_SECRET non valido." }, 401);
    }

    let body;
    try {
      body = await request.json();
    } catch {
      return jsonResponse({ ok: false, error: "Body JSON non valido." }, 400);
    }

    const action = body?.action;
    const smtpEnabled = String(env.ALLOW_SMTP_SEND ?? "true").toLowerCase() !== "false";
    const secretsToRedact = [
      env.BRIDGE_SECRET,
      body?.password,
      body?.imap_password,
    ].filter(Boolean);

    try {
      switch (action) {
        case "ping": {
          const stateBackend = resolveStateBackend(env);
          return jsonResponse({
            ok: true,
            service: SERVICE_NAME,
            version: SERVICE_VERSION,
            smtp_enabled: smtpEnabled,
            kv_configured: stateBackend.configured,
            storage_backend: stateBackend.backend,
            colo: request.cf?.colo || null,
            country: request.cf?.country || null,
            continent: request.cf?.continent || null,
            eu_relay_available: Boolean(env.BRIDGE_STATE_DO),
            mail_egress_mode: String(env.MAIL_EGRESS_MODE || "eu_auto").trim().toLowerCase(),
            ts: new Date().toISOString(),
          });
        }
        case "presence_heartbeat":
          return jsonResponse(await handlePresenceHeartbeat(body, env));
        case "presence_status":
          return jsonResponse(await handlePresenceStatus(body, env));
        case "presence_release":
          return jsonResponse(await handlePresenceRelease(body, env));
        case "seq_next":
          return jsonResponse(await handleSeqNext(body, env));
        case "kv_get":
          return jsonResponse(await handleKvGet(body, env));
        case "kv_put":
          return jsonResponse(await handleKvPut(body, env));
        default: {
          if (!MAIL_ACTIONS.has(action)) {
            return jsonResponse({ ok: false, error: `Azione sconosciuta: ${String(action)}` }, 400);
          }
          if (action === "smtp_send" && !smtpEnabled) {
            return jsonResponse(
              {
                ok: false,
                error: "Invio SMTP disabilitato su questo Worker (ALLOW_SMTP_SEND=false).",
                action,
              },
              403
            );
          }
          if (shouldRouteMailViaEuDo({ action, body, requestCf: request.cf, env })) {
            const euNs =
              typeof env.BRIDGE_STATE_DO.jurisdiction === "function"
                ? env.BRIDGE_STATE_DO.jurisdiction("eu")
                : env.BRIDGE_STATE_DO;
            const doId = euNs.idFromName("mail-egress-eu");
            const stub = euNs.get(doId, { locationHint: "weur" });
            const doResp = await stub.fetch("https://bridge-state.internal/__mail_exec", {
              method: "POST",
              headers: { "Content-Type": "application/json; charset=utf-8" },
              body: JSON.stringify({ action, body }),
            });
            return new Response(doResp.body, {
              status: doResp.status,
              headers: {
                "Content-Type": "application/json; charset=utf-8",
                "X-Bridge-Egress": "eu-do",
              },
            });
          }
          const result = await executeMailAction(action, body, env, smtpEnabled);
          return jsonResponse(result.data, result.status);
        }
      }
    } catch (err) {
      const status =
        err instanceof BridgeValidationError && err.statusCode ? err.statusCode : 502;
      return jsonResponse(
        { ok: false, error: sanitizeErrorMessage(err, secretsToRedact), action },
        status
      );
    }
  },
};

function jsonResponse(data, status = 200, extraHeaders = null) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...(extraHeaders || {}) },
  });
}

async function executeMailAction(action, body, env, smtpEnabled) {
  switch (action) {
    case "imap_folders":
      return { status: 200, data: await handleImapFolders(body, env) };
    case "imap_search":
      return { status: 200, data: await handleImapSearch(body, env) };
    case "imap_bodystructure":
      return { status: 200, data: await handleImapBodyStructure(body, env) };
    case "imap_fetch_part":
      return { status: 200, data: await handleImapFetchPart(body, env) };
    case "imap_read":
      return { status: 200, data: await handleImapRead(body, env) };
    case "imap_append":
      return { status: 200, data: await handleImapAppend(body, env) };
    case "imap_store_flags":
      return { status: 200, data: await handleImapStoreFlags(body, env) };
    case "imap_delete":
      return { status: 200, data: await handleImapDelete(body, env) };
    case "smtp_send":
      if (!smtpEnabled) {
        return {
          status: 403,
          data: {
            ok: false,
            error: "Invio SMTP disabilitato su questo Worker (ALLOW_SMTP_SEND=false).",
            action,
          },
        };
      }
      return { status: 200, data: await handleSmtpSend(body, env) };
    default:
      return { status: 400, data: { ok: false, error: `Azione sconosciuta: ${String(action)}` } };
  }
}

/* ============================================================================
 * CLIENT IMAP SU cloudflare:sockets
 * ========================================================================== */

function imapQuoteAscii(str) {
  return '"' + str.replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';
}

function isSimpleAscii(str) {
  return /^[\x20-\x7E]*$/.test(str);
}

const BODY_LITERAL_LINE_RE =
  /(?:BODY(?:\.PEEK)?\[[^\]]*\](?:<\d+>)?|RFC822(?:\.HEADER|\.TEXT)?)\s*\{\d+\}$/i;

class ImapClient {
  constructor(cfg, env, overrideCreds = null) {
    const validated = validateHostAndPort(
      cfg.imap_host,
      cfg.imap_port ?? 993,
      "imap",
      env?.ALLOWED_HOSTS
    );
    this.host = validated.host;
    this.port = validated.port;
    this.ssl = cfg.imap_ssl !== false;
    this.user = overrideCreds?.user ?? cfg.username ?? cfg.email;
    this.pass = overrideCreds?.pass ?? cfg.password;
    this.tagNum = 0;
    this.socket = null;
    this.stream = null;
    this.writer = null;
  }

  nextTag() {
    this.tagNum += 1;
    return "A" + String(this.tagNum).padStart(4, "0");
  }

  async connectAndLogin() {
    if (!this.user || !this.pass) {
      throw new BridgeValidationError("Credenziali IMAP incomplete (username, password).", 400);
    }

    const mode = this.ssl ? "on" : "starttls";
    this.socket = connect({ hostname: this.host, port: this.port }, { secureTransport: mode });
    await withTimeout(this.socket.opened, DEFAULT_TIMEOUT_MS, `apertura IMAP ${this.host}:${this.port}`);

    this.stream = new ByteStream(this.socket.readable);
    this.writer = this.socket.writable.getWriter();

    const greeting = await this.stream.readLineText();
    if (!greeting.startsWith("* OK") && !greeting.startsWith("* PREAUTH")) {
      throw new Error(`Greeting IMAP inatteso: ${greeting.slice(0, 120)}`);
    }

    if (!this.ssl) {
      const stRes = await this.command("STARTTLS");
      if (!stRes.ok) throw new Error(`STARTTLS IMAP fallito: ${stRes.tagLine}`);
      this.stream.release();
      this.writer.releaseLock();
      this.socket = this.socket.startTls();
      this.stream = new ByteStream(this.socket.readable);
      this.writer = this.socket.writable.getWriter();
    }

    if (!greeting.startsWith("* PREAUTH")) {
      await this.login();
    }
  }

  async writeStr(str) {
    await withTimeout(this.writer.write(utf8Enc.encode(str)), DEFAULT_TIMEOUT_MS, "scrittura IMAP");
  }

  async login() {
    if (isSimpleAscii(this.user) && isSimpleAscii(this.pass)) {
      const res = await this.command(`LOGIN ${imapQuoteAscii(this.user)} ${imapQuoteAscii(this.pass)}`);
      if (!res.ok) throw new Error(`Autenticazione IMAP fallita: ${res.tagLine}`);
      return;
    }

    // Fallback literal RFC 3501 per credenziali UTF-8
    const tag = this.nextTag();
    const uBytes = utf8Enc.encode(this.user);
    const pBytes = utf8Enc.encode(this.pass);
    await this.writeStr(`${tag} LOGIN {${uBytes.length}}\r\n`);
    const c1 = await this.stream.readLineText();
    if (!c1.startsWith("+")) throw new Error(`LOGIN literal rifiutato (user): ${c1}`);
    await withTimeout(
      this.writer.write(concatBytes(uBytes, utf8Enc.encode(` {${pBytes.length}}\r\n`))),
      DEFAULT_TIMEOUT_MS,
      "LOGIN user"
    );
    const c2 = await this.stream.readLineText();
    if (!c2.startsWith("+")) throw new Error(`LOGIN literal rifiutato (pass): ${c2}`);
    await withTimeout(
      this.writer.write(concatBytes(pBytes, utf8Enc.encode("\r\n"))),
      DEFAULT_TIMEOUT_MS,
      "LOGIN pass"
    );
    const res = await this._readTagged(tag);
    if (!res.ok) throw new Error(`Autenticazione IMAP fallita: ${res.tagLine}`);
  }

  async command(cmd) {
    const tag = this.nextTag();
    await this.writeStr(`${tag} ${cmd}\r\n`);
    return await this._readTagged(tag);
  }

  async append(folder, flagsTokens, rawEmlBytes) {
    const tag = this.nextTag();
    const fQuoted = imapQuoteAscii(folder);
    const flagsPart = flagsTokens.length > 0 ? `(${flagsTokens.join(" ")}) ` : "";
    await this.writeStr(`${tag} APPEND ${fQuoted} ${flagsPart}{${rawEmlBytes.length}}\r\n`);

    const cont = await this.stream.readLineText();
    if (!cont.startsWith("+")) {
      throw new Error(`APPEND rifiutato dal server (${folder}): ${cont}`);
    }

    await withTimeout(
      this.writer.write(concatBytes(rawEmlBytes, utf8Enc.encode("\r\n"))),
      DEFAULT_TIMEOUT_MS * 2,
      "scrittura payload APPEND"
    );
    const res = await this._readTagged(tag);
    if (!res.ok) throw new Error(`APPEND fallito su '${folder}': ${res.tagLine}`);
    return res;
  }

  async _readTagged(tag) {
    const lines = [];
    const fetchBlocks = [];
    let currentFetch = null;

    while (true) {
      const line = await this.stream.readLineText();
      const litMatch = line.match(/\{(\d+)\}$/);
      let literal = null;
      if (litMatch) {
        const len = parseInt(litMatch[1], 10);
        literal = await this.stream.readExact(len);
      }

      if (line.startsWith(tag + " ")) {
        if (currentFetch) fetchBlocks.push(currentFetch);
        const status = line.slice(tag.length + 1).split(" ")[0].toUpperCase();
        return { ok: status === "OK", status, tagLine: line, lines, fetchBlocks };
      }

      if (line.startsWith("* ")) {
        if (currentFetch) {
          fetchBlocks.push(currentFetch);
          currentFetch = null;
        }
        if (/^\*\s+\d+\s+FETCH\b/i.test(line)) {
          currentFetch = { meta: "", literals: [] };
          this._appendFetchSegment(currentFetch, line, literal);
        } else {
          lines.push({ line, literal });
        }
      } else if (currentFetch) {
        this._appendFetchSegment(currentFetch, line, literal);
      } else {
        lines.push({ line, literal });
      }
    }
  }

  _appendFetchSegment(fetchBlk, line, literal) {
    if (literal && !BODY_LITERAL_LINE_RE.test(line) && literal.length <= 8192) {
      // Metadata literal (e.g., non-ASCII filename inside BODYSTRUCTURE) -> inline as quoted string
      const inlined = line.replace(/\{\d+\}$/, imapQuoteAscii(utf8Dec.decode(literal)));
      fetchBlk.meta = fetchBlk.meta ? `${fetchBlk.meta} ${inlined}` : inlined;
      return;
    }
    fetchBlk.meta = fetchBlk.meta ? `${fetchBlk.meta} ${line}` : line;
    if (literal) {
      fetchBlk.literals.push(literal);
    }
  }

  async close() {
    try {
      if (this.writer) await this.writeStr(`${this.nextTag()} LOGOUT\r\n`);
    } catch {}
    try {
      if (this.stream) await this.stream.cancel();
    } catch {}
    try {
      if (this.writer) this.writer.releaseLock();
    } catch {}
    try {
      if (this.socket) await this.socket.close();
    } catch {}
  }
}

function parseFlagsFromMeta(meta) {
  const flagsM = meta.match(/\bFLAGS\s+\(([^)]*)\)/i);
  return flagsM ? flagsM[1].trim().split(/\s+/).filter(Boolean) : [];
}

function parseUidFromMeta(meta) {
  const uidM = meta.match(/\bUID\s+(\d+)/i);
  return uidM ? parseInt(uidM[1], 10) : null;
}

function parseSizeFromMeta(meta) {
  const sizeM = meta.match(/\bRFC822\.SIZE\s+(\d+)/i);
  return sizeM ? parseInt(sizeM[1], 10) : 0;
}

function selectFetchBlockWithLiteral(fetchBlocks, targetUid) {
  const exact = fetchBlocks.find(
    (b) => b.literals.length > 0 && parseUidFromMeta(b.meta) === targetUid
  );
  if (exact) return exact;
  return fetchBlocks.find((b) => b.literals.length > 0) || null;
}

/* ============================================================================
 * IMAP HANDLERS
 * ========================================================================== */

async function handleImapFolders(body, env) {
  const client = new ImapClient(body, env);
  try {
    await client.connectAndLogin();
    const res = await client.command('LIST "" "*"');
    if (!res.ok) throw new Error(`LIST fallito: ${res.tagLine}`);

    const folders = [];
    for (const item of res.lines) {
      // Gestisce delimiter quotato con escape (es. "\\") e NIL
      const m = item.line.match(/^\*\s+LIST\s+\(([^)]*)\)\s+(?:"((?:\\.|[^"\\])*)"|NIL)\s+(.*)$/i);
      if (!m) continue;
      const flags = m[1].trim().split(/\s+/).filter(Boolean);
      const delimiter = m[2] !== undefined ? m[2].replace(/\\(.)/g, "$1") : null;
      let name = "";
      if (item.literal) {
        name = utf8Dec.decode(item.literal);
      } else {
        name = m[3].trim();
        if (name.startsWith('"') && name.endsWith('"')) {
          name = name.slice(1, -1).replace(/\\(.)/g, "$1");
        }
      }
      folders.push({ name, flags, delimiter });
    }
    return { ok: true, folders };
  } finally {
    await client.close();
  }
}

async function handleImapSearch(body, env) {
  const folder = sanitizeImapFolder(body.folder || "INBOX");
  const query = sanitizeImapQuery(body.query || "ALL");
  const limit = Math.max(1, Math.min(Number(body.limit || 20) || 20, 100));

  const client = new ImapClient(body, env);
  try {
    await client.connectAndLogin();
    const sel = await client.command(`EXAMINE ${imapQuoteAscii(folder)}`);
    if (!sel.ok) throw new Error(`Cartella '${folder}' non trovata: ${sel.tagLine}`);

    let uidvalidity = "";
    for (const item of sel.lines || []) {
      const uvMatch = String(item.line || "").match(/\[\s*UIDVALIDITY\s+(\d+)\s*\]/i);
      if (uvMatch) {
        uidvalidity = uvMatch[1];
        break;
      }
    }

    const hasNonAscii = /[^\x00-\x7F]/.test(query);
    let searchRes;
    if (hasNonAscii) {
      searchRes = await client.command(`UID SEARCH CHARSET UTF-8 ${query}`);
      if (!searchRes.ok) {
        searchRes = await client.command(`UID SEARCH ${query}`);
      }
    } else {
      searchRes = await client.command(`UID SEARCH ${query}`);
    }
    if (!searchRes.ok) {
      throw new Error(`UID SEARCH fallito: ${searchRes.tagLine}`);
    }

    const uids = [];
    for (const item of searchRes.lines) {
      const m = item.line.match(/^\*\s+SEARCH\s*(.*)$/i);
      if (m && m[1]) {
        for (const tok of m[1].trim().split(/\s+/)) {
          const n = parseInt(tok, 10);
          if (!Number.isNaN(n) && n > 0) uids.push(n);
        }
      }
    }

    if (uids.length === 0) {
      return { ok: true, folder, uidvalidity, total: 0, messages: [] };
    }

    // I più recenti in IMAP hanno UID più alti
    const selected = uids.slice(-limit).reverse();
    const fetchRes = await client.command(
      `UID FETCH ${selected.join(",")} (UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS (${SEARCH_HEADER_FIELDS})])`
    );
    if (!fetchRes.ok) throw new Error(`UID FETCH headers fallito: ${fetchRes.tagLine}`);

    const messages = [];
    for (const blk of fetchRes.fetchBlocks) {
      const uid = parseUidFromMeta(blk.meta);
      if (uid === null) continue;
      const headerBytes = blk.literals[0] || new Uint8Array(0);
      messages.push({
        uid,
        flags: parseFlagsFromMeta(blk.meta),
        size: parseSizeFromMeta(blk.meta),
        headers_base64: bytesToBase64(headerBytes),
      });
    }

    messages.sort((a, b) => (b.uid || 0) - (a.uid || 0));
    return { ok: true, folder, uidvalidity, total: uids.length, messages };
  } finally {
    await client.close();
  }
}

async function handleImapBodyStructure(body, env) {
  const folder = sanitizeImapFolder(body.folder || "INBOX");
  const uid = sanitizeUid(body.uid);

  const client = new ImapClient(body, env);
  try {
    await client.connectAndLogin();
    const sel = await client.command(`EXAMINE ${imapQuoteAscii(folder)}`);
    if (!sel.ok) throw new Error(`Cartella '${folder}' non trovata: ${sel.tagLine}`);

    const res = await client.command(
      `UID FETCH ${uid} (UID FLAGS RFC822.SIZE BODYSTRUCTURE BODY.PEEK[HEADER.FIELDS (${BODYSTRUCTURE_HEADER_FIELDS})])`
    );
    if (!res.ok) throw new Error(`UID FETCH BODYSTRUCTURE ${uid} fallito: ${res.tagLine}`);

    const blk =
      res.fetchBlocks.find(
        (b) => parseUidFromMeta(b.meta) === uid && /\bBODYSTRUCTURE\b/i.test(b.meta)
      ) ||
      res.fetchBlocks.find((b) => /\bBODYSTRUCTURE\b/i.test(b.meta));

    if (!blk) {
      throw new Error(`Messaggio UID ${uid} non trovato nella cartella '${folder}'.`);
    }

    const parsed = parseBodyStructure(blk.meta);
    const headerBytes = blk.literals[0] || new Uint8Array(0);

    return {
      ok: true,
      folder,
      uid,
      flags: parseFlagsFromMeta(blk.meta),
      size: parseSizeFromMeta(blk.meta),
      headers_base64: bytesToBase64(headerBytes),
      parts: parsed.parts,
      has_attachments: parsed.has_attachments,
      total_attachment_bytes: parsed.total_attachment_bytes,
    };
  } finally {
    await client.close();
  }
}

async function handleImapFetchPart(body, env) {
  const folder = sanitizeImapFolder(body.folder || "INBOX");
  const uid = sanitizeUid(body.uid);
  const section = sanitizeImapSection(body.section);

  const client = new ImapClient(body, env);
  try {
    await client.connectAndLogin();
    const sel = await client.command(`EXAMINE ${imapQuoteAscii(folder)}`);
    if (!sel.ok) throw new Error(`Cartella '${folder}' non trovata: ${sel.tagLine}`);

    const res = await client.command(`UID FETCH ${uid} (UID BODY.PEEK[${section}])`);
    if (!res.ok) throw new Error(`UID FETCH parte ${section} (UID ${uid}) fallito: ${res.tagLine}`);

    const blk = selectFetchBlockWithLiteral(res.fetchBlocks, uid);
    if (!blk) {
      throw new Error(`Parte '${section}' non trovata per UID ${uid} nella cartella '${folder}'.`);
    }

    let raw = blk.literals[0];
    for (const l of blk.literals) {
      if (l.length > raw.length) raw = l;
    }

    return {
      ok: true,
      folder,
      uid,
      section,
      data_base64: bytesToBase64(raw),
      size: raw.length,
    };
  } finally {
    await client.close();
  }
}

async function handleImapRead(body, env) {
  const folder = sanitizeImapFolder(body.folder || "INBOX");
  const uid = sanitizeUid(body.uid);
  const markSeen = body.mark_seen === true;

  const client = new ImapClient(body, env);
  try {
    await client.connectAndLogin();
    const selCmd = markSeen ? "SELECT" : "EXAMINE";
    const sel = await client.command(`${selCmd} ${imapQuoteAscii(folder)}`);
    if (!sel.ok) throw new Error(`Cartella '${folder}' non trovata: ${sel.tagLine}`);

    const bodyItem = markSeen ? "BODY[]" : "BODY.PEEK[]";
    const res = await client.command(`UID FETCH ${uid} (UID FLAGS RFC822.SIZE ${bodyItem})`);
    if (!res.ok) throw new Error(`UID FETCH messaggio ${uid} fallito: ${res.tagLine}`);

    const blk = selectFetchBlockWithLiteral(res.fetchBlocks, uid);
    if (!blk) {
      throw new Error(`Messaggio UID ${uid} non trovato nella cartella '${folder}'.`);
    }

    let raw = blk.literals[0];
    for (const l of blk.literals) {
      if (l.length > raw.length) raw = l;
    }

    return {
      ok: true,
      folder,
      uid,
      flags: parseFlagsFromMeta(blk.meta),
      size: raw.length,
      raw_eml_base64: bytesToBase64(raw),
    };
  } finally {
    await client.close();
  }
}

async function handleImapAppend(body, env) {
  const folder = sanitizeImapFolder(body.folder || "Drafts");
  const flagsInput = body.flags !== undefined ? body.flags : "\\Draft \\Seen";
  const flagsTokens = sanitizeImapFlags(flagsInput);
  const rawBytes = base64ToBytes(body.raw_eml_base64 || "");
  if (rawBytes.length === 0) {
    throw new BridgeValidationError("Parametro 'raw_eml_base64' vuoto.", 400);
  }

  const client = new ImapClient(body, env);
  try {
    await client.connectAndLogin();
    const res = await client.append(folder, flagsTokens, rawBytes);
    return {
      ok: true,
      folder,
      flags: flagsTokens.join(" "),
      server_response: res.tagLine,
    };
  } finally {
    await client.close();
  }
}

async function handleImapStoreFlags(body, env) {
  const folder = sanitizeImapFolder(body.folder || "INBOX");
  const uid = sanitizeUid(body.uid);
  const mode = String(body.mode || "+FLAGS").trim().toUpperCase();
  if (!ALLOWED_STORE_MODES.has(mode)) {
    throw new BridgeValidationError(
      `Modalità STORE non valida: '${mode}' (ammesse: +FLAGS, -FLAGS, FLAGS).`,
      400
    );
  }
  const flagsTokens = sanitizeImapFlags(body.flags ?? []);
  if (flagsTokens.length === 0 && mode !== "FLAGS") {
    throw new BridgeValidationError("Parametro 'flags' obbligatorio per +FLAGS/-FLAGS.", 400);
  }

  const client = new ImapClient(body, env);
  try {
    await client.connectAndLogin();
    const sel = await client.command(`SELECT ${imapQuoteAscii(folder)}`);
    if (!sel.ok) throw new Error(`Cartella '${folder}' non trovata: ${sel.tagLine}`);

    const res = await client.command(`UID STORE ${uid} ${mode} (${flagsTokens.join(" ")})`);
    if (!res.ok) throw new Error(`UID STORE fallito per UID ${uid}: ${res.tagLine}`);

    return {
      ok: true,
      folder,
      uid,
      mode,
      flags: flagsTokens,
    };
  } finally {
    await client.close();
  }
}

async function handleImapDelete(body, env) {
  const folder = sanitizeImapFolder(body.folder || "INBOX");
  const uid = sanitizeUid(body.uid);
  const targetFolder = body.target_folder ? sanitizeImapFolder(body.target_folder) : null;

  const client = new ImapClient(body, env);
  try {
    await client.connectAndLogin();
    const sel = await client.command(`SELECT ${imapQuoteAscii(folder)}`);
    if (!sel.ok) throw new Error(`Cartella '${folder}' non trovata: ${sel.tagLine}`);

    if (targetFolder) {
      const moveRes = await client.command(`UID MOVE ${uid} ${imapQuoteAscii(targetFolder)}`);
      if (moveRes.ok) {
        return { ok: true, folder, uid, target_folder: targetFolder, method: "UID MOVE" };
      }

      // Fallback RFC 3501: UID COPY + \Deleted + EXPUNGE
      const copyRes = await client.command(`UID COPY ${uid} ${imapQuoteAscii(targetFolder)}`);
      if (!copyRes.ok) {
        throw new Error(`UID MOVE/COPY verso '${targetFolder}' fallito: ${copyRes.tagLine}`);
      }
      const delRes = await client.command(`UID STORE ${uid} +FLAGS (\\Deleted)`);
      if (!delRes.ok) throw new Error(`Marcatura \\Deleted fallita: ${delRes.tagLine}`);
      const expRes = await client.command(`UID EXPUNGE ${uid}`);
      if (!expRes.ok) {
        const fbExp = await client.command("EXPUNGE");
        if (!fbExp.ok) throw new Error(`EXPUNGE fallito: ${fbExp.tagLine}`);
      }
      return { ok: true, folder, uid, target_folder: targetFolder, method: "UID COPY+EXPUNGE" };
    }

    const storeRes = await client.command(`UID STORE ${uid} +FLAGS (\\Deleted)`);
    if (!storeRes.ok) throw new Error(`Marcatura \\Deleted fallita: ${storeRes.tagLine}`);

    const uidExpRes = await client.command(`UID EXPUNGE ${uid}`);
    if (uidExpRes.ok) {
      return { ok: true, folder, uid, deleted: true, method: "UID EXPUNGE" };
    }
    const expRes = await client.command("EXPUNGE");
    if (!expRes.ok) throw new Error(`EXPUNGE fallito: ${expRes.tagLine}`);
    return { ok: true, folder, uid, deleted: true, method: "EXPUNGE" };
  } finally {
    await client.close();
  }
}

/* ============================================================================
 * CLIENT SMTP SU cloudflare:sockets (465 SSL / 587 STARTTLS)
 * ========================================================================== */

async function readSmtpReply(stream) {
  const lines = [];
  let code = 0;
  while (true) {
    const line = await stream.readLineText();
    lines.push(line);
    const m = line.match(/^(\d{3})([ -])/);
    if (m) {
      code = parseInt(m[1], 10);
      if (m[2] === " ") {
        return { code, lines, text: lines.join("\n") };
      }
    } else if (lines.length > 50) {
      return { code, lines, text: lines.join("\n") };
    }
  }
}

async function handleSmtpSend(body, env) {
  const { host, port } = validateHostAndPort(
    body.smtp_host,
    body.smtp_port ?? 465,
    "smtp",
    env?.ALLOWED_HOSTS
  );
  const ssl = body.smtp_ssl !== false;
  const user = body.username || body.from_email;
  const pass = body.password;
  const fromEmail = sanitizeSmtpAddress(body.from_email);

  if (!Array.isArray(body.recipients) || body.recipients.length === 0) {
    throw new BridgeValidationError("Parametro 'recipients' (array non vuoto) obbligatorio.", 400);
  }
  const recipients = body.recipients.map((r) => sanitizeSmtpAddress(r));

  const rawBytes = base64ToBytes(body.raw_eml_base64 || "");
  if (!user || !pass || rawBytes.length === 0) {
    throw new BridgeValidationError(
      "Parametri SMTP incompleti (username, password, raw_eml_base64).",
      400
    );
  }

  const saveSentFolder = body.save_sent_folder
    ? sanitizeImapFolder(body.save_sent_folder)
    : null;

  const ehloDomain =
    (fromEmail.split("@")[1] || "mail-bridge.example").replace(/[^a-zA-Z0-9.-]/g, "") ||
    "mail-bridge.example";
  const mode = ssl ? "on" : "starttls";

  let socket = connect({ hostname: host, port }, { secureTransport: mode });
  await withTimeout(socket.opened, DEFAULT_TIMEOUT_MS, `apertura SMTP ${host}:${port}`);

  let stream = new ByteStream(socket.readable);
  let writer = socket.writable.getWriter();

  const sendLine = async (s) => {
    await withTimeout(writer.write(utf8Enc.encode(s + "\r\n")), DEFAULT_TIMEOUT_MS, "scrittura SMTP");
  };

  let sentText = "";

  try {
    const g = await readSmtpReply(stream);
    if (g.code !== 220) throw new Error(`Greeting SMTP fallito (${g.code}): ${g.text}`);

    await sendLine(`EHLO ${ehloDomain}`);
    let ehlo = await readSmtpReply(stream);
    if (ehlo.code !== 250) throw new Error(`EHLO fallito (${ehlo.code}): ${ehlo.text}`);

    if (!ssl) {
      const supportsStartTls = ehlo.lines.some((l) => /\bSTARTTLS\b/i.test(l));
      if (!supportsStartTls) {
        throw new Error("Il server SMTP non pubblicizza la capability STARTTLS.");
      }
      await sendLine("STARTTLS");
      const st = await readSmtpReply(stream);
      if (st.code !== 220) throw new Error(`STARTTLS SMTP fallito (${st.code}): ${st.text}`);
      stream.release();
      writer.releaseLock();
      socket = socket.startTls();
      stream = new ByteStream(socket.readable);
      writer = socket.writable.getWriter();

      await sendLine(`EHLO ${ehloDomain}`);
      ehlo = await readSmtpReply(stream);
      if (ehlo.code !== 250) throw new Error(`EHLO post-STARTTLS fallito (${ehlo.code}): ${ehlo.text}`);
    }

    // AUTH PLAIN con fallback automatico su AUTH LOGIN per codici 502/504/535
    const authLine = ehlo.lines.find((l) => /\bAUTH\b/i.test(l)) || "";
    const supportsPlain = /\bPLAIN\b/i.test(authLine);

    let authed = false;
    if (supportsPlain) {
      const plainBytes = concatBytes(
        new Uint8Array([0]),
        utf8Enc.encode(user),
        new Uint8Array([0]),
        utf8Enc.encode(pass)
      );
      await sendLine(`AUTH PLAIN ${bytesToBase64(plainBytes)}`);
      const aRes = await readSmtpReply(stream);
      if (aRes.code === 235) {
        authed = true;
      } else if (aRes.code !== 502 && aRes.code !== 504 && aRes.code !== 535) {
        throw new Error(`AUTH PLAIN rifiutata (${aRes.code}): ${aRes.text}`);
      }
    }

    if (!authed) {
      await sendLine("AUTH LOGIN");
      const uPrompt = await readSmtpReply(stream);
      if (uPrompt.code !== 334) throw new Error(`AUTH LOGIN rifiutata (${uPrompt.code}): ${uPrompt.text}`);
      await sendLine(bytesToBase64(utf8Enc.encode(user)));
      const pPrompt = await readSmtpReply(stream);
      if (pPrompt.code !== 334) {
        throw new Error(`AUTH LOGIN user rifiutato (${pPrompt.code}): ${pPrompt.text}`);
      }
      await sendLine(bytesToBase64(utf8Enc.encode(pass)));
      const aRes = await readSmtpReply(stream);
      if (aRes.code !== 235) throw new Error(`Autenticazione SMTP fallita (${aRes.code}): ${aRes.text}`);
    }

    await sendLine(`MAIL FROM:<${fromEmail}>`);
    const mf = await readSmtpReply(stream);
    if (mf.code !== 250) throw new Error(`MAIL FROM rifiutato (${mf.code}): ${mf.text}`);

    for (const rcpt of recipients) {
      await sendLine(`RCPT TO:<${rcpt}>`);
      const rt = await readSmtpReply(stream);
      if (rt.code !== 250 && rt.code !== 251) {
        throw new Error(`RCPT TO <${rcpt}> rifiutato (${rt.code}): ${rt.text}`);
      }
    }

    await sendLine("DATA");
    const dt = await readSmtpReply(stream);
    if (dt.code !== 354) throw new Error(`DATA rifiutato (${dt.code}): ${dt.text}`);

    const stuffed = dotStuffAndTerminateSmtp(rawBytes);
    await withTimeout(writer.write(stuffed), DEFAULT_TIMEOUT_MS * 2, "invio corpo email SMTP");
    const sent = await readSmtpReply(stream);
    if (sent.code !== 250) throw new Error(`Invio email fallito (${sent.code}): ${sent.text}`);
    sentText = sent.text;

    try {
      await sendLine("QUIT");
    } catch {}
  } finally {
    // Chiude SEMPRE il socket SMTP prima dell'eventuale APPEND IMAP
    try {
      await stream.cancel();
    } catch {}
    try {
      writer.releaseLock();
    } catch {}
    try {
      await socket.close();
    } catch {}
  }

  let savedSent = null;
  if (saveSentFolder) {
    const imapClient = new ImapClient(body, env, {
      user: body.imap_username || user,
      pass: body.imap_password || pass,
    });
    try {
      await imapClient.connectAndLogin();
      const appRes = await imapClient.append(saveSentFolder, ["\\Seen"], rawBytes);
      savedSent = { ok: true, folder: saveSentFolder, server_response: appRes.tagLine };
    } catch (e) {
      savedSent = {
        ok: false,
        folder: saveSentFolder,
        error: sanitizeErrorMessage(e, [env?.BRIDGE_SECRET, pass, body.imap_password].filter(Boolean)),
      };
    } finally {
      await imapClient.close();
    }
  }

  return {
    ok: true,
    smtp_response: sentText,
    recipients_count: recipients.length,
    saved_to_sent: savedSent,
  };
}

export class BridgeStateDO {
  constructor(state, env) {
    this.state = state;
    this.env = env;
    this.core = new BridgeStateSqlCore(state.storage.sql);
  }

  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === "/__mail_exec") {
      let action = "";
      let body = null;
      try {
        const payload = await request.json();
        action = payload?.action;
        body = payload?.body;
      } catch {
        return jsonResponse(
          { ok: false, error: "Body JSON non valido per __mail_exec." },
          400,
          { "X-Bridge-Egress": "eu-do" }
        );
      }
      const smtpEnabled = String(this.env.ALLOW_SMTP_SEND ?? "true").toLowerCase() !== "false";
      const secretsToRedact = [
        this.env.BRIDGE_SECRET,
        body?.password,
        body?.imap_password,
      ].filter(Boolean);
      try {
        const result = await executeMailAction(action, body, this.env, smtpEnabled);
        return jsonResponse(result.data, result.status, { "X-Bridge-Egress": "eu-do" });
      } catch (err) {
        const status =
          err instanceof BridgeValidationError && err.statusCode ? err.statusCode : 502;
        return jsonResponse(
          { ok: false, error: sanitizeErrorMessage(err, secretsToRedact), action },
          status,
          { "X-Bridge-Egress": "eu-do" }
        );
      }
    }
    return this.core.handleFetch(request);
  }
}
