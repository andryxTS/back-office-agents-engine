/**
 * Back-Office Remote Support Relay (Cloudflare Worker + Durable Object)
 * Ephemeral in-memory HTTP long-polling relay between Maintainer MCP and Client PC.
 * Zero persistent storage of transcripts, files, or screenshots.
 */

const CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789';
const SESSION_TTL_MS = 60 * 60 * 1000; // 60 minutes sliding
const MAX_SESSION_LIFETIME_MS = 4 * 60 * 60 * 1000; // 4 hours hard cap
const POLL_TIMEOUT_MS = 25 * 1000;
const CLIENT_ONLINE_WINDOW_MS = 35 * 1000;
const MAX_CHAT_MESSAGES = 120;
const MAX_CHAT_TEXT_BYTES = 100000;
const VALID_CHAT_KINDS = new Set(['text', 'code', 'powershell', 'log']);

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store'
    }
  });
}

function randomHex(bytes = 24) {
  const arr = new Uint8Array(bytes);
  crypto.getRandomValues(arr);
  return Array.from(arr, (b) => b.toString(16).padStart(2, '0')).join('');
}

function generateSessionCode() {
  const arr = new Uint8Array(6);
  crypto.getRandomValues(arr);
  let raw = '';
  for (let i = 0; i < 6; i++) {
    raw += CODE_ALPHABET[arr[i] % CODE_ALPHABET.length];
  }
  return `${raw.slice(0, 3)}-${raw.slice(3, 6)}`;
}

