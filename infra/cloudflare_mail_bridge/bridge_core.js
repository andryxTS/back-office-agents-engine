/**
 * bridge_core.js — Pure ESM core utilities for Cloudflare Mail Bridge v2.1.0
 * Zero dependencies on `cloudflare:sockets` so it is 100% testable in Node.js.
 */

export const DEFAULT_TIMEOUT_MS = 20000;

export const ALLOWED_PORTS = Object.freeze({
  imap: new Set([993, 143]),
  smtp: new Set([465, 587]),
});

const utf8Enc = new TextEncoder();
const utf8Dec = new TextDecoder("utf-8", { fatal: false });
const latin1Dec = new TextDecoder("latin1");

export class BridgeValidationError extends Error {
  constructor(message, statusCode = 400) {
    super(message);
    this.name = "BridgeValidationError";
    this.statusCode = statusCode;
  }
}

/* ============================================================================
 * AUTH & BYTES UTILITIES
 * ========================================================================== */

export async function timingSafeEqualSha256(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const ha = new Uint8Array(await crypto.subtle.digest("SHA-256", utf8Enc.encode(a)));
  const hb = new Uint8Array(await crypto.subtle.digest("SHA-256", utf8Enc.encode(b)));
  let diff = 0;
  for (let i = 0; i < ha.length; i++) diff |= ha[i] ^ hb[i];
  return diff === 0;
}

export function bytesToBase64(bytes) {
  if (!bytes || bytes.length === 0) return "";
  const CHUNK = 3072; // multiple of 3 -> no intermediate '=' padding
  const parts = [];
  for (let i = 0; i < bytes.length; i += CHUNK) {
    const sub = bytes.subarray(i, Math.min(i + CHUNK, bytes.length));
    parts.push(btoa(String.fromCharCode.apply(null, sub)));
  }
  return parts.join("");
}

