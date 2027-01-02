import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const BACKEND_HOST = '127.0.0.1';
const BACKEND_PORT = 3016;
const LISTEN_HOST = '127.0.0.1';

// Protezione Broken Pipe e stdin chiuso (ambienti headless / sidecar Antigravity)
if (process.stdout && process.stdout.on) {
    process.stdout.on('error', (err) => { if (err.code === 'EPIPE') return; });
}
if (process.stderr && process.stderr.on) {
    process.stderr.on('error', (err) => { if (err.code === 'EPIPE') return; });
}
if (process.stdin && process.stdin.on) {
    try {
        process.stdin.on('error', () => {});
        process.stdin.resume();
    } catch (_) {}
}

process.on('uncaughtException', (err) => {
    console.error('[SIDECAR BRIDGE] Uncaught Exception:', err);
});
process.on('unhandledRejection', (reason) => {
    console.error('[SIDECAR BRIDGE] Unhandled Rejection:', reason);
});

/**
 * Risolve la porta di ascolto da ANTIGRAVITY_SIDECAR_WEB_PORT, CLI --port, PORT o fallback 3018.
 */
function resolveListenPort() {
    const envSidecarPort = parseInt(process.env.ANTIGRAVITY_SIDECAR_WEB_PORT || '', 10);
    if (Number.isInteger(envSidecarPort) && envSidecarPort > 0 && envSidecarPort <= 65535) {
        return envSidecarPort;
    }

    const args = process.argv.slice(2);
    for (let i = 0; i < args.length; i++) {
        const arg = args[i];
        if (arg.startsWith('--port=')) {
            const p = parseInt(arg.slice('--port='.length), 10);
            if (Number.isInteger(p) && p > 0 && p <= 65535) return p;
        } else if (arg === '--port' && i + 1 < args.length) {
            const p = parseInt(args[i + 1], 10);
            if (Number.isInteger(p) && p > 0 && p <= 65535) return p;
        }
    }

    const envPort = parseInt(process.env.PORT || '', 10);
    if (Number.isInteger(envPort) && envPort > 0 && envPort <= 65535) {
        return envPort;
    }

    return 3018;
}

const LISTEN_PORT = resolveListenPort();

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * Verifica se il backend principale (:3016) risponde su /api/list-docs entro timeoutMs.
 */
function probeBackend3016(timeoutMs = 1000) {
    return new Promise((resolve) => {
        const req = http.get({
            host: BACKEND_HOST,
            port: BACKEND_PORT,
            path: '/api/list-docs',
            timeout: timeoutMs,
            headers: { 'Accept-Encoding': 'identity' }
        }, (res) => {
            res.resume();
            resolve(res.statusCode >= 200 && res.statusCode < 500);
        });

        req.on('timeout', () => {
            req.destroy();
            resolve(false);
        });
        req.on('error', () => {
            resolve(false);
        });
    });
}

function tryStartViaSchtasks(timeoutMs = 3000) {
    return new Promise((resolve) => {
        if (process.platform !== 'win32') {
            resolve(false);
            return;
        }
        let settled = false;
        const finish = (ok) => {
            if (settled) return;
            settled = true;
            resolve(ok);
        };
        try {
            const proc = spawn('schtasks.exe', ['/run', '/tn', 'AntigravityWordServer'], {
                windowsHide: true,
                stdio: 'ignore'
            });
            const timer = setTimeout(() => {
                try { proc.kill(); } catch (_) {}
                finish(false);
            }, timeoutMs);
            proc.on('close', (code) => {
                clearTimeout(timer);
                finish(code === 0);
            });
            proc.on('error', () => {
                clearTimeout(timer);
                finish(false);
            });
        } catch (_) {
            finish(false);
        }
    });
}