function normalizeCode(raw) {
  const clean = String(raw || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
  if (clean.length !== 6) return null;
  return `${clean.slice(0, 3)}-${clean.slice(3, 6)}`;
}

function constantTimeEqual(a, b) {
  const sa = String(a || '');
  const sb = String(b || '');
  if (!sa || !sb || sa.length !== sb.length) return false;
  let diff = 0;
  for (let i = 0; i < sa.length; i++) {
    diff |= sa.charCodeAt(i) ^ sb.charCodeAt(i);
  }
  return diff === 0;
}

function isMaintainerAuthorized(request, env) {
  const expected = String(env?.MAINTAINER_KEY || '').trim();
  if (!expected) return false;
  const provided = String(request.headers.get('X-Maintainer-Key') || '').trim();
  return constantTimeEqual(provided, expected);
}

function isProposalDropAuthorized(request, env) {
  if (isMaintainerAuthorized(request, env)) return true;
  const expected = String(env?.PROPOSAL_DROP_KEY || '').trim();
  if (!expected) return false;
  const provided = String(request.headers.get('X-Proposal-Key') || '').trim();
  return constantTimeEqual(provided, expected);
}

const MAX_PROPOSAL_BODY_BYTES = 1800000;
const PROPOSAL_TTL_DAYS = 45;
const MAX_PROPOSALS_STORED = 500;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const { pathname } = url;

    if (request.method === 'GET' && pathname === '/health') {
      return jsonResponse({
        ok: true,
        service: 'backoffice-remote-support',
        version: '1.2.0',
        features: ['remote-support', 'proposals-dropbox', 'session-chat']
      });
    }

    // ------------------------------------------------------------------
    // Proposals Drop-Box API (SYS-004 v2)
    // ------------------------------------------------------------------
    if (pathname === '/api/proposals/upload' && request.method === 'POST') {
      if (!isProposalDropAuthorized(request, env)) {
        return jsonResponse({ ok: false, error: 'unauthorized_drop_key' }, 401);
      }
      if (!env.PROPOSALS) {
        return jsonResponse({ ok: false, error: 'proposals_binding_missing' }, 500);
      }
      const stub = env.PROPOSALS.get(env.PROPOSALS.idFromName('global'));
      return stub.fetch('https://do/upload', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: request.body
      });
    }

    if (pathname === '/api/proposals/list' && request.method === 'GET') {
      if (!isMaintainerAuthorized(request, env)) {
        return jsonResponse({ ok: false, error: 'unauthorized_maintainer' }, 401);
      }
      const stub = env.PROPOSALS.get(env.PROPOSALS.idFromName('global'));
      return stub.fetch(`https://do/list${url.search}`, { method: 'GET' });
    }

    const propAckMatch = pathname.match(/^\/api\/proposals\/([^/]+)\/ack$/);
    if (propAckMatch && request.method === 'POST') {
      if (!isMaintainerAuthorized(request, env)) {
        return jsonResponse({ ok: false, error: 'unauthorized_maintainer' }, 401);
      }
      const bundleId = decodeURIComponent(propAckMatch[1]);
      const stub = env.PROPOSALS.get(env.PROPOSALS.idFromName('global'));
      return stub.fetch(`https://do/ack/${encodeURIComponent(bundleId)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: request.body
      });
    }

    const propItemMatch = pathname.match(/^\/api\/proposals\/([^/]+)$/);
    if (propItemMatch && (request.method === 'GET' || request.method === 'DELETE')) {
      if (!isMaintainerAuthorized(request, env)) {
        return jsonResponse({ ok: false, error: 'unauthorized_maintainer' }, 401);
      }
      const bundleId = decodeURIComponent(propItemMatch[1]);
      const stub = env.PROPOSALS.get(env.PROPOSALS.idFromName('global'));
      const action = request.method === 'DELETE' ? 'delete' : 'get';
      return stub.fetch(`https://do/${action}/${encodeURIComponent(bundleId)}`, {
        method: request.method
      });
    }

    if (request.method === 'POST' && pathname === '/api/session/open') {
      let body = {};
      try {
        body = await request.json();
      } catch {
        return jsonResponse({ ok: false, error: 'invalid_json' }, 400);
      }

      const code = generateSessionCode();
      const id = env.SESSIONS.idFromName(code);
      const stub = env.SESSIONS.get(id);
      return stub.fetch('https://do/init', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code, clientInfo: body })
      });
    }

    const match = pathname.match(/^\/api\/session\/([^/]+)\/(poll|reply|close|status|rpc|chat)$/);
    if (!match) {
      return jsonResponse({ ok: false, error: 'not_found' }, 404);
    }

    const code = normalizeCode(decodeURIComponent(match[1]));
    const action = match[2];
    if (!code) {
      return jsonResponse({ ok: false, error: 'invalid_session_code' }, 400);
    }

    const maintainerAuth = isMaintainerAuthorized(request, env);

    if (action === 'status' || action === 'rpc') {
      if (!maintainerAuth) {
        return jsonResponse({ ok: false, error: 'unauthorized_maintainer' }, 401);
      }
    }

    const id = env.SESSIONS.idFromName(code);
    const stub = env.SESSIONS.get(id);

    const headers = new Headers();
    const ct = request.headers.get('Content-Type');
    if (ct) headers.set('Content-Type', ct);
    const clientToken = request.headers.get('X-Client-Token');
    if (clientToken) headers.set('X-Client-Token', clientToken);
    if (maintainerAuth) headers.set('X-Maintainer-Verified', '1');

    return stub.fetch(`https://do/${action}${url.search}`, {
      method: request.method,
      headers,
      body: request.method === 'GET' ? undefined : request.body
    });
  }
};

export class SupportSessionDO {
  constructor(state, env) {
    this.state = state;
    this.env = env;
    this.resetState();
  }

  resetState() {
    this.active = false;
    this.code = null;
    this.clientToken = null;
    this.mode = 'read_only';
    this.clientInfo = null;
    this.createdAt = 0;
    this.expiresAt = 0;
    this.lastSeenAt = 0;
    this.auditCount = 0;
    this.chatMessages = [];
    this.chatSeq = 0;
    this.commandQueue = [];
    this.pollWaiter = null; // { resolve, timer }
    this.pendingRpcs = new Map(); // id -> { resolve, timer }
  }

  isExpired() {
    if (!this.active) return true;
    const now = Date.now();
    if (now > this.expiresAt || now - this.createdAt > MAX_SESSION_LIFETIME_MS) {
      this.closeInternal('session_expired');
      return true;
    }
    return false;
  }

  touchExpiry() {
    const now = Date.now();
    const hardCap = this.createdAt + MAX_SESSION_LIFETIME_MS;
    this.expiresAt = Math.min(now + SESSION_TTL_MS, hardCap);
  }