export function base64ToBytes(b64) {
  if (!b64 || typeof b64 !== "string") return new Uint8Array(0);
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export function concatBytes(...arrays) {
  let total = 0;
  for (const a of arrays) total += a.length;
  const out = new Uint8Array(total);
  let pos = 0;
  for (const a of arrays) {
    out.set(a, pos);
    pos += a.length;
  }
  return out;
}

export function withTimeout(promise, ms, label, onTimeout) {
  let timer;
  const timeoutPromise = new Promise((_, reject) => {
    timer = setTimeout(() => {
      reject(new Error(`Timeout (${ms}ms): ${label}`));
      try {
        if (typeof onTimeout === "function") onTimeout();
      } catch {}
    }, ms);
  });
  return Promise.race([promise, timeoutPromise]).finally(() => clearTimeout(timer));
}

/* ============================================================================
 * ANTI-SSRF & INPUT SANITIZATION
 * ========================================================================== */

const IPV4_RE = /^(?:\d{1,3}\.){3}\d{1,3}$/;
const NUMERIC_OR_HEX_IP_RE = /^(?:0x[0-9a-f]+|\d+)$/i;
const FQDN_RE =
  /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;
const TLD_RE = /^(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$/;

function isBlockedHost(host) {
  if (!host || host.length > 253) return true;
  if (/[\r\n\0\s]/.test(host)) return true;
  // IPv6 literals or brackets
  if (host.includes(":") || host.includes("[") || host.includes("]")) return true;
  // IPv4 literals or integer/hex IP forms
  if (IPV4_RE.test(host) || NUMERIC_OR_HEX_IP_RE.test(host)) return true;
  // Local/internal domains
  if (
    host === "localhost" ||
    host.endsWith(".localhost") ||
    host.endsWith(".local") ||
    host.endsWith(".internal")
  ) {
    return true;
  }
  if (!FQDN_RE.test(host)) return true;
  const tld = host.slice(host.lastIndexOf(".") + 1);
  if (!TLD_RE.test(tld)) return true;
  return false;
}

function matchesAllowedHostPattern(host, pattern) {
  const p = pattern.trim().toLowerCase();
  if (!p) return false;
  if (p.startsWith("*.")) {
    const suffix = p.slice(1); // ".domain.tld"
    return host.length > suffix.length && host.endsWith(suffix);
  }
  return host === p;
}

/**
 * Validates target host & port against fixed protocol allowlist, anti-SSRF rules,
 * and optional CSV `ALLOWED_HOSTS` environment variable.
 */
export function validateHostAndPort(host, port, protocol, allowedHostsEnv = "") {
  const proto = String(protocol || "").toLowerCase();
  const allowedPorts = ALLOWED_PORTS[proto];
  if (!allowedPorts) {
    throw new BridgeValidationError(`Protocollo non supportato: ${proto}`, 400);
  }

  const portNum = Number(port);
  if (!Number.isInteger(portNum) || !allowedPorts.has(portNum)) {
    throw new BridgeValidationError(
      `Porta ${proto.toUpperCase()} non consentita: ${String(port)} (ammesse: ${[...allowedPorts].join(", ")})`,
      403
    );
  }

  if (typeof host !== "string" || host.trim().length === 0) {
    throw new BridgeValidationError(`Host ${proto.toUpperCase()} obbligatorio.`, 400);
  }
  if (/[\r\n\0\s]/.test(host)) {
    throw new BridgeValidationError(`Host ${proto.toUpperCase()} contiene caratteri non validi.`, 400);
  }

  const normalizedHost = host.toLowerCase();
  if (isBlockedHost(normalizedHost)) {
    throw new BridgeValidationError(
      `Host ${proto.toUpperCase()} bloccato dalle policy anti-SSRF: '${normalizedHost}'.`,
      403
    );
  }

  const allowCsv = typeof allowedHostsEnv === "string" ? allowedHostsEnv.trim() : "";
  if (allowCsv.length > 0) {
    const rules = allowCsv
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (rules.length > 0 && !rules.some((rule) => matchesAllowedHostPattern(normalizedHost, rule))) {
      throw new BridgeValidationError(
        `Host '${normalizedHost}' non autorizzato in ALLOWED_HOSTS.`,
        403
      );
    }
  }

  return { host: normalizedHost, port: portNum };
}

export function assertSafeHeaderValue(val, label = "valore") {
  if (typeof val !== "string") {
    throw new BridgeValidationError(`Parametro '${label}' deve essere una stringa.`, 400);
  }
  if (/[\r\n\0]/.test(val)) {
    throw new BridgeValidationError(
      `Parametro '${label}' contiene caratteri di controllo vietati (CR/LF/NUL).`,
      400
    );
  }
  return val;
}

export function sanitizeImapFolder(folder) {
  assertSafeHeaderValue(folder, "folder");
  const trimmed = folder.trim();
  if (!trimmed || trimmed.length > 512) {
    throw new BridgeValidationError("Nome cartella IMAP vuoto o troppo lungo.", 400);
  }
  return trimmed;
}

export function sanitizeImapQuery(query) {
  assertSafeHeaderValue(query, "query");
  const trimmed = query.trim();
  if (!trimmed || trimmed.length > 2048) {
    throw new BridgeValidationError("Query IMAP vuota o troppo lunga.", 400);
  }
  return trimmed;
}

const IMAP_FLAG_TOKEN_RE = /^(?:\\[A-Za-z][A-Za-z0-9_-]*|\$?[A-Za-z0-9][A-Za-z0-9._-]*)$/;

export function sanitizeImapFlags(flags) {
  let tokens;
  if (Array.isArray(flags)) {
    tokens = [];
    for (const item of flags) {
      assertSafeHeaderValue(item, "flags");
      for (const tok of item.trim().split(/\s+/)) {
        if (tok) tokens.push(tok);
      }
    }
  } else if (typeof flags === "string") {
    assertSafeHeaderValue(flags, "flags");
    tokens = flags.trim() ? flags.trim().split(/\s+/) : [];
  } else {
    throw new BridgeValidationError("Parametro 'flags' deve essere stringa o array.", 400);
  }

  for (const tok of tokens) {
    if (!IMAP_FLAG_TOKEN_RE.test(tok)) {
      throw new BridgeValidationError(`Flag IMAP non valido: '${tok}'.`, 400);
    }
  }
  return tokens;
}

const SMTP_ADDR_RE = /^[^\s@<>"\\,;:]+@[^\s@<>"\\,;:]+\.[^\s@<>"\\,;:]+$/;

export function sanitizeSmtpAddress(addr) {
  assertSafeHeaderValue(addr, "email");
  const trimmed = addr.trim();
  if (!trimmed || trimmed.length > 320 || /[\x00-\x1f\x7f<> ]/.test(trimmed) || !SMTP_ADDR_RE.test(trimmed)) {
    throw new BridgeValidationError(`Indirizzo email SMTP non valido: '${trimmed.slice(0, 64)}'.`, 400);
  }
  return trimmed;
}

const IMAP_SECTION_RE = /^[0-9]+(\.[0-9]+)*(\.(MIME|HEADER|TEXT))?$/;

export function sanitizeImapSection(section) {
  assertSafeHeaderValue(section, "section");
  const trimmed = section.trim();
  if (!IMAP_SECTION_RE.test(trimmed)) {
    throw new BridgeValidationError(`Sezione IMAP non valida: '${trimmed.slice(0, 64)}'.`, 400);
  }
  return trimmed;
}

export function sanitizeUid(uid) {
  if (typeof uid === "number") {
    if (Number.isInteger(uid) && uid > 0) return uid;
    throw new BridgeValidationError("Parametro 'uid' deve essere un intero positivo.", 400);
  }
  if (typeof uid === "string") {
    const trimmed = uid.trim();
    if (/^\d+$/.test(trimmed)) {
      const n = Number(trimmed);
      if (Number.isSafeInteger(n) && n > 0) return n;
    }
  }
  throw new BridgeValidationError("Parametro 'uid' deve essere un intero positivo.", 400);
}

export function sanitizeErrorMessage(err, secrets = []) {
  let msg = err instanceof Error ? err.message : String(err ?? "Errore sconosciuto");
  msg = msg.replace(/[\r\n\0]+/g, " ").replace(/\s+/g, " ").trim();
  for (const s of secrets) {
    if (typeof s === "string" && s.length >= 3) {
      msg = msg.split(s).join("[REDACTED]");
    }
  }
  msg = msg.replace(/\b(AUTH\s+PLAIN\s+)[A-Za-z0-9+/=]+/gi, "$1[REDACTED]");
  msg = msg.replace(/\b(LOGIN\s+\S+\s+)\S+/gi, "$1[REDACTED]");
  if (msg.length > 300) {
    msg = msg.slice(0, 297) + "...";
  }
  return msg || "Errore sconosciuto";
}

/* ============================================================================
 * SMTP DOT-STUFFING O(N) SU Uint8Array (2 PASSATE, ZERO Array.push)
 * ========================================================================== */

/**
 * RFC 5321 4.5.2 dot-stuffing on pure Uint8Array (2-pass, single allocation).
 * Handles both `\r\n.` and bare `\n.` and guarantees `\r\n.\r\n` termination.
 */
export function dotStuffAndTerminateSmtp(bytes) {
  if (!(bytes instanceof Uint8Array)) {
    throw new TypeError("dotStuffAndTerminateSmtp richiede un Uint8Array.");
  }
  const len = bytes.length;
  let extraDots = 0;

  for (let i = 0; i < len; i++) {
    if (bytes[i] === 0x2e && (i === 0 || bytes[i - 1] === 0x0a)) {
      extraDots += 1;
    }
  }

  const endsWithCrlf = len >= 2 && bytes[len - 2] === 0x0d && bytes[len - 1] === 0x0a;
  const suffixLen = endsWithCrlf ? 3 : 5;
  const out = new Uint8Array(len + extraDots + suffixLen);

  let writePos = 0;
  if (extraDots === 0) {
    if (len > 0) {
      out.set(bytes, 0);
      writePos = len;
    }
  } else {
    let sliceStart = 0;
    for (let i = 0; i < len; i++) {
      if (bytes[i] === 0x2e && (i === 0 || bytes[i - 1] === 0x0a)) {
        if (i > sliceStart) {
          out.set(bytes.subarray(sliceStart, i), writePos);
          writePos += i - sliceStart;
        }
        out[writePos++] = 0x2e; // stuffed dot
        sliceStart = i;
      }
    }
    if (sliceStart < len) {
      out.set(bytes.subarray(sliceStart, len), writePos);
      writePos += len - sliceStart;
    }
  }

  if (!endsWithCrlf) {
    out[writePos++] = 0x0d;
    out[writePos++] = 0x0a;
  }
  out[writePos++] = 0x2e;
  out[writePos++] = 0x0d;
  out[writePos++] = 0x0a;

  return out;
}

/* ============================================================================
 * O(N) CHUNK-QUEUE BYTESTREAM (ZERO O(N^2) RE-COPYING)
 * ========================================================================== */

export class ByteStream {
  constructor(readable, timeoutMs = DEFAULT_TIMEOUT_MS) {
    this.reader = readable.getReader();
    this.chunks = [];
    this.headIdx = 0;
    this.headOffset = 0;
    this.timeoutMs = timeoutMs;
    this._closed = false;
  }

  async _readNextChunk(label) {
    const { value, done } = await withTimeout(
      this.reader.read(),
      this.timeoutMs,
      label,
      () => {
        this._closed = true;
        try {
          this.reader.cancel().catch(() => {});
        } catch {}
      }
    );
    if (done) return null;
    return value && value.length > 0 ? value : new Uint8Array(0);
  }

  _compactIfNeeded() {
    if (this.headIdx > 0 && (this.headIdx >= 32 || this.headIdx >= this.chunks.length)) {
      this.chunks = this.chunks.slice(this.headIdx);
      this.headIdx = 0;
    }
  }

  async readLineBytes() {
    let scanChunkIdx = this.headIdx;
    let scanPos = this.headOffset;

    while (true) {
      while (scanChunkIdx < this.chunks.length) {
        const chunk = this.chunks[scanChunkIdx];
        for (let i = scanPos; i < chunk.length; i++) {
          if (chunk[i] === 0x0a) {
            return this._extractLine(scanChunkIdx, i);
          }
        }
        scanChunkIdx += 1;
        scanPos = 0;
      }

      const next = await this._readNextChunk("lettura riga socket");
      if (next === null) {
        throw new Error("Connessione chiusa dal server remoto (EOF durante lettura riga)");
      }
      if (next.length > 0) {
        this.chunks.push(next);
      }
    }
  }

  _extractLine(endChunkIdx, lfIndex) {
    // Fast path: line within single head chunk
    if (endChunkIdx === this.headIdx) {
      const chunk = this.chunks[this.headIdx];
      let end = lfIndex;
      if (end > this.headOffset && chunk[end - 1] === 0x0d) end -= 1;
      const line = chunk.slice(this.headOffset, end);
      this.headOffset = lfIndex + 1;
      if (this.headOffset >= chunk.length) {
        this.headIdx += 1;
        this.headOffset = 0;
        this._compactIfNeeded();
      }
      return line;
    }

    // Multi-chunk path: compute total length once and copy in one allocation
    let total = this.chunks[this.headIdx].length - this.headOffset;
    for (let c = this.headIdx + 1; c < endChunkIdx; c++) {
      total += this.chunks[c].length;
    }
    total += lfIndex;

    const merged = new Uint8Array(total);
    let pos = 0;

    const first = this.chunks[this.headIdx].subarray(this.headOffset);
    merged.set(first, pos);
    pos += first.length;

    for (let c = this.headIdx + 1; c < endChunkIdx; c++) {
      merged.set(this.chunks[c], pos);
      pos += this.chunks[c].length;
    }

    if (lfIndex > 0) {
      merged.set(this.chunks[endChunkIdx].subarray(0, lfIndex), pos);
    }

    // Advance cursor past LF
    this.headIdx = endChunkIdx;
    this.headOffset = lfIndex + 1;
    if (this.headOffset >= this.chunks[endChunkIdx].length) {
      this.headIdx += 1;
      this.headOffset = 0;
    }
    this._compactIfNeeded();

    // Strip trailing CR (even across chunk boundaries)
    if (merged.length > 0 && merged[merged.length - 1] === 0x0d) {
      return merged.subarray(0, merged.length - 1);
    }
    return merged;
  }

  async readLineText() {
    const b = await this.readLineBytes();
    return latin1Dec.decode(b);
  }

  async readExact(n) {
    if (n <= 0) return new Uint8Array(0);
    const out = new Uint8Array(n);
    let pos = 0;

    // Drain buffered chunks first
    while (pos < n && this.headIdx < this.chunks.length) {
      const chunk = this.chunks[this.headIdx];
      const avail = chunk.length - this.headOffset;
      const take = Math.min(avail, n - pos);
      out.set(chunk.subarray(this.headOffset, this.headOffset + take), pos);
      pos += take;
      this.headOffset += take;
      if (this.headOffset >= chunk.length) {
        this.headIdx += 1;
        this.headOffset = 0;
      }
    }
    this._compactIfNeeded();

    // Read remaining directly from underlying stream
    while (pos < n) {
      const next = await this._readNextChunk("lettura blocco binario");
      if (next === null) {
        throw new Error(`EOF inatteso durante lettura literal (${pos}/${n} bytes)`);
      }
      if (next.length === 0) continue;
      const take = Math.min(next.length, n - pos);
      out.set(next.subarray(0, take), pos);
      pos += take;
      if (take < next.length) {
        this.chunks.push(next);
        this.headIdx = this.chunks.length - 1;
        this.headOffset = take;
      }
    }
    return out;
  }

  release() {
    try {
      this.reader.releaseLock();
    } catch {}
  }

  async cancel() {
    this._closed = true;
    try {
      await this.reader.cancel();
    } catch {}
    this.release();
  }
}

/* ============================================================================
 * IMAP BODYSTRUCTURE S-EXPRESSION PARSER (RFC 3501)
 * ========================================================================== */

function decodeRfc2231Value(raw) {
  if (typeof raw !== "string") return raw;
  const m = raw.match(/^[^']*'[^']*'(.*)$/);
  if (!m) return raw;
  try {
    return decodeURIComponent(m[1]);
  } catch {
    return m[1];
  }
}

function tokenizeBodyStructure(str) {
  const tokens = [];
  let i = 0;
  const len = str.length;

  while (i < len) {
    const ch = str[i];
    if (ch === " " || ch === "\t" || ch === "\r" || ch === "\n") {
      i += 1;
      continue;
    }
    if (ch === "(" || ch === ")") {
      tokens.push({ type: ch });
      i += 1;
      continue;
    }
    if (ch === '"') {
      let s = "";
      i += 1;
      while (i < len) {
        if (str[i] === "\\" && i + 1 < len) {
          s += str[i + 1];
          i += 2;
        } else if (str[i] === '"') {
          i += 1;
          break;
        } else {
          s += str[i];
          i += 1;
        }
      }
      tokens.push({ type: "string", value: s });
      continue;
    }
    if (ch === "{") {
      const close = str.indexOf("}", i + 1);
      if (close !== -1) {
        const litLen = parseInt(str.slice(i + 1, close), 10);
        if (!Number.isNaN(litLen)) {
          let dataStart = close + 1;
          if (str[dataStart] === "\r") dataStart += 1;
          if (str[dataStart] === "\n") dataStart += 1;
          const val = str.slice(dataStart, dataStart + litLen);
          tokens.push({ type: "string", value: val });
          i = dataStart + litLen;
          continue;
        }
      }
    }

    // Atom / number / NIL
    let start = i;
    while (
      i < len &&
      str[i] !== " " &&
      str[i] !== "\t" &&
      str[i] !== "\r" &&
      str[i] !== "\n" &&
      str[i] !== "(" &&
      str[i] !== ")"
    ) {
      i += 1;
    }
    const atom = str.slice(start, i);
    if (atom.toUpperCase() === "NIL") {
      tokens.push({ type: "nil", value: null });
    } else if (/^\d+$/.test(atom)) {
      tokens.push({ type: "number", value: parseInt(atom, 10) });
    } else {
      tokens.push({ type: "string", value: atom });
    }
  }
  return tokens;
}

function parseSexp(tokens) {
  let idx = 0;

  function parseValue() {
    if (idx >= tokens.length) return null;
    const tok = tokens[idx++];
    if (tok.type === "(") {
      const list = [];
      while (idx < tokens.length && tokens[idx].type !== ")") {
        list.push(parseValue());
      }
      if (idx < tokens.length && tokens[idx].type === ")") idx += 1;
      return list;
    }
    return tok.value;
  }

  return parseValue();
}

function parseKvList(list) {
  const map = {};
  if (!Array.isArray(list)) return map;
  for (let i = 0; i + 1 < list.length; i += 2) {
    if (typeof list[i] === "string" && list[i + 1] != null) {
      map[list[i].toLowerCase()] = String(list[i + 1]);
    }
  }
  return map;
}

function extractBodyStructureSlice(rawStr) {
  if (typeof rawStr !== "string") return "";
  const trimmed = rawStr.trim();
  if (trimmed.startsWith("(")) return trimmed;
  const m = trimmed.match(/\bBODYSTRUCTURE\s*(\()/i);
  if (!m) return trimmed;
  const start = m.index + m[0].length - 1;
  // Find matching closing paren ignoring quoted strings
  let depth = 0;
  let inQuote = false;
  for (let i = start; i < trimmed.length; i++) {
    const ch = trimmed[i];
    if (inQuote) {
      if (ch === "\\" && i + 1 < trimmed.length) i += 1;
      else if (ch === '"') inQuote = false;
    } else if (ch === '"') {
      inQuote = true;
    } else if (ch === "(") {
      depth += 1;
    } else if (ch === ")") {
      depth -= 1;
      if (depth === 0) return trimmed.slice(start, i + 1);
    }
  }
  return trimmed.slice(start);
}

/**
 * Parses an IMAP BODYSTRUCTURE S-expression into a flat ordered list of leaf parts
 * plus attachment summary metadata.
 */
export function parseBodyStructure(rawStr) {
  const slice = extractBodyStructureSlice(rawStr);
  if (!slice || !slice.startsWith("(")) {
    return { parts: [], has_attachments: false, total_attachment_bytes: 0 };
  }

  const tokens = tokenizeBodyStructure(slice);
  const root = parseSexp(tokens);
  if (!Array.isArray(root)) {
    return { parts: [], has_attachments: false, total_attachment_bytes: 0 };
  }

  const parts = [];

  function walk(node, prefix) {
    if (!Array.isArray(node) || node.length === 0) return;

    // Multipart: starts with one or more nested arrays followed by subtype string
    if (Array.isArray(node[0])) {
      let childNum = 0;
      for (const item of node) {
        if (Array.isArray(item)) {
          childNum += 1;
          const childId = prefix ? `${prefix}.${childNum}` : String(childNum);
          walk(item, childId);
        } else {
          // Reached multipart subtype string -> remaining elements are multipart params/ext
          break;
        }
      }
      return;
    }

    // Single leaf part (basic / text / message/rfc822)
    const partId = prefix || "1";
    const type = typeof node[0] === "string" ? node[0].toLowerCase() : "application";
    const subtype = typeof node[1] === "string" ? node[1].toLowerCase() : "octet-stream";
    const mimeType = `${type}/${subtype}`;
    const bodyParams = parseKvList(node[2]);
    const encoding = typeof node[5] === "string" ? node[5].toLowerCase() : null;
    const size = typeof node[6] === "number" ? node[6] : 0;

    // RFC 3501 disposition field index by body type
    let dispIdx = 8;
    if (type === "text") {
      dispIdx = 9;
    } else if (type === "message" && subtype === "rfc822") {
      dispIdx = 11;
    }

    let disposition = null;
    let dispParams = {};
    const dispNode = node[dispIdx];
    if (Array.isArray(dispNode) && typeof dispNode[0] === "string") {
      disposition = dispNode[0].toLowerCase();
      dispParams = parseKvList(dispNode[1]);
    }

    let filename =
      dispParams["filename"] ||
      (dispParams["filename*"] ? decodeRfc2231Value(dispParams["filename*"]) : null) ||
      bodyParams["name"] ||
      (bodyParams["name*"] ? decodeRfc2231Value(bodyParams["name*"]) : null) ||
      null;

    const charset = bodyParams["charset"] || null;
    const isAttachment =
      disposition === "attachment" || (Boolean(filename) && disposition !== "inline");

    parts.push({
      part_id: partId,
      mime_type: mimeType,
      subtype,
      filename,
      disposition,
      encoding,
      charset,
      size,
      is_attachment: isAttachment,
    });
  }

  walk(root, "");

  let hasAttachments = false;
  let totalAttachmentBytes = 0;
  for (const p of parts) {
    if (p.is_attachment) {
      hasAttachments = true;
      totalAttachmentBytes += p.size || 0;
    }
  }

  return {
    parts,
    has_attachments: hasAttachments,
    total_attachment_bytes: totalAttachmentBytes,
  };
}

/* ============================================================================
 * DURABLE OBJECT SQLITE + RETROCOMPATIBLE STATE STORE ADAPTER
 * ========================================================================== */

const DO_PRUNE_INTERVAL_MS = 3600 * 1000;
const MIGRATION_DEFAULT_TTL_SEC = 7 * 24 * 3600;

function _doJsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8" },
  });
}

export class BridgeStateSqlCore {
  constructor(sql) {
    this.sql = sql;
    this._lastPruneMs = 0;
    this._initSchema();
  }

  _initSchema() {
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS kv_store (
        k TEXT PRIMARY KEY,
        v TEXT,
        expires_at_ms INTEGER,
        is_tombstone INTEGER NOT NULL DEFAULT 0
      );
    `);
  }

  _maybePrune(nowMs) {
    if (nowMs - this._lastPruneMs < DO_PRUNE_INTERVAL_MS) return;
    this._lastPruneMs = nowMs;
    this.sql.exec(
      "DELETE FROM kv_store WHERE is_tombstone = 0 AND expires_at_ms IS NOT NULL AND expires_at_ms <= ?",
      nowMs
    );
  }

  getRaw(key, nowMs = Date.now()) {
    const rows = this.sql
      .exec("SELECT v, expires_at_ms, is_tombstone FROM kv_store WHERE k = ?", key)
      .toArray();
    if (rows.length === 0) {
      return { state: "missing", value: null };
    }
    const row = rows[0];
    if (Number(row.is_tombstone) === 1) {
      return { state: "tombstone", value: null };
    }
    if (
      row.expires_at_ms !== null &&
      row.expires_at_ms !== undefined &&
      Number(row.expires_at_ms) <= nowMs
    ) {
      this.sql.exec(
        "UPDATE kv_store SET v = NULL, expires_at_ms = NULL, is_tombstone = 1 WHERE k = ?",
        key
      );
      return { state: "tombstone", value: null };
    }
    return { state: "found", value: row.v === null || row.v === undefined ? null : String(row.v) };
  }

  putRaw(key, value, expirationTtlSec = null, nowMs = Date.now()) {
    const ttlNum = Number(expirationTtlSec);
    const expiresAtMs =
      expirationTtlSec !== null &&
      expirationTtlSec !== undefined &&
      Number.isFinite(ttlNum) &&
      ttlNum > 0
        ? nowMs + Math.floor(ttlNum * 1000)
        : null;
    this.sql.exec(
      "INSERT OR REPLACE INTO kv_store (k, v, expires_at_ms, is_tombstone) VALUES (?, ?, ?, 0)",
      key,
      String(value),
      expiresAtMs
    );
    this._maybePrune(nowMs);
    return { ok: true };
  }

  deleteKey(key, markTombstone = false) {
    if (markTombstone) {
      this.sql.exec(
        "INSERT OR REPLACE INTO kv_store (k, v, expires_at_ms, is_tombstone) VALUES (?, NULL, NULL, 1)",
        key
      );
    } else {
      this.sql.exec("DELETE FROM kv_store WHERE k = ?", key);
    }
    return { ok: true };
  }

  seqNext(key, minFloor = 0, legacyValue = null) {
    const rows = this.sql
      .exec("SELECT v, is_tombstone FROM kv_store WHERE k = ?", key)
      .toArray();
    let curVal = 0;
    if (rows.length > 0 && Number(rows[0].is_tombstone) === 0) {
      const raw = rows[0].v;
      if (raw !== null && raw !== undefined && /^\d+$/.test(String(raw).trim())) {
        curVal = parseInt(String(raw).trim(), 10);
      }
    } else if (
      legacyValue !== null &&
      legacyValue !== undefined &&
      /^\d+$/.test(String(legacyValue).trim())
    ) {
      curVal = parseInt(String(legacyValue).trim(), 10);
    }
    const floorNum = Number.isFinite(Number(minFloor)) ? Math.max(0, Math.floor(Number(minFloor))) : 0;
    const nextVal = Math.max(curVal, floorNum) + 1;
    this.sql.exec(
      "INSERT OR REPLACE INTO kv_store (k, v, expires_at_ms, is_tombstone) VALUES (?, ?, NULL, 0)",
      key,
      String(nextVal)
    );
    return { ok: true, value: nextVal };
  }

  presenceHeartbeatLocalPc(key, payload = {}, nowMs = Date.now()) {
    const rawCur = this.getRaw(key, nowMs);
    const existing = rawCur.state === "found" ? _parseStoredValue(rawCur.value, "json") : null;
    const ttlSec = sanitizePresenceTtl(payload?.ttl_sec);
    const metaTtlSec = Number.isFinite(Number(payload?.meta_ttl_sec))
      ? Math.max(60, Math.floor(Number(payload.meta_ttl_sec)))
      : PRESENCE_META_TTL_SEC;
    const arb = evaluateLocalPcArbitration(existing, payload, nowMs);
    const updatedAt = new Date(nowMs).toISOString();
    if (!arb.is_leader) {
      return {
        is_leader: false,
        leader_device_id: arb.leader_device_id,
        leader_host: arb.leader_host,
        fencing_token: arb.fencing_token,
        leader_since_ms: arb.leader_since_ms,
        handoff_reason: arb.handoff_reason,
        updated_at: existing?.updated_at || updatedAt,
        expires_at: existing?.expires_at || updatedAt,
        ttl_sec: Number(existing?.ttl_sec || ttlSec),
        meta: existing && typeof existing.meta === "object" ? existing.meta : {},
      };
    }
    const expiresAt = new Date(nowMs + ttlSec * 1000).toISOString();
    const record = {
      owner: "local_pc",
      protocol_version: 2,
      updated_at: updatedAt,
      expires_at: expiresAt,
      ttl_sec: ttlSec,
      released: false,
      meta: payload?.meta && typeof payload.meta === "object" ? payload.meta : {},
      device_id: arb.leader_device_id,
      host: arb.leader_host,
      idle_sec: arb.challenger_idle_sec,
      session_locked: arb.challenger_session_locked,
      last_active_ms: arb.challenger_last_active_ms,
      fencing_token: arb.fencing_token,
      leader_since_ms: arb.leader_since_ms,
    };
    this.putRaw(key, JSON.stringify(record), metaTtlSec, nowMs);
    return {
      is_leader: true,
      leader_device_id: record.device_id,
      leader_host: record.host,
      fencing_token: record.fencing_token,
      leader_since_ms: record.leader_since_ms,
      handoff_reason: arb.handoff_reason,
      updated_at: updatedAt,
      expires_at: expiresAt,
      ttl_sec: ttlSec,
      meta: record.meta,
    };
  }

  presenceReleaseLocalPc(key, payload = {}, nowMs = Date.now()) {
    const rawCur = this.getRaw(key, nowMs);
    const existing = rawCur.state === "found" ? _parseStoredValue(rawCur.value, "json") : null;
    const reqDeviceId = String(payload?.device_id || "").trim();
    const markTombstone = payload?.mark_tombstone === true;
    const meta = payload?.meta && typeof payload.meta === "object" ? payload.meta : {};
    const metaTtlSec = Number.isFinite(Number(payload?.meta_ttl_sec))
      ? Math.max(60, Math.floor(Number(payload.meta_ttl_sec)))
      : PRESENCE_META_TTL_SEC;

    if (
      reqDeviceId &&
      existing &&
      typeof existing === "object" &&
      existing.released !== true &&
      Number.isFinite(Date.parse(existing.expires_at)) &&
      Date.parse(existing.expires_at) > nowMs &&
      existing.device_id &&
      String(existing.device_id) !== reqDeviceId
    ) {
      return {
        released: false,
        skipped_not_leader: true,
        local_pc_active: true,
        leader_device_id: String(existing.device_id),
        leader_host: String(existing.host || ""),
        fencing_token: Number.isInteger(existing.fencing_token) ? existing.fencing_token : 0,
      };
    }

    if (Object.keys(meta).length > 0) {
      const updatedAt = new Date(nowMs).toISOString();
      const prevFence = Number.isInteger(existing?.fencing_token) ? existing.fencing_token : 0;
      this.putRaw(
        key,
        JSON.stringify({
          owner: "local_pc",
          protocol_version: 2,
          updated_at: updatedAt,
          expires_at: updatedAt,
          ttl_sec: 0,
          released: true,
          device_id: reqDeviceId || String(existing?.device_id || ""),
          host: String(existing?.host || ""),
          fencing_token: prevFence,
          meta,
        }),
        metaTtlSec,
        nowMs
      );
    } else {
      this.deleteKey(key, markTombstone);
    }
    return {
      released: true,
      skipped_not_leader: false,
      local_pc_active: false,
    };
  }

  async handleFetch(request) {
    const url = new URL(request.url);
    const op = url.pathname.replace(/^\/+/, "");
    let body = {};
    try {
      body = await request.json();
    } catch {
      return _doJsonResponse({ ok: false, error: "invalid_json" }, 400);
    }

    const key = typeof body?.key === "string" ? body.key : "";
    if (!key) {
      return _doJsonResponse({ ok: false, error: "missing_key" }, 400);
    }
    const nowMs = Number.isFinite(Number(body?.now_ms)) ? Number(body.now_ms) : Date.now();

    if (op === "get") {
      return _doJsonResponse(this.getRaw(key, nowMs));
    }
    if (op === "put") {
      const val = body?.value === undefined || body?.value === null ? "" : String(body.value);
      return _doJsonResponse(this.putRaw(key, val, body?.expiration_ttl ?? null, nowMs));
    }
    if (op === "delete") {
      return _doJsonResponse(this.deleteKey(key, body?.mark_tombstone === true));
    }
    if (op === "seq_next") {
      return _doJsonResponse(
        this.seqNext(key, body?.min_floor ?? 0, body?.legacy_value ?? null)
      );
    }
    if (op === "presence_heartbeat_local_pc") {
      return _doJsonResponse(this.presenceHeartbeatLocalPc(key, body, nowMs));
    }
    if (op === "presence_release_local_pc") {
      return _doJsonResponse(this.presenceReleaseLocalPc(key, body, nowMs));
    }
    return _doJsonResponse({ ok: false, error: `unknown_do_op:${op}` }, 404);
  }
}

export function resolveStateBackend(env) {
  if (env?.BRIDGE_STATE_DO) {
    return { configured: true, backend: "durable_object" };
  }
  if (env?.BRIDGE_STATE_KV) {
    return { configured: true, backend: "kv" };
  }
  return { configured: false, backend: "none" };
}

function _inferMigrationTtl(key) {
  if (typeof key === "string" && key.startsWith("seq:")) return null;
  return MIGRATION_DEFAULT_TTL_SEC;
}

function _parseStoredValue(raw, type) {
  if (raw === null || raw === undefined) return null;
  if (type === "json") {
    try {
      return JSON.parse(raw);
    } catch {
      return null;
    }
  }
  return raw;
}

export function createBridgeStateStore(env) {
  const info = resolveStateBackend(env);
  if (!info.configured) {
    return {
      configured: false,
      backend: "none",
      async get() {
        return null;
      },
      async put() {},
      async delete() {},
      async seqNext() {
        return null;
      },
    };
  }

  if (info.backend === "durable_object") {
    const legacyKv = env.BRIDGE_STATE_KV || null;
    const getStub = () => env.BRIDGE_STATE_DO.get(env.BRIDGE_STATE_DO.idFromName("global"));
    const callDo = async (op, payload) => {
      const stub = getStub();
      const resp = await stub.fetch(`https://do/${op}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        const errText = await resp.text().catch(() => "");
        throw new Error(`DO ${op} failed (${resp.status}): ${errText.slice(0, 120)}`);
      }
      return resp.json();
    };

    return {
      configured: true,
      backend: "durable_object",
      async get(key, type, nowMs = Date.now()) {
        const res = await callDo("get", { key, now_ms: nowMs });
        if (res?.state === "found") {
          return _parseStoredValue(res.value, type);
        }
        if (res?.state === "tombstone") {
          return null;
        }
        if (legacyKv) {
          const rawLegacy = await legacyKv.get(key);
          if (rawLegacy !== null && rawLegacy !== undefined) {
            await callDo("put", {
              key,
              value: String(rawLegacy),
              expiration_ttl: _inferMigrationTtl(key),
              now_ms: nowMs,
            });
            return _parseStoredValue(String(rawLegacy), type);
          }
          await callDo("delete", { key, mark_tombstone: true, now_ms: nowMs });
        }
        return null;
      },
      async put(key, value, opts = undefined, nowMs = Date.now()) {
        const expTtl = opts && opts.expirationTtl !== undefined ? opts.expirationTtl : null;
        await callDo("put", {
          key,
          value: String(value),
          expiration_ttl: expTtl,
          now_ms: nowMs,
        });
      },
      async delete(key, nowMs = Date.now()) {
        await callDo("delete", {
          key,
          mark_tombstone: Boolean(legacyKv),
          now_ms: nowMs,
        });
      },
      async seqNext(key, minFloor = 0, nowMs = Date.now()) {
        let legacyVal = null;
        if (legacyKv) {
          const existing = await callDo("get", { key, now_ms: nowMs });
          if (existing?.state === "missing") {
            legacyVal = await legacyKv.get(key);
          }
        }
        const seqRes = await callDo("seq_next", {
          key,
          min_floor: minFloor,
          legacy_value: legacyVal,
          now_ms: nowMs,
        });
        return seqRes?.value ?? null;
      },
      async presenceHeartbeatLocalPc(key, payload, nowMs = Date.now()) {
        return callDo("presence_heartbeat_local_pc", {
          key,
          ...payload,
          now_ms: nowMs,
        });
      },
      async presenceReleaseLocalPc(key, payload, nowMs = Date.now()) {
        return callDo("presence_release_local_pc", {
          key,
          ...payload,
          mark_tombstone: Boolean(legacyKv),
          now_ms: nowMs,
        });
      },
    };
  }

  // Fallback legacy: BRIDGE_STATE_KV
  const kv = env.BRIDGE_STATE_KV;
  return {
    configured: true,
    backend: "kv",
    async get(key, type) {
      return kv.get(key, type);
    },
    async put(key, value, opts) {
      if (opts !== undefined) {
        await kv.put(key, String(value), opts);
      } else {
        await kv.put(key, String(value));
      }
    },
    async delete(key) {
      await kv.delete(key);
    },
    async seqNext(key, minFloor = 0) {
      const rawCur = await kv.get(key);
      const curVal =
        rawCur !== null && rawCur !== undefined && /^\d+$/.test(String(rawCur).trim())
          ? parseInt(String(rawCur).trim(), 10)
          : 0;
      const nextVal = Math.max(curVal, minFloor) + 1;
      await kv.put(key, String(nextVal));
      return nextVal;
    },
    async presenceHeartbeatLocalPc(key, payload, nowMs = Date.now()) {
      const existing = await kv.get(key, "json");
      const ttlSec = sanitizePresenceTtl(payload?.ttl_sec);
      const metaTtlSec = Number.isFinite(Number(payload?.meta_ttl_sec))
        ? Math.max(60, Math.floor(Number(payload.meta_ttl_sec)))
        : PRESENCE_META_TTL_SEC;
      const arb = evaluateLocalPcArbitration(existing, payload, nowMs);
      const updatedAt = new Date(nowMs).toISOString();
      if (!arb.is_leader) {
        return {
          is_leader: false,
          leader_device_id: arb.leader_device_id,
          leader_host: arb.leader_host,
          fencing_token: arb.fencing_token,
          leader_since_ms: arb.leader_since_ms,
          handoff_reason: arb.handoff_reason,
          updated_at: existing?.updated_at || updatedAt,
          expires_at: existing?.expires_at || updatedAt,
          ttl_sec: Number(existing?.ttl_sec || ttlSec),
          meta: existing && typeof existing.meta === "object" ? existing.meta : {},
        };
      }
      const expiresAt = new Date(nowMs + ttlSec * 1000).toISOString();
      const record = {
        owner: "local_pc",
        protocol_version: 2,
        updated_at: updatedAt,
        expires_at: expiresAt,
        ttl_sec: ttlSec,
        released: false,
        meta: payload?.meta && typeof payload.meta === "object" ? payload.meta : {},
        device_id: arb.leader_device_id,
        host: arb.leader_host,
        idle_sec: arb.challenger_idle_sec,
        session_locked: arb.challenger_session_locked,
        last_active_ms: arb.challenger_last_active_ms,
        fencing_token: arb.fencing_token,
        leader_since_ms: arb.leader_since_ms,
      };
      await kv.put(key, JSON.stringify(record), { expirationTtl: metaTtlSec });
      return {
        is_leader: true,
        leader_device_id: record.device_id,
        leader_host: record.host,
        fencing_token: record.fencing_token,
        leader_since_ms: record.leader_since_ms,
        handoff_reason: arb.handoff_reason,
        updated_at: updatedAt,
        expires_at: expiresAt,
        ttl_sec: ttlSec,
        meta: record.meta,
      };
    },
    async presenceReleaseLocalPc(key, payload, nowMs = Date.now()) {
      const existing = await kv.get(key, "json");
      const reqDeviceId = String(payload?.device_id || "").trim();
      const meta = payload?.meta && typeof payload.meta === "object" ? payload.meta : {};
      const metaTtlSec = Number.isFinite(Number(payload?.meta_ttl_sec))
        ? Math.max(60, Math.floor(Number(payload.meta_ttl_sec)))
        : PRESENCE_META_TTL_SEC;
      if (
        reqDeviceId &&
        existing &&
        typeof existing === "object" &&
        existing.released !== true &&
        Number.isFinite(Date.parse(existing.expires_at)) &&
        Date.parse(existing.expires_at) > nowMs &&
        existing.device_id &&
        String(existing.device_id) !== reqDeviceId
      ) {
        return {
          released: false,
          skipped_not_leader: true,
          local_pc_active: true,
          leader_device_id: String(existing.device_id),
          leader_host: String(existing.host || ""),
          fencing_token: Number.isInteger(existing.fencing_token) ? existing.fencing_token : 0,
        };
      }
      if (Object.keys(meta).length > 0) {
        const updatedAt = new Date(nowMs).toISOString();
        const prevFence = Number.isInteger(existing?.fencing_token) ? existing.fencing_token : 0;
        await kv.put(
          key,
          JSON.stringify({
            owner: "local_pc",
            protocol_version: 2,
            updated_at: updatedAt,
            expires_at: updatedAt,
            ttl_sec: 0,
            released: true,
            device_id: reqDeviceId || String(existing?.device_id || ""),
            host: String(existing?.host || ""),
            fencing_token: prevFence,
            meta,
          }),
          { expirationTtl: metaTtlSec }
        );
      } else {
        await kv.delete(key);
      }
      return {
        released: true,
        skipped_not_leader: false,
        local_pc_active: false,
      };
    },
  };
}

/* ============================================================================
 * PRESENCE LEASE & ATOMIC SEQUENCE HELPERS (DO SQLite / KV BRIDGE_STATE_KV)
 * ========================================================================== */

const PRESENCE_OWNER_RE = /^[a-z0-9_-]{1,32}$/;
const SEQ_NAMESPACE_RE = /^[a-zA-Z0-9_-]{1,64}$/;
const KV_KEY_RE = /^[a-z0-9_-]{1,64}$/;
export const KV_MAX_VALUE_BYTES = 24576;
export const KV_DEFAULT_TTL_SEC = 7 * 24 * 3600;
export const KV_MAX_TTL_SEC = 7 * 24 * 3600;
export const DEVICE_ID_RE = /^[a-zA-Z0-9._-]{3,64}$/;
export const HANDOFF_HYSTERESIS_MS = 15000;
export const HANDOFF_MIN_HOLD_MS = 20000;
export const ACTIVE_IDLE_THRESHOLD_SEC = 30;
export const INCUMBENT_IDLE_THRESHOLD_SEC = 45;

export function sanitizeDeviceId(raw) {
  if (raw === undefined || raw === null) return "";
  const clean = String(raw).trim();
  if (!clean) return "";
  if (!DEVICE_ID_RE.test(clean)) {
    throw new BridgeValidationError(
      `Parametro 'device_id' non valido: '${clean.slice(0, 64)}'.`,
      400
    );
  }
  return clean;
}

export function evaluateLocalPcArbitration(existing, challenger, nowMs = Date.now()) {
  const chDeviceId = sanitizeDeviceId(challenger?.device_id);
  const chHost = String(challenger?.host || challenger?.meta?.host || "").trim().slice(0, 120);
  const rawIdle = Number(challenger?.idle_sec);
  const chIdleSec = Number.isFinite(rawIdle) ? Math.max(0, Math.floor(rawIdle)) : 0;
  const chLocked = challenger?.session_locked === true;
  const rawLastActive = Number(challenger?.last_active_ms);
  const chLastActiveMs = Number.isFinite(rawLastActive)
    ? Math.min(nowMs, Math.max(0, Math.floor(rawLastActive)))
    : Math.max(0, nowMs - chIdleSec * 1000);
  const chForce = challenger?.force_takeover === true;

  const existingActive = Boolean(
    existing &&
      typeof existing === "object" &&
      existing.released !== true &&
      Number.isFinite(Date.parse(existing.expires_at)) &&
      Date.parse(existing.expires_at) > nowMs
  );
  const prevFence =
    existing && Number.isInteger(existing.fencing_token) && existing.fencing_token > 0
      ? existing.fencing_token
      : 0;
  const incDeviceId = existing && typeof existing === "object" ? String(existing.device_id || "").trim() : "";
  const incHost = existing && typeof existing === "object" ? String(existing.host || existing.meta?.host || "").trim().slice(0, 120) : "";

  if (!existingActive || !incDeviceId) {
    return {
      is_leader: true,
      leader_device_id: chDeviceId,
      leader_host: chHost,
      fencing_token: prevFence + 1,
      leader_since_ms: nowMs,
      handoff_reason: "acquired_vacant",
      challenger_idle_sec: chIdleSec,
      challenger_session_locked: chLocked,
      challenger_last_active_ms: chLastActiveMs,
    };
  }

  if (incDeviceId === chDeviceId) {
    const incSince = Number.isFinite(Number(existing.leader_since_ms))
      ? Number(existing.leader_since_ms)
      : nowMs;
    return {
      is_leader: true,
      leader_device_id: chDeviceId,
      leader_host: chHost || incHost,
      fencing_token: prevFence || 1,
      leader_since_ms: incSince,
      handoff_reason: "renewed",
      challenger_idle_sec: chIdleSec,
      challenger_session_locked: chLocked,
      challenger_last_active_ms: chLastActiveMs,
    };
  }

  const incUpdatedMs = Number.isFinite(Date.parse(existing.updated_at))
    ? Date.parse(existing.updated_at)
    : nowMs;
  const elapsedSec = Math.max(0, (nowMs - incUpdatedMs) / 1000);
  const incIdleBase = Number.isFinite(Number(existing.idle_sec))
    ? Math.max(0, Number(existing.idle_sec))
    : 0;
  const incEffectiveIdleSec = incIdleBase + elapsedSec;
  const incLastActiveMs = Number.isFinite(Number(existing.last_active_ms))
    ? Number(existing.last_active_ms)
    : Math.max(0, incUpdatedMs - incIdleBase * 1000);
  const lastTransferMs = Number.isFinite(Number(existing.leader_since_ms))
    ? Number(existing.leader_since_ms)
    : incUpdatedMs;

  const challengerIsActive = !chLocked && chIdleSec < ACTIVE_IDLE_THRESHOLD_SEC;
  const holdElapsed = nowMs - lastTransferMs >= HANDOFF_MIN_HOLD_MS;

  let takeoverReason = "";
  if (chForce) {
    takeoverReason = "force_takeover";
  } else if (challengerIsActive && (existing.session_locked === true || incEffectiveIdleSec >= INCUMBENT_IDLE_THRESHOLD_SEC)) {
    takeoverReason = "incumbent_idle_or_locked";
  } else if (challengerIsActive && holdElapsed && chLastActiveMs > incLastActiveMs + HANDOFF_HYSTERESIS_MS) {
    takeoverReason = "challenger_more_recent_activity";
  }

  if (takeoverReason) {
    return {
      is_leader: true,
      leader_device_id: chDeviceId,
      leader_host: chHost,
      fencing_token: prevFence + 1,
      leader_since_ms: nowMs,
      handoff_reason: takeoverReason,
      challenger_idle_sec: chIdleSec,
      challenger_session_locked: chLocked,
      challenger_last_active_ms: chLastActiveMs,
    };
  }

  return {
    is_leader: false,
    leader_device_id: incDeviceId,
    leader_host: incHost,
    fencing_token: prevFence || 1,
    leader_since_ms: lastTransferMs,
    handoff_reason: "incumbent_retained",
    challenger_idle_sec: chIdleSec,
    challenger_session_locked: chLocked,
    challenger_last_active_ms: chLastActiveMs,
  };
}

export function sanitizePresenceOwner(raw = "local_pc") {
  if (raw === undefined || raw === null || String(raw).trim() === "") {
    return "local_pc";
  }
  if (typeof raw !== "string") {
    throw new BridgeValidationError("Parametro 'owner' non valido.", 400);
  }
  const clean = raw.trim().toLowerCase();
  if (!PRESENCE_OWNER_RE.test(clean)) {
    throw new BridgeValidationError(
      `Parametro 'owner' non valido: '${clean.slice(0, 32)}' (ammessi [a-z0-9_-], max 32).`,
      400
    );
  }
  return clean;
}

export function sanitizePresenceTtl(raw = 600) {
  if (raw === undefined || raw === null || raw === "") {
    return 600;
  }
  const n = Number(raw);
  if (!Number.isFinite(n)) {
    throw new BridgeValidationError("Parametro 'ttl_sec' deve essere numerico.", 400);
  }
  return Math.max(60, Math.min(900, Math.floor(n)));
}

export function sanitizeSeqNamespace(raw) {
  if (typeof raw !== "string" || !raw.trim()) {
    throw new BridgeValidationError("Parametro 'namespace' obbligatorio.", 400);
  }
  const clean = raw.trim();
  if (!SEQ_NAMESPACE_RE.test(clean)) {
    throw new BridgeValidationError(
      `Parametro 'namespace' non valido: '${clean.slice(0, 64)}' (ammessi [a-zA-Z0-9_-], max 64).`,
      400
    );
  }
  return clean;
}

export function _sanitizePresenceMeta(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return {};
  }
  const out = {};
  let count = 0;
  for (const [k, v] of Object.entries(raw)) {
    if (count >= 8) break;
    const key = String(k || "").trim().slice(0, 32);
    if (!key) continue;
    if (typeof v === "string") {
      out[key] = v.slice(0, 120);
      count += 1;
    } else if (typeof v === "number" && Number.isFinite(v)) {
      out[key] = v;
      count += 1;
    } else if (typeof v === "boolean") {
      out[key] = v;
      count += 1;
    }
  }
  return out;
}