function spawnDetachedServer3016() {
    const serverScript = path.join(__dirname, 'server.mjs');
    const childEnv = {
        ...process.env,
        ANTIGRAVITY_SIDECAR_WEB_PORT: String(BACKEND_PORT)
    };
    delete childEnv.PORT;

    const child = spawn(process.execPath, [serverScript], {
        cwd: __dirname,
        env: childEnv,
        detached: true,
        windowsHide: true,
        stdio: 'ignore'
    });
    child.unref();
}

let ensureBackendPromise = null;

/**
 * Garantisce che il backend :3016 sia attivo con single-flight lock contro avvii duplicati.
 */
async function ensureBackend3016() {
    if (await probeBackend3016(1000)) {
        return true;
    }

    if (ensureBackendPromise) {
        return ensureBackendPromise;
    }

    ensureBackendPromise = (async () => {
        const deadline = Date.now() + 8000;

        // 1. Tentativo primario tramite Task Scheduler Windows
        const schtasksStarted = await tryStartViaSchtasks(2500);
        if (schtasksStarted) {
            for (let i = 0; i < 5 && Date.now() < deadline; i++) {
                await sleep(300);
                if (await probeBackend3016(1000)) return true;
            }
        }

        // 2. Fallback: avvio diretto detached di server.mjs su :3016
        if (!(await probeBackend3016(800))) {
            console.log('[SIDECAR BRIDGE] Backend :3016 non attivo; avvio detached di server.mjs...');
            spawnDetachedServer3016();
        }

        while (Date.now() < deadline) {
            if (await probeBackend3016(1000)) {
                console.log('[SIDECAR BRIDGE] Backend :3016 pronto.');
                return true;
            }
            await sleep(250);
        }

        throw new Error('Backend principale 127.0.0.1:3016 non raggiungibile entro 8s');
    })().finally(() => {
        ensureBackendPromise = null;
    });

    return ensureBackendPromise;
}

function setCorsHeaders(res) {
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization, Cache-Control, Last-Event-ID');
}

const GATEWAY_SIDECAR_PREFIX_RE = /^(\/gateway\/v\d+\/sidecars\/(?:[^\/]+%2f[^\/]+|[^\/]+(?:\/(?!(?:api|assets|static|vendor|launcher|excel|pdf|fatturapa|sepa|sqlite|eml|ics|vcf|text|split)(?:\/|$))[^\/.]+(?=\/|$))?)|\/[^\/]+_aux_[^\/]+|\/docx_preview|\/docx_aux_test)(?=\/|$)/i;

function normalizeUpstreamUrl(rawUrl) {
    const input = rawUrl || '/';
    const qIdx = input.indexOf('?');
    const rawPath = qIdx >= 0 ? input.slice(0, qIdx) : input;
    const rawSearch = qIdx >= 0 ? input.slice(qIdx) : '';

    let cleanPath = rawPath.replace(GATEWAY_SIDECAR_PREFIX_RE, '');
    cleanPath = cleanPath.replace(/\/{2,}/g, '/');
    if (!cleanPath || cleanPath === '') cleanPath = '/';

    return {
        cleanPath,
        upstreamPath: cleanPath + rawSearch
    };
}

const activeSockets = new Set();