  closeInternal(reason = 'session_closed') {
    if (this.pollWaiter) {
      clearTimeout(this.pollWaiter.timer);
      const w = this.pollWaiter;
      this.pollWaiter = null;
      w.resolve(jsonResponse({ ok: false, error: reason }, 410));
    }
    for (const [, pending] of this.pendingRpcs.entries()) {
      clearTimeout(pending.timer);
      pending.resolve(jsonResponse({ ok: false, error: reason }, 410));
    }
    this.pendingRpcs.clear();
    this.commandQueue = [];
    this.chatMessages = [];
    this.active = false;
  }

  verifyClient(request) {
    const token = request.headers.get('X-Client-Token') || '';
    return Boolean(this.clientToken && constantTimeEqual(token, this.clientToken));
  }

  async fetch(request) {
    const url = new URL(request.url);
    const action = url.pathname.replace(/^\/+/, '');

    if (action === 'init' && request.method === 'POST') {
      const { code, clientInfo } = await request.json();
      this.closeInternal('replaced');
      this.resetState();

      const now = Date.now();
      const rawMode = String(clientInfo?.mode || 'read_only').toLowerCase();
      this.active = true;
      this.code = code;
      this.clientToken = randomHex(24);
      this.mode = rawMode === 'full' ? 'full' : 'read_only';
      this.clientInfo = {
        hostname: String(clientInfo?.hostname || 'unknown').slice(0, 120),
        username: String(clientInfo?.username || 'unknown').slice(0, 120),
        platform: String(clientInfo?.platform || 'unknown').slice(0, 60),
        engineDir: String(clientInfo?.engineDir || '').slice(0, 300),
        nodeVersion: String(clientInfo?.nodeVersion || '').slice(0, 40)
      };
      this.createdAt = now;
      this.lastSeenAt = now;
      this.expiresAt = now + SESSION_TTL_MS;

      return jsonResponse({
        ok: true,
        code: this.code,
        clientToken: this.clientToken,
        mode: this.mode,
        expiresAt: new Date(this.expiresAt).toISOString(),
        ttlMinutes: Math.round(SESSION_TTL_MS / 60000)
      });
    }

    if (action === 'close' && request.method === 'POST') {
      const isMaintainer = request.headers.get('X-Maintainer-Verified') === '1';
      if (!isMaintainer && !this.verifyClient(request)) {
        return jsonResponse({ ok: false, error: 'unauthorized' }, 401);
      }
      this.closeInternal('closed_by_request');
      return jsonResponse({ ok: true, closed: true });
    }

    if (action === 'status' && request.method === 'GET') {
      const expired = this.isExpired();
      const now = Date.now();
      const lastSeenMsAgo = this.lastSeenAt ? now - this.lastSeenAt : null;
      const connected = !expired && (Boolean(this.pollWaiter) || (lastSeenMsAgo !== null && lastSeenMsAgo < CLIENT_ONLINE_WINDOW_MS));
      return jsonResponse({
        ok: true,
        active: !expired,
        connected,
        code: this.code,
        mode: this.mode,
        clientInfo: this.clientInfo,
        createdAt: this.createdAt ? new Date(this.createdAt).toISOString() : null,
        expiresAt: this.expiresAt ? new Date(this.expiresAt).toISOString() : null,
        lastSeenMsAgo,
        auditCount: this.auditCount,
        chatCount: this.chatMessages.length,
        latestChatSeq: this.chatSeq
      });
    }

    if (this.isExpired()) {
      return jsonResponse({ ok: false, error: 'session_closed_or_expired' }, 410);
    }

    if (action === 'poll' && request.method === 'GET') {
      if (!this.verifyClient(request)) {
        return jsonResponse({ ok: false, error: 'unauthorized_client' }, 401);
      }
      this.lastSeenAt = Date.now();
      this.touchExpiry();

      if (this.commandQueue.length > 0) {
        const commands = this.commandQueue.splice(0, 5);
        return jsonResponse({ ok: true, commands });
      }

      // Replace any stale waiter
      if (this.pollWaiter) {
        clearTimeout(this.pollWaiter.timer);
        this.pollWaiter.resolve(jsonResponse({ ok: true, commands: [] }));
        this.pollWaiter = null;
      }

      return new Promise((resolve) => {
        const timer = setTimeout(() => {
          if (this.pollWaiter && this.pollWaiter.resolve === resolve) {
            this.pollWaiter = null;
          }
          resolve(jsonResponse({ ok: true, commands: [] }));
        }, POLL_TIMEOUT_MS);
        this.pollWaiter = { resolve, timer };
      });
    }

    if (action === 'reply' && request.method === 'POST') {
      if (!this.verifyClient(request)) {
        return jsonResponse({ ok: false, error: 'unauthorized_client' }, 401);
      }
      this.lastSeenAt = Date.now();
      this.touchExpiry();

      let payload;
      try {
        payload = await request.json();
      } catch {
        return jsonResponse({ ok: false, error: 'invalid_json' }, 400);
      }

      const reqId = String(payload?.id || '');
      const pending = this.pendingRpcs.get(reqId);
      if (pending) {
        clearTimeout(pending.timer);
        this.pendingRpcs.delete(reqId);
        pending.resolve(
          jsonResponse({
            ok: Boolean(payload.ok),
            result: payload.result ?? null,
            error: payload.error ?? null
          })
        );
      }
      return jsonResponse({ ok: true });
    }

    if (action === 'chat') {
      const isMaintainer = request.headers.get('X-Maintainer-Verified') === '1';
      const isClient = this.verifyClient(request);
      if (!isMaintainer && !isClient) {
        return jsonResponse({ ok: false, error: 'unauthorized' }, 401);
      }

      if (request.method === 'GET') {
        const after = Math.max(Number(url.searchParams.get('after')) || 0, 0);
        this.touchExpiry();
        const messages = this.chatMessages.filter((m) => m.seq > after);
        return jsonResponse({
          ok: true,
          code: this.code,
          latestSeq: this.chatSeq,
          messages
        });
      }

      if (request.method === 'POST') {
        const raw = await request.text();
        const sizeBytes = new TextEncoder().encode(raw).length;
        if (sizeBytes > MAX_CHAT_TEXT_BYTES) {
          return jsonResponse(
            { ok: false, error: 'payload_too_large', max_bytes: MAX_CHAT_TEXT_BYTES, size_bytes: sizeBytes },
            413
          );
        }
        let payload;
        try {
          payload = JSON.parse(raw);
        } catch {
          return jsonResponse({ ok: false, error: 'invalid_json' }, 400);
        }

        const text = String(payload?.text ?? '');
        if (!text.trim()) {
          return jsonResponse({ ok: false, error: 'missing_text' }, 400);
        }
        const rawKind = String(payload?.kind || 'text').trim().toLowerCase();
        const kind = VALID_CHAT_KINDS.has(rawKind) ? rawKind : 'text';
        const label = String(payload?.label || '').trim().slice(0, 120);
        const sender = isMaintainer ? 'maintainer' : 'client';

        this.chatSeq += 1;
        const entry = {
          id: this.chatSeq,
          seq: this.chatSeq,
          sender,
          kind,
          label,
          text,
          ts: new Date().toISOString()
        };
        this.chatMessages.push(entry);
        if (this.chatMessages.length > MAX_CHAT_MESSAGES) {
          this.chatMessages.splice(0, this.chatMessages.length - MAX_CHAT_MESSAGES);
        }
        this.touchExpiry();
        return jsonResponse({
          ok: true,
          message: entry,
          latestSeq: this.chatSeq
        });
      }

      return jsonResponse({ ok: false, error: 'method_not_allowed' }, 405);
    }

    if (action === 'rpc' && request.method === 'POST') {
      let payload;
      try {
        payload = await request.json();
      } catch {
        return jsonResponse({ ok: false, error: 'invalid_json' }, 400);
      }

      const method = String(payload?.method || '').trim();
      const params = payload?.params && typeof payload.params === 'object' ? payload.params : {};
      const timeoutMs = Math.min(Math.max(Number(payload?.timeoutMs) || 30000, 3000), 55000);

      if (!method) {
        return jsonResponse({ ok: false, error: 'missing_method' }, 400);
      }

      if (method === 'shell_exec' && this.mode !== 'full') {
        return jsonResponse(
          {
            ok: false,
            error: 'permission_denied: session is in read_only mode (client did not authorize shell_exec)'
          },
          403
        );
      }

      const now = Date.now();
      const connected = Boolean(this.pollWaiter) || (now - this.lastSeenAt < CLIENT_ONLINE_WINDOW_MS);
      if (!connected) {
        return jsonResponse({ ok: false, error: 'client_disconnected' }, 503);
      }

      this.touchExpiry();
      this.auditCount += 1;

      const reqId = randomHex(12);
      const cmd = { id: reqId, method, params };

      const rpcPromise = new Promise((resolve) => {
        const timer = setTimeout(() => {
          this.pendingRpcs.delete(reqId);
          resolve(jsonResponse({ ok: false, error: `rpc_timeout_after_${timeoutMs}ms` }, 504));
        }, timeoutMs);
        this.pendingRpcs.set(reqId, { resolve, timer });
      });

      if (this.pollWaiter) {
        clearTimeout(this.pollWaiter.timer);
        const w = this.pollWaiter;
        this.pollWaiter = null;
        w.resolve(jsonResponse({ ok: true, commands: [cmd] }));
      } else {
        this.commandQueue.push(cmd);
      }

      return rpcPromise;
    }

    return jsonResponse({ ok: false, error: 'unknown_action' }, 404);
  }
}