const PRESENCE_META_TTL_SEC = 7 * 24 * 3600;

export async function handlePresenceHeartbeat(body, env, nowMs = Date.now()) {
  const owner = sanitizePresenceOwner(body?.owner);
  const ttlSec = sanitizePresenceTtl(body?.ttl_sec);
  const meta = _sanitizePresenceMeta(body?.meta);
  const deviceId = sanitizeDeviceId(body?.device_id);
  const store = createBridgeStateStore(env);

  if (!store.configured) {
    return {
      ok: true,
      kv_configured: false,
      storage_backend: store.backend,
      skipped: true,
      reason: "kv_not_configured",
      owner,
      is_leader: true,
    };
  }

  if (owner === "local_pc" && deviceId) {
    const arbRes = await store.presenceHeartbeatLocalPc(
      "presence:local_pc",
      {
        device_id: deviceId,
        host: String(body?.host || meta.host || "").trim().slice(0, 120),
        idle_sec: body?.idle_sec,
        session_locked: body?.session_locked === true,
        last_active_ms: body?.last_active_ms,
        force_takeover: body?.force_takeover === true,
        ttl_sec: ttlSec,
        meta,
        meta_ttl_sec: PRESENCE_META_TTL_SEC,
      },
      nowMs
    );
    return {
      ok: true,
      kv_configured: true,
      storage_backend: store.backend,
      protocol_version: 2,
      local_pc_active: true,
      owner: "local_pc",
      is_leader: Boolean(arbRes.is_leader),
      leader_device_id: arbRes.leader_device_id,
      leader_host: arbRes.leader_host,
      fencing_token: arbRes.fencing_token,
      leader_since_ms: arbRes.leader_since_ms,
      handoff_reason: arbRes.handoff_reason,
      updated_at: arbRes.updated_at,
      expires_at: arbRes.expires_at,
      ttl_sec: arbRes.ttl_sec,
      meta: arbRes.meta || {},
    };
  }

  const updatedAt = new Date(nowMs).toISOString();
  const expiresAt = new Date(nowMs + ttlSec * 1000).toISOString();
  const record = {
    owner,
    updated_at: updatedAt,
    expires_at: expiresAt,
    ttl_sec: ttlSec,
    released: false,
    meta,
  };
  await store.put(
    `presence:${owner}`,
    JSON.stringify(record),
    { expirationTtl: PRESENCE_META_TTL_SEC },
    nowMs
  );

  return {
    ok: true,
    kv_configured: true,
    storage_backend: store.backend,
    local_pc_active: owner === "local_pc",
    owner,
    updated_at: updatedAt,
    expires_at: expiresAt,
    ttl_sec: ttlSec,
    meta,
  };
}