const bridgeServer = http.createServer(async (req, res) => {
    setCorsHeaders(res);

    if (req.method === 'OPTIONS') {
        res.writeHead(204);
        res.end();
        return;
    }

    const { cleanPath, upstreamPath } = normalizeUpstreamUrl(req.url);
    const cleanPathNoTrail = cleanPath.length > 1 ? cleanPath.replace(/\/+$/, '') : cleanPath;
    const acceptHeader = String(req.headers['accept'] || '').toLowerCase();
    const isSseRoute = cleanPathNoTrail.endsWith('/api/events') || acceptHeader.includes('text/event-stream');
    const NON_SSE_TIMEOUT_MS = cleanPathNoTrail.endsWith('/api/browse-native') ? 130000 : 30000;

    try {
        await ensureBackend3016();
    } catch (err) {
        if (!res.headersSent) {
            res.writeHead(503, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ error: err.message }));
        }
        return;
    }

    // Se il client si è già disconnesso durante l'attesa di ensureBackend3016
    if (req.destroyed || res.destroyed) {
        return;
    }

    const proxyHeaders = { ...req.headers };
    proxyHeaders.host = `${BACKEND_HOST}:${BACKEND_PORT}`;
    proxyHeaders['accept-encoding'] = 'identity';
    proxyHeaders['x-antigravity-sidecar-bridge'] = '1';

    let isSseResponse = isSseRoute;
    let upstreamRes = null;
    let cleanedUp = false;

    const reqOptions = {
        host: BACKEND_HOST,
        port: BACKEND_PORT,
        path: upstreamPath,
        method: req.method,
        headers: proxyHeaders
    };
    if (!isSseRoute) {
        reqOptions.timeout = NON_SSE_TIMEOUT_MS;
    }

    const proxyReq = http.request(reqOptions, (proxyRes) => {
        upstreamRes = proxyRes;
        const contentType = String(proxyRes.headers['content-type'] || '').toLowerCase();
        isSseResponse = isSseResponse || contentType.includes('text/event-stream');

        const respHeaders = { ...proxyRes.headers };
        delete respHeaders['x-frame-options'];
        delete respHeaders['content-security-policy'];
        delete respHeaders['access-control-allow-origin'];
        delete respHeaders['access-control-allow-methods'];
        delete respHeaders['access-control-allow-headers'];
        respHeaders['Access-Control-Allow-Origin'] = '*';
        respHeaders['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS';
        respHeaders['Access-Control-Allow-Headers'] = 'Content-Type, Authorization, Cache-Control, Last-Event-ID';

        if (isSseResponse) {
            proxyReq.setTimeout(0);
            delete respHeaders['content-type'];
            delete respHeaders['cache-control'];
            delete respHeaders['connection'];
            delete respHeaders['x-accel-buffering'];
            delete respHeaders['content-length'];
            delete respHeaders['content-encoding'];
            delete respHeaders['transfer-encoding'];
            respHeaders['Content-Type'] = 'text/event-stream; charset=utf-8';
            respHeaders['Cache-Control'] = 'no-cache, no-transform';
            respHeaders['Connection'] = 'keep-alive';
            respHeaders['X-Accel-Buffering'] = 'no';

            if (req.socket) {
                try {
                    req.socket.setTimeout(0);
                    req.socket.setNoDelay(true);
                    req.socket.setKeepAlive(true, 15000);
                } catch (_) {}
            }
            if (res.socket) {
                try {
                    res.socket.setTimeout(0);
                    res.socket.setNoDelay(true);
                    res.socket.setKeepAlive(true, 15000);
                } catch (_) {}
            }
            if (proxyRes.socket) {
                try {
                    proxyRes.socket.setTimeout(0);
                    proxyRes.socket.setNoDelay(true);
                    proxyRes.socket.setKeepAlive(true, 15000);
                } catch (_) {}
            }
        }

        if (cleanedUp || res.destroyed) {
            if (!proxyRes.destroyed) {
                try { proxyRes.destroy(); } catch (_) {}
            }
            return;
        }

        res.writeHead(proxyRes.statusCode || 200, respHeaders);

        if (isSseResponse) {
            if (typeof res.flushHeaders === 'function') {
                res.flushHeaders();
            }
            let downstreamFinished = false;
            const finishDownstream = () => {
                if (downstreamFinished) return;
                downstreamFinished = true;
                if (!res.writableEnded && !res.destroyed) {
                    try { res.end(); } catch (_) {}
                }
            };
            proxyRes.on('data', (chunk) => {
                if (!res.writableEnded && !res.destroyed) {
                    try {
                        res.write(chunk);
                    } catch (_) {
                        destroyUpstream();
                        finishDownstream();
                    }
                }
            });
            proxyRes.on('end', () => {
                finishDownstream();
            });
            proxyRes.on('aborted', () => {
                destroyUpstream();
                finishDownstream();
            });
            proxyRes.on('close', () => {
                finishDownstream();
            });
            proxyRes.on('error', () => {
                destroyUpstream();
                finishDownstream();
            });
        } else {
            proxyRes.pipe(res);
        }
    });

    const destroyUpstream = () => {
        if (cleanedUp) return;
        cleanedUp = true;
        if (upstreamRes && !upstreamRes.destroyed) {
            try { upstreamRes.destroy(); } catch (_) {}
        }
        if (!proxyReq.destroyed) {
            try { proxyReq.destroy(); } catch (_) {}
        }
    };

    if (!isSseRoute) {
        proxyReq.setTimeout(NON_SSE_TIMEOUT_MS, () => {
            if (isSseResponse) return;
            destroyUpstream();
            if (!res.headersSent) {
                setCorsHeaders(res);
                res.writeHead(504, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ error: `Timeout proxy verso :3016 (${NON_SSE_TIMEOUT_MS}ms)` }));
            } else if (!res.writableEnded) {
                res.destroy();
            }
        });
    }

    req.on('aborted', destroyUpstream);
    req.on('close', () => {
        // In Node 18+/20+, IncomingMessage emette 'close' appena il body della richiesta termina (per GET senza body
        // scatta immediatamente con req.complete === true, prima ancora che il backend :3016 risponda).
        // Non distruggere mai upstream quando req.complete === true e il socket è vivo: la chiusura reale del client
        // su SSE e richieste in volo è gestita da res.on('close') e req.on('aborted').
        if (!req.complete || req.aborted || req.socket?.destroyed) {
            destroyUpstream();
        }
    });
    res.on('close', () => {
        if (isSseRoute || isSseResponse || !res.writableFinished) {
            destroyUpstream();
        }
    });
    res.on('error', destroyUpstream);

    proxyReq.on('error', (err) => {
        const wasCleanedUp = cleanedUp;
        destroyUpstream();
        if (wasCleanedUp || res.destroyed || res.writableEnded) return;
        if (!res.headersSent) {
            setCorsHeaders(res);
            res.writeHead(502, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ error: `Errore proxy verso :3016: ${err.message}` }));
        } else {
            res.destroy();
        }
    });

    const methodUpper = String(req.method || 'GET').toUpperCase();
    const hasRequestBody = Boolean(req.headers['content-length'] || req.headers['transfer-encoding']);
    if ((methodUpper === 'GET' || methodUpper === 'HEAD') && !hasRequestBody) {
        proxyReq.end();
    } else {
        req.pipe(proxyReq);
    }
});