export class ProposalInboxDO {
  constructor(state, env) {
    this.state = state;
    this.env = env;
    this.sql = state.storage.sql;
    this._initSchema();
  }

  _initSchema() {
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS proposals (
        bundle_id TEXT PRIMARY KEY,
        client_alias TEXT NOT NULL,
        base_engine_commit TEXT NOT NULL DEFAULT '',
        engine_branch TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        received_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        proposals_count INTEGER NOT NULL DEFAULT 0,
        summary_json TEXT NOT NULL,
        bundle_json TEXT NOT NULL,
        size_bytes INTEGER NOT NULL DEFAULT 0,
        maintainer_notes TEXT NOT NULL DEFAULT ''
      );
      CREATE INDEX IF NOT EXISTS idx_proposals_status_received
        ON proposals(status, received_at DESC);
    `);
  }

  _pruneExpired() {
    const nowIso = new Date().toISOString();
    this.sql.exec('DELETE FROM proposals WHERE expires_at < ?', nowIso);
  }

  _enforceCap() {
    const row = this.sql.exec('SELECT COUNT(*) AS cnt FROM proposals').one();
    const cnt = Number(row?.cnt || 0);
    if (cnt <= MAX_PROPOSALS_STORED) return;
    const excess = cnt - MAX_PROPOSALS_STORED;
    this.sql.exec(
      `DELETE FROM proposals WHERE bundle_id IN (
         SELECT bundle_id FROM proposals
         ORDER BY CASE status WHEN 'archived' THEN 0 WHEN 'processed' THEN 1 ELSE 2 END ASC,
                  received_at ASC
         LIMIT ?
       )`,
      excess
    );
  }

  async fetch(request) {
    const url = new URL(request.url);
    const parts = url.pathname.replace(/^\/+/, '').split('/');
    const action = parts[0] || '';

    if (action === 'upload' && request.method === 'POST') {
      const rawText = await request.text();
      const sizeBytes = new TextEncoder().encode(rawText).length;
      if (sizeBytes > MAX_PROPOSAL_BODY_BYTES) {
        return jsonResponse(
          { ok: false, error: 'payload_too_large', max_bytes: MAX_PROPOSAL_BODY_BYTES, size_bytes: sizeBytes },
          413
        );
      }
      let payload;
      try {
        payload = JSON.parse(rawText);
      } catch {
        return jsonResponse({ ok: false, error: 'invalid_json' }, 400);
      }

      const manifest = payload?.manifest;
      if (!manifest || typeof manifest !== 'object') {
        return jsonResponse({ ok: false, error: 'missing_manifest' }, 400);
      }
      const bundleId = String(manifest.bundle_id || '').trim();
      const clientAlias = String(manifest.client_alias || '').trim();
      if (!bundleId || !/^[A-Za-z0-9._-]{4,80}$/.test(bundleId)) {
        return jsonResponse({ ok: false, error: 'invalid_bundle_id' }, 400);
      }
      if (!clientAlias || clientAlias.length > 64) {
        return jsonResponse({ ok: false, error: 'invalid_client_alias' }, 400);
      }
      const pa = manifest.privacy_audit;
      const privacyPassed = pa === 'passed' || (pa && typeof pa === 'object' && pa.passed === true);
      if (!privacyPassed) {
        return jsonResponse({ ok: false, error: 'privacy_audit_not_passed' }, 400);
      }

      this._pruneExpired();

      const existingRows = this.sql.exec(
        'SELECT status FROM proposals WHERE bundle_id = ?',
        bundleId
      ).toArray();
      if (existingRows.length > 0 && existingRows[0].status === 'processed') {
        return jsonResponse({ ok: false, error: 'already_processed', bundle_id: bundleId }, 409);
      }

      const now = new Date();
      const receivedAt = now.toISOString();
      const expiresAt = new Date(now.getTime() + PROPOSAL_TTL_DAYS * 86400 * 1000).toISOString();
      const createdAt = String(manifest.created_at || receivedAt).slice(0, 40);
      const baseCommit = String(manifest.base_engine_commit || '').slice(0, 64);
      const engineBranch = String(manifest.engine_branch || '').slice(0, 64);
      const propList = Array.isArray(manifest.proposals) ? manifest.proposals : [];
      const summary = {
        bundle_id: bundleId,
        client_alias: clientAlias,
        base_engine_commit: baseCommit,
        engine_branch: engineBranch,
        created_at: createdAt,
        proposals_count: propList.length,
        proposals: propList.map((p) => ({
          id: String(p?.id || ''),
          slug: String(p?.slug || ''),
          kind: String(p?.kind || ''),
          target_path: String(p?.target_path || ''),
          severity: String(p?.severity || 'medium'),
          occurrences: Number(p?.occurrences || 1),
          fingerprint: String(p?.fingerprint || ''),
          title: String(p?.title || '').slice(0, 140)
        }))
      };

      this.sql.exec(
        `INSERT OR REPLACE INTO proposals (
          bundle_id, client_alias, base_engine_commit, engine_branch,
          created_at, received_at, expires_at, status,
          proposals_count, summary_json, bundle_json, size_bytes, maintainer_notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, '')`,
        bundleId,
        clientAlias,
        baseCommit,
        engineBranch,
        createdAt,
        receivedAt,
        expiresAt,
        propList.length,
        JSON.stringify(summary),
        rawText,
        sizeBytes
      );

      this._enforceCap();

      return jsonResponse({
        ok: true,
        bundle_id: bundleId,
        received_at: receivedAt,
        expires_at: expiresAt,
        proposals_count: propList.length,
        size_bytes: sizeBytes
      });
    }

    if (action === 'list' && request.method === 'GET') {
      this._pruneExpired();
      const statusFilter = String(url.searchParams.get('status') || 'pending').trim().toLowerCase();
      const limit = Math.min(Math.max(Number(url.searchParams.get('limit')) || 50, 1), 200);
      let rows;
      if (statusFilter === 'all') {
        rows = this.sql.exec(
          `SELECT bundle_id, client_alias, base_engine_commit, engine_branch,
                  created_at, received_at, expires_at, status,
                  proposals_count, summary_json, size_bytes, maintainer_notes
           FROM proposals ORDER BY received_at DESC LIMIT ?`,
          limit
        ).toArray();
      } else {
        rows = this.sql.exec(
          `SELECT bundle_id, client_alias, base_engine_commit, engine_branch,
                  created_at, received_at, expires_at, status,
                  proposals_count, summary_json, size_bytes, maintainer_notes
           FROM proposals WHERE status = ? ORDER BY received_at DESC LIMIT ?`,
          statusFilter,
          limit
        ).toArray();
      }
      const items = rows.map((r) => {
        let summary = {};
        try {
          summary = JSON.parse(r.summary_json || '{}');
        } catch {
          summary = {};
        }
        return {
          bundle_id: r.bundle_id,
          client_alias: r.client_alias,
          base_engine_commit: r.base_engine_commit,
          engine_branch: r.engine_branch,
          created_at: r.created_at,
          received_at: r.received_at,
          expires_at: r.expires_at,
          status: r.status,
          proposals_count: r.proposals_count,
          size_bytes: r.size_bytes,
          maintainer_notes: r.maintainer_notes,
          proposals: summary.proposals || []
        };
      });
      return jsonResponse({ ok: true, count: items.length, status_filter: statusFilter, items });
    }

    if (action === 'get' && request.method === 'GET') {
      const bundleId = decodeURIComponent(parts[1] || '');
      if (!bundleId) return jsonResponse({ ok: false, error: 'missing_bundle_id' }, 400);
      const rows = this.sql.exec(
        `SELECT bundle_id, client_alias, base_engine_commit, engine_branch,
                created_at, received_at, expires_at, status,
                proposals_count, bundle_json, size_bytes, maintainer_notes
         FROM proposals WHERE bundle_id = ?`,
        bundleId
      ).toArray();
      if (rows.length === 0) {
        return jsonResponse({ ok: false, error: 'not_found', bundle_id: bundleId }, 404);
      }
      const r = rows[0];
      let bundle = {};
      try {
        bundle = JSON.parse(r.bundle_json);
      } catch {
        bundle = {};
      }
      return jsonResponse({
        ok: true,
        bundle_id: r.bundle_id,
        client_alias: r.client_alias,
        base_engine_commit: r.base_engine_commit,
        engine_branch: r.engine_branch,
        created_at: r.created_at,
        received_at: r.received_at,
        expires_at: r.expires_at,
        status: r.status,
        proposals_count: r.proposals_count,
        size_bytes: r.size_bytes,
        maintainer_notes: r.maintainer_notes,
        bundle
      });
    }

    if (action === 'ack' && request.method === 'POST') {
      const bundleId = decodeURIComponent(parts[1] || '');
      if (!bundleId) return jsonResponse({ ok: false, error: 'missing_bundle_id' }, 400);
      let body = {};
      try {
        body = await request.json();
      } catch {
        body = {};
      }
      const nextStatus = String(body?.status || 'processed').trim().toLowerCase();
      if (!['pending', 'processed', 'archived'].includes(nextStatus)) {
        return jsonResponse({ ok: false, error: 'invalid_status' }, 400);
      }
      const notes = String(body?.notes || '').slice(0, 1000);
      const existing = this.sql.exec('SELECT bundle_id FROM proposals WHERE bundle_id = ?', bundleId).toArray();
      if (existing.length === 0) {
        return jsonResponse({ ok: false, error: 'not_found', bundle_id: bundleId }, 404);
      }
      this.sql.exec(
        'UPDATE proposals SET status = ?, maintainer_notes = ? WHERE bundle_id = ?',
        nextStatus,
        notes,
        bundleId
      );
      return jsonResponse({ ok: true, bundle_id: bundleId, status: nextStatus, maintainer_notes: notes });
    }

    if (action === 'delete' && request.method === 'DELETE') {
      const bundleId = decodeURIComponent(parts[1] || '');
      if (!bundleId) return jsonResponse({ ok: false, error: 'missing_bundle_id' }, 400);
      const existing = this.sql.exec('SELECT bundle_id FROM proposals WHERE bundle_id = ?', bundleId).toArray();
      if (existing.length === 0) {
        return jsonResponse({ ok: false, error: 'not_found', bundle_id: bundleId }, 404);
      }
      this.sql.exec('DELETE FROM proposals WHERE bundle_id = ?', bundleId);
      return jsonResponse({ ok: true, deleted: true, bundle_id: bundleId });
    }

    return jsonResponse({ ok: false, error: 'unknown_action' }, 404);
  }
}