export async function handlePresenceStatus(body, env, nowMs = Date.now()) {
  const owner = sanitizePresenceOwner(body?.owner);
  const store = createBridgeStateStore(env);
  if (!store.configured) {
    return {
      ok: true,
      kv_configured: false,
      storage_backend: store.backend,
      active: false,
      local_pc_active: false,
      owner,
    };
  }

  const val = await store.get(`presence:${owner}`, "json", nowMs);
  const expiresMs = val && typeof val === "object" ? Date.parse(val.expires_at) : NaN;
  if (
    val &&
    typeof val === "object" &&
    val.released !== true &&
    Number.isFinite(expiresMs) &&
    expiresMs > nowMs
  ) {
    return {
      ok: true,
      kv_configured: true,
      storage_backend: store.backend,
      active: true,
      local_pc_active: owner === "local_pc",
      ...val,
    };
  }

  let savedMeta = val && typeof val === "object" ? val : null;
  if (!savedMeta && store.backend !== "durable_object") {
    // Fallback read-only per retrocompatibilita' con vecchia chiave presence_meta (solo backend KV)
    savedMeta = await store.get(`presence_meta:${owner}`, "json", nowMs);
  }
  const out = {
    ok: true,
    kv_configured: true,
    storage_backend: store.backend,
    active: false,
    local_pc_active: false,
    owner,
    last_meta:
      savedMeta && typeof savedMeta === "object" && typeof savedMeta.meta === "object"
        ? savedMeta.meta
        : {},
  };
  if (savedMeta && typeof savedMeta === "object" && savedMeta.updated_at) {
    out.last_meta_updated_at = savedMeta.updated_at;
  }
  return out;
}

