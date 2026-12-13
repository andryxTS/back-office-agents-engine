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

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const { pathname } = url;

    if (request.method === 'GET' && pathname === '/health') {
      return jsonResponse({
        ok: true,
        service: 'backoffice-remote-support',
        version: '1.0.0'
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

    const match = pathname.match(/^\/api\/session\/([^/]+)\/(poll|reply|close|status|rpc)$/);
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

    return stub.fetch(`https://do/${action}`, {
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
        auditCount: this.auditCount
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