bridgeServer.timeout = 0;

bridgeServer.on('connection', (socket) => {
    activeSockets.add(socket);
    socket.on('close', () => activeSockets.delete(socket));
});

bridgeServer.on('error', (err) => {
    console.error('[SIDECAR BRIDGE] Errore server HTTP:', err);
    process.exit(1);
});

let shuttingDown = false;
function gracefulShutdown(signal) {
    if (shuttingDown) return;
    shuttingDown = true;
    console.log(`[SIDECAR BRIDGE] Ricevuto segnale ${signal}. Chiusura pulita...`);
    bridgeServer.close(() => {
        console.log('[SIDECAR BRIDGE] Bridge HTTP terminato con successo.');
        process.exit(0);
    });
    for (const socket of activeSockets) {
        try { socket.destroy(); } catch (_) {}
    }
    setTimeout(() => {
        process.exit(0);
    }, 3000).unref();
}

process.on('SIGINT', () => gracefulShutdown('SIGINT'));
process.on('SIGTERM', () => gracefulShutdown('SIGTERM'));

bridgeServer.listen(LISTEN_PORT, LISTEN_HOST, () => {
    console.log(`[SIDECAR BRIDGE] In ascolto su http://${LISTEN_HOST}:${LISTEN_PORT} -> proxy verso http://${BACKEND_HOST}:${BACKEND_PORT}`);
});