export async function handlePresenceRelease(body, env, nowMs = Date.now()) {
  const owner = sanitizePresenceOwner(body?.owner);
  const meta = _sanitizePresenceMeta(body?.meta);
  const deviceId = sanitizeDeviceId(body?.device_id);
  const store = createBridgeStateStore(env);
  if (!store.configured) {
    return {
      ok: true,
      kv_configured: false,
      storage_backend: store.backend,
      released: false,
      local_pc_active: false,
      owner,
    };
  }

  if (owner === "local_pc" && deviceId) {
    const relRes = await store.presenceReleaseLocalPc(
      "presence:local_pc",
      {
        device_id: deviceId,
        meta,
        meta_ttl_sec: PRESENCE_META_TTL_SEC,
      },
      nowMs
    );
    return {
      ok: true,
      kv_configured: true,
      storage_backend: store.backend,
      protocol_version: 2,
      released: Boolean(relRes.released),
      skipped_not_leader: Boolean(relRes.skipped_not_leader),
      local_pc_active: Boolean(relRes.local_pc_active),
      leader_device_id: relRes.leader_device_id || "",
      leader_host: relRes.leader_host || "",
      owner,
    };
  }

  if (Object.keys(meta).length > 0) {
    const updatedAt = new Date(nowMs).toISOString();
    await store.put(
      `presence:${owner}`,
      JSON.stringify({
        owner,
        updated_at: updatedAt,
        expires_at: updatedAt,
        ttl_sec: 0,
        released: true,
        meta,
      }),
      { expirationTtl: PRESENCE_META_TTL_SEC },
      nowMs
    );
  } else {
    await store.delete(`presence:${owner}`, nowMs);
  }
  return {
    ok: true,
    kv_configured: true,
    storage_backend: store.backend,
    released: true,
    local_pc_active: false,
    owner,
  };
}

export async function handleSeqNext(body, env, nowMs = Date.now()) {
  const namespace = sanitizeSeqNamespace(body?.namespace);
  const rawFloor = body?.min_floor;
  const parsedFloor =
    rawFloor === undefined || rawFloor === null || rawFloor === "" ? 0 : Number(rawFloor);
  const minFloor = Number.isFinite(parsedFloor) ? Math.max(0, Math.floor(parsedFloor)) : 0;
  const store = createBridgeStateStore(env);

  if (!store.configured) {
    return {
      ok: true,
      kv_configured: false,
      storage_backend: store.backend,
      namespace,
      value: null,
    };
  }

  const key = `seq:${namespace}`;
  const nextVal = await store.seqNext(key, minFloor, nowMs);

  return {
    ok: true,
    kv_configured: true,
    storage_backend: store.backend,
    namespace,
    value: nextVal,
  };
}

export function sanitizeKvKey(raw) {
  if (typeof raw !== "string" || !raw.trim()) {
    throw new BridgeValidationError("Parametro 'key' obbligatorio.", 400);
  }
  const clean = raw.trim().toLowerCase();
  if (!KV_KEY_RE.test(clean)) {
    throw new BridgeValidationError(
      `Parametro 'key' non valido: '${clean.slice(0, 64)}' (ammessi [a-z0-9_-], max 64).`,
      400
    );
  }
  return clean;
}

export async function handleKvGet(body, env, nowMs = Date.now()) {
  const key = sanitizeKvKey(body?.key);
  const store = createBridgeStateStore(env);
  if (!store.configured) {
    return {
      ok: true,
      kv_configured: false,
      storage_backend: store.backend,
      found: false,
      key,
      value: null,
    };
  }

  const rec = await store.get(`state:${key}`, "json", nowMs);
  if (!rec || typeof rec !== "object") {
    return {
      ok: true,
      kv_configured: true,
      storage_backend: store.backend,
      found: false,
      key,
      value: null,
    };
  }

  return {
    ok: true,
    kv_configured: true,
    storage_backend: store.backend,
    found: true,
    key,
    updated_at: rec.updated_at || null,
    value: rec.value ?? null,
  };
}

export async function handleKvPut(body, env, nowMs = Date.now()) {
  const key = sanitizeKvKey(body?.key);
  if (body?.value === undefined) {
    throw new BridgeValidationError("Parametro 'value' obbligatorio.", 400);
  }

  const rawTtl = body?.ttl_sec;
  let ttlSec = KV_DEFAULT_TTL_SEC;
  if (rawTtl !== undefined && rawTtl !== null && rawTtl !== "") {
    const n = Number(rawTtl);
    if (!Number.isFinite(n)) {
      throw new BridgeValidationError("Parametro 'ttl_sec' deve essere numerico.", 400);
    }
    ttlSec = Math.max(60, Math.min(KV_MAX_TTL_SEC, Math.floor(n)));
  }

  const updatedAt = new Date(nowMs).toISOString();
  const serialized = JSON.stringify({
    updated_at: updatedAt,
    value: body.value,
  });
  const bytes = utf8Enc.encode(serialized).length;
  if (bytes > KV_MAX_VALUE_BYTES) {
    throw new BridgeValidationError(
      `Payload 'value' troppo grande (${bytes} byte, max ${KV_MAX_VALUE_BYTES}).`,
      400
    );
  }

  const store = createBridgeStateStore(env);
  if (!store.configured) {
    return {
      ok: true,
      kv_configured: false,
      storage_backend: store.backend,
      skipped: true,
      key,
    };
  }

  await store.put(
    `state:${key}`,
    serialized,
    { expirationTtl: ttlSec },
    nowMs
  );

  return {
    ok: true,
    kv_configured: true,
    storage_backend: store.backend,
    key,
    updated_at: updatedAt,
    ttl_sec: ttlSec,
    bytes,
  };
}

export const MAIL_ACTIONS = new Set([
  "imap_folders",
  "imap_search",
  "imap_bodystructure",
  "imap_fetch_part",
  "imap_read",
  "imap_append",
  "imap_store_flags",
  "imap_delete",
  "smtp_send",
]);

export function shouldRouteMailViaEuDo({ action, body, requestCf, env }) {
  if (!MAIL_ACTIONS.has(action) || !env?.BRIDGE_STATE_DO) {
    return false;
  }

  const reqOverride = String(body?.egress || "").trim().toLowerCase();
  if (reqOverride === "direct") return false;
  if (reqOverride === "eu") return true;

  const mode = String(env.MAIL_EGRESS_MODE || "eu_auto").trim().toLowerCase();
  if (mode === "direct") return false;
  if (mode === "eu_always") return true;

  const continent =
    typeof requestCf?.continent === "string" ? requestCf.continent.trim().toUpperCase() : "";
  return continent !== "" && continent !== "EU";
}

export { utf8Enc, utf8Dec, latin1Dec };
