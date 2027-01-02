/**
 * Antigravity Sidecar Shared Navigation, Context & Presence Helper
 * Preserves reverse-proxy base paths, maintains a single shared EventSource,
 * and tracks active client presence and viewer context across all suite modules.
 */
(function (global) {
  'use strict';

  var GATEWAY_SIDECAR_PREFIX_RE = /^(\/gateway\/v\d+\/sidecars\/(?:[^\/]+%2f[^\/]+|[^\/]+(?:\/(?!(?:api|assets|static|vendor|launcher|excel|pdf|fatturapa|sepa|sqlite|eml|ics|vcf|text|split)(?:\/|$))[^\/.]+(?=\/|$))?))(?=\/|$)/i;
  var KNOWN_ROUTE_SUFFIX_RE = /\/(?:(?:api|assets|static|vendor)(?:\/.*)?|index\.html|launcher\.html|launcher|excel_editor\.html|excel|pdf_editor\.html|pdf|fatturapa_viewer\.html|fatturapa|sepa_viewer\.html|sepa|sqlite_viewer\.html|sqlite|eml_viewer\.html|eml|ics_viewer\.html|ics|vcf_viewer\.html|vcf|text_editor\.html|text|split_viewer\.html|split|shared_nav\.js)\/?$/i;

  // 1. UNIQUE CLIENT ID (per page/frame load in memory - no shared sessionStorage)
  function generateClientId() {
    try {
      if (typeof global.crypto !== 'undefined' && typeof global.crypto.randomUUID === 'function') {
        return 'c_' + global.crypto.randomUUID().replace(/-/g, '').slice(0, 16);
      }
    } catch (_) {}
    return 'c_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 8);
  }

  var clientId = generateClientId();
  var clientBornAt = Date.now();
  global.__AGY_CLIENT_ID = clientId;

  // 1b. GOOGLE DOCS / SHEETS ID EXTRACTION HELPERS
  function extractDocId(raw) {
    if (!raw) return '';
    var s = String(raw).trim();
    var m = s.match(/\/document\/d\/([a-zA-Z0-9_-]+)/i);
    if (m) return m[1];
    var qm = s.match(/[?&](?:gdoc|doc)=([a-zA-Z0-9_-]+)/i);
    if (qm) return qm[1];
    return s.replace(/^["']|["']$/g, '').trim();
  }

  function extractSheetId(raw) {
    if (!raw) return '';
    var s = String(raw).trim();
    var m = s.match(/\/spreadsheets\/d\/([a-zA-Z0-9_-]+)/i);
    if (m) return m[1];
    var qm = s.match(/[?&](?:gsheet|sheet)=([a-zA-Z0-9_-]+)/i);
    if (qm) return qm[1];
    return s.replace(/^["']|["']$/g, '').trim();
  }

  // 2. PATH RESOLUTION HELPERS
  function getBasePath() {
    var pathname = (global.location && global.location.pathname) ? global.location.pathname : '/';
    var gwMatch = pathname.match(GATEWAY_SIDECAR_PREFIX_RE);
    if (gwMatch) {
      return gwMatch[1].replace(/\/+$/, '');
    }

    var stripped = pathname.replace(KNOWN_ROUTE_SUFFIX_RE, '/');

    if (stripped !== pathname) {
      pathname = stripped;
    } else if (!pathname.endsWith('/')) {
      var lastSlash = pathname.lastIndexOf('/');
      var lastSegment = lastSlash >= 0 ? pathname.slice(lastSlash + 1) : pathname;
      if (lastSegment.indexOf('.') !== -1) {
        pathname = pathname.slice(0, lastSlash + 1);
      }
    }

    if (!pathname.startsWith('/')) pathname = '/' + pathname;
    pathname = pathname.replace(/\/+$/, '');
    return pathname;
  }

  function getApiUrl(relPath) {
    var raw = String(relPath == null ? '' : relPath);
    if (/^https?:\/\//i.test(raw)) {
      return raw;
    }

    var rawOrigin = (global.location && global.location.origin) ? global.location.origin : '';
    var origin = (rawOrigin && rawOrigin !== 'null') ? rawOrigin : '';
    var basePath = getBasePath();

    if (basePath && (raw === basePath || raw.indexOf(basePath + '/') === 0 || raw.indexOf(basePath + '?') === 0)) {
      return origin + raw;
    }

    var clean = raw.replace(/^\/+/, '');
    if (!clean) {
      return origin + (basePath ? basePath + '/' : '/');
    }
    return origin + basePath + '/' + clean;
  }

  function getPageUrl(relPath) {
    return getApiUrl(relPath);
  }

  function getSearchParams() {
    try {
      if (global.location && typeof global.location.search === 'string') {
        if (typeof global.URLSearchParams !== 'undefined') {
          return new global.URLSearchParams(global.location.search);
        }
        return {
          get: function (key) {
            var m = new RegExp('(?:^|[?&])' + encodeURIComponent(key) + '=([^&#]*)').exec(global.location.search);
            return m ? decodeURIComponent(m[1].replace(/\+/g, ' ')) : null;
          }
        };
      }
    } catch (_) {}
    return { get: function () { return null; } };
  }

  // 3. CONTEXT RESOLUTION
  function resolveContext() {
    var initCtx = (global.__AGY_INITIAL_CONTEXT && typeof global.__AGY_INITIAL_CONTEXT === 'object')
      ? global.__AGY_INITIAL_CONTEXT
      : {};

    var params = getSearchParams();

    // a) File: initCtx -> query params -> INITIAL_*_FILENAME globals
    var file = initCtx.file ||
      params.get('file') ||
      params.get('docx') ||
      params.get('xlsx') ||
      params.get('pdf') ||
      params.get('eml') ||
      params.get('ics') ||
      params.get('vcf') ||
      params.get('text') ||
      '';

    if (!file) {
      file = global.INITIAL_DOCX_FILENAME ||
             global.INITIAL_XLSX_FILENAME ||
             global.INITIAL_PDF_FILENAME ||
             global.INITIAL_FATTURAPA_FILENAME ||
             global.INITIAL_SQLITE_FILENAME ||
             global.INITIAL_SEPA_FILENAME ||
             global.INITIAL_EML_FILENAME ||
             global.INITIAL_ICS_FILENAME ||
             global.INITIAL_VCF_FILENAME ||
             global.INITIAL_TEXT_FILENAME ||
             '';
    }

    // a2) Google Docs / Sheets Cloud params & IDs
    var rawDocId = params.get('gdoc') ||
      params.get('doc') ||
      initCtx.docId ||
      (initCtx.view === 'gdoc' ? initCtx.file : '') ||
      global.INITIAL_GDOC_ID ||
      '';
    var docId = extractDocId(rawDocId);

    var allowSheetParamAsCloud = (!file && !params.get('file') && !params.get('xlsx')) || initCtx.view === 'gsheet' || params.get('view') === 'gsheet';
    var rawSheetId = params.get('gsheet') ||
      (allowSheetParamAsCloud ? params.get('sheet') : '') ||
      initCtx.sheetId ||
      (initCtx.view === 'gsheet' ? initCtx.file : '') ||
      global.INITIAL_GSHEET_ID ||
      '';
    var sheetId = extractSheetId(rawSheetId);

    var isCloud = Boolean(initCtx.isCloud);
    var title = initCtx.title || params.get('title') || global.INITIAL_TITLE || '';

    if (docId || initCtx.view === 'gdoc' || params.get('view') === 'gdoc') {
      isCloud = true;
      if (!docId && file) docId = extractDocId(file);
      file = docId;
    } else if (sheetId || initCtx.view === 'gsheet' || params.get('view') === 'gsheet') {
      isCloud = true;
      if (!sheetId && file) sheetId = extractSheetId(file);
      file = sheetId;
    }

    // b) Split files
    var left = initCtx.left || params.get('left') || global.INITIAL_LEFT_FILE || '';
    var right = initCtx.right || params.get('right') || global.INITIAL_RIGHT_FILE || '';

    // c) Table (sqlite viewer)
    var table = initCtx.table || params.get('table') || '';

    // d) Embed flag: ONLY explicit initCtx.embed or URL query param (never self !== top)
    var embed = false;
    if (typeof initCtx.embed !== 'undefined') {
      embed = Boolean(initCtx.embed);
    } else {
      var embedParam = params.get('embed');
      embed = (embedParam === '1' || embedParam === 'true');
    }

    // e) View deduction
    var view = initCtx.view || params.get('view') || '';
    var pathname = (global.location && global.location.pathname) ? global.location.pathname.toLowerCase() : '';

    if (!view) {
      if (docId || params.get('gdoc') || params.get('doc')) {
        view = 'gdoc';
      } else if (sheetId || params.get('gsheet') || (allowSheetParamAsCloud && params.get('sheet'))) {
        view = 'gsheet';
      } else if (left || right || pathname.indexOf('split') !== -1) {
        view = 'split';
      } else if (params.get('view') === 'launcher' || pathname.indexOf('launcher') !== -1) {
        view = 'launcher';
      } else {
        var testFile = String(file || '').toLowerCase();
        if (testFile.endsWith('.docx') || testFile.endsWith('.doc') || pathname.indexOf('index.html') !== -1) {
          view = 'docx';
        } else if (testFile.endsWith('.xlsx') || testFile.endsWith('.csv') || pathname.indexOf('excel') !== -1) {
          view = 'excel';
        } else if (testFile.endsWith('.pdf') || pathname.indexOf('pdf') !== -1) {
          view = 'pdf';
        } else if (testFile.indexOf('pain.001') !== -1 || testFile.indexOf('sepa') !== -1 || pathname.indexOf('sepa') !== -1) {
          view = 'sepa';
        } else if (testFile.endsWith('.p7m') || testFile.endsWith('.xml') || pathname.indexOf('fatturapa') !== -1) {
          view = 'fatturapa';
        } else if (testFile.endsWith('.sqlite') || testFile.endsWith('.db') || pathname.indexOf('sqlite') !== -1) {
          view = 'sqlite';
        } else if (testFile.endsWith('.eml') || pathname.indexOf('eml') !== -1) {
          view = 'eml';
        } else if (testFile.endsWith('.ics') || pathname.indexOf('ics') !== -1) {
          view = 'ics';
        } else if (testFile.endsWith('.vcf') || pathname.indexOf('vcf') !== -1) {
          view = 'vcf';
        } else if (testFile.endsWith('.md') || testFile.endsWith('.markdown') || testFile.endsWith('.txt') || pathname.indexOf('text_editor') !== -1 || pathname.endsWith('/text')) {
          view = 'text';
        } else if (global.INITIAL_DOCX_FILENAME) {
          view = 'docx';
        } else if (global.INITIAL_XLSX_FILENAME) {
          view = 'excel';
        } else if (global.INITIAL_PDF_FILENAME) {
          view = 'pdf';
        } else if (global.INITIAL_FATTURAPA_FILENAME) {
          view = 'fatturapa';
        } else if (global.INITIAL_SEPA_FILENAME) {
          view = 'sepa';
        } else if (global.INITIAL_SQLITE_FILENAME) {
          view = 'sqlite';
        } else if (global.INITIAL_EML_FILENAME) {
          view = 'eml';
        } else if (global.INITIAL_ICS_FILENAME) {
          view = 'ics';
        } else if (global.INITIAL_VCF_FILENAME) {
          view = 'vcf';
        } else if (global.INITIAL_TEXT_FILENAME) {
          view = 'text';
        } else if (pathname === '/' || pathname.endsWith('/')) {
          view = file ? 'docx' : 'launcher';
        }
      }
    }

    if (view === 'gdoc') {
      isCloud = true;
      if (!docId && file) docId = extractDocId(file);
      file = docId;
    } else if (view === 'gsheet') {
      isCloud = true;
      if (!sheetId && file) sheetId = extractSheetId(file);
      file = sheetId;
    }

    var visible = true;
    var focused = false;
    if (typeof global.document !== 'undefined') {
      visible = (typeof isCurrentlyVisible === 'function') ? isCurrentlyVisible() : (global.document.visibilityState !== 'hidden');
      focused = (typeof hasFocusNow === 'function') ? hasFocusNow() : ((typeof global.document.hasFocus === 'function') ? global.document.hasFocus() : false);
    }

    return {
      clientId: clientId,
      view: String(view || ''),
      file: String(file || ''),
      fullPath: String(initCtx.fullPath || ''),
      resolvedPath: String(initCtx.resolvedPath || ''),
      mtimeMs: (typeof initCtx.mtimeMs === 'number' && isFinite(initCtx.mtimeMs)) ? initCtx.mtimeMs : null,
      size: (typeof initCtx.size === 'number' && isFinite(initCtx.size)) ? initCtx.size : null,
      left: String(left || ''),
      right: String(right || ''),
      table: String(table || ''),
      docId: String(docId || ''),
      sheetId: String(sheetId || ''),
      isCloud: Boolean(isCloud),
      title: String(title || ''),
      embed: Boolean(embed),
      visible: Boolean(visible),
      focused: Boolean(focused)
    };
  }

  var currentContext = resolveContext();

  function updateResolvedContext() {
    var fresh = resolveContext();
    for (var k in fresh) {
      if (Object.prototype.hasOwnProperty.call(fresh, k)) {
        if (!currentContext.__patched || !currentContext.__patched[k]) {
          currentContext[k] = fresh[k];
        }
      }
    }
    return currentContext;
  }

  function updateContext(patch) {
    if (patch && typeof patch === 'object') {
      if (!currentContext.__patched) {
        currentContext.__patched = {};
      }
      var fileChanged = Object.prototype.hasOwnProperty.call(patch, 'file') &&
        normalizeFilePath(patch.file) !== normalizeFilePath(currentContext.file);
      if (fileChanged) {
        if (!Object.prototype.hasOwnProperty.call(patch, 'fullPath')) {
          currentContext.fullPath = '';
          currentContext.__patched.fullPath = true;
        }
        if (!Object.prototype.hasOwnProperty.call(patch, 'resolvedPath')) {
          currentContext.resolvedPath = String(patch.file || '');
          currentContext.__patched.resolvedPath = true;
        }
        if (!Object.prototype.hasOwnProperty.call(patch, 'mtimeMs')) {
          currentContext.mtimeMs = null;
          currentContext.__patched.mtimeMs = true;
        }
        if (!Object.prototype.hasOwnProperty.call(patch, 'size')) {
          currentContext.size = null;
          currentContext.__patched.size = true;
        }
      }
      for (var k in patch) {
        if (Object.prototype.hasOwnProperty.call(patch, k)) {
          currentContext[k] = patch[k];
          currentContext.__patched[k] = true;
        }
      }
      if (currentContext.docId && !currentContext.file && currentContext.view === 'gdoc') {
        currentContext.file = currentContext.docId;
      }
      if (currentContext.sheetId && !currentContext.file && currentContext.view === 'gsheet') {
        currentContext.file = currentContext.sheetId;
      }
    }
    sendPresence('update', patch);
    return currentContext;
  }

  global.__AGY_UPDATE_CONTEXT = updateContext;

  // 4. PRESENCE & LIFECYCLE TRACKING
  var leaveSent = false;
  var sseReconnectTimer = null;
  var sseReconnectAttempts = 0;
  var SSE_BACKOFF_STEPS_MS = [1500, 3000, 5000, 8000, 10000];
  var sseStatus = 'offline';
  var sseStatusListeners = [];
  var sseEverConnected = false;
  var sseListeners = [];
  var rawSseListeners = [];
  var pendingCheckInFlight = false;
  var visibilityWakeListeners = [];
  var fileWatchers = [];

  function notifyWakeListeners(reason, opts) {
    for (var i = 0; i < visibilityWakeListeners.length; i++) {
      try {
        visibilityWakeListeners[i](reason || 'wake', opts || {});
      } catch (_) {}
    }
  }

  function onWake(callback) {
    if (typeof callback !== 'function') return function () {};
    visibilityWakeListeners.push(callback);
    return function unsubscribeWake() {
      for (var i = visibilityWakeListeners.length - 1; i >= 0; i--) {
        if (visibilityWakeListeners[i] === callback) {
          visibilityWakeListeners.splice(i, 1);
        }
      }
    };
  }

  function setSseStatus(nextStatus) {
    var normalized = String(nextStatus || 'offline');
    if (sseStatus === normalized) return;
    sseStatus = normalized;
    for (var i = 0; i < sseStatusListeners.length; i++) {
      try {
        sseStatusListeners[i](sseStatus);
      } catch (_) {}
    }
  }

  function getSseStatus() {
    if (global.__AGY_SSE && global.__AGY_SSE.readyState === 1) {
      return 'connected';
    }
    return sseStatus;
  }

  function onSseStatus(callback) {
    if (typeof callback !== 'function') {
      return function () {};
    }
    sseStatusListeners.push(callback);
    try {
      callback(getSseStatus());
    } catch (_) {}
    return function unsubscribeStatus() {
      for (var i = sseStatusListeners.length - 1; i >= 0; i--) {
        if (sseStatusListeners[i] === callback) {
          sseStatusListeners.splice(i, 1);
        }
      }
    };
  }

  function isHiddenOrCollapsed() {
    var docHidden = false;
    if (typeof global.document !== 'undefined') {
      docHidden = Boolean(global.document.hidden || global.document.visibilityState === 'hidden');
    }
    var w = typeof global.innerWidth === 'number' ? global.innerWidth : 1024;
    var h = typeof global.innerHeight === 'number' ? global.innerHeight : 768;
    return docHidden || w <= 10 || h <= 10;
  }

  function isVisibleAndExpanded() {
    var docVisible = true;
    if (typeof global.document !== 'undefined') {
      docVisible = !global.document.hidden && global.document.visibilityState !== 'hidden';
    }
    var w = typeof global.innerWidth === 'number' ? global.innerWidth : 1024;
    var h = typeof global.innerHeight === 'number' ? global.innerHeight : 768;
    return docVisible && w > 20 && h > 20;
  }

  var wasHiddenOrCollapsed = isHiddenOrCollapsed();
  var sseInitializedOnce = false;

  // Anti-Ghost Level 1: rAF Watchdog, IntersectionObserver & Heartbeat state
  var lastRafAt = Date.now();
  var rafPaused = false;
  var bodyIntersecting = null;
  var lastReportedVisible = null;
  var lastHeartbeatSentAt = 0;
  var HEARTBEAT_INTERVAL_MS = 3000;
  var WATCHDOG_TICK_MS = 1000;
  var presenceWatchdogsStarted = false;
  var currentEditorState = null;
  var currentDirtyState = { isDirty: false, hasDraft: false, draftPendingSync: false };
  var lastServerBootId = null;
  var editorStateTimer = null;

  function hasFocusNow() {
    try {
      if (typeof global.document !== 'undefined' && typeof global.document.hasFocus === 'function') {
        return Boolean(global.document.hasFocus());
      }
    } catch (_) {}
    return false;
  }

  function isRafAlive() {
    return (Date.now() - lastRafAt) < 2500;
  }

  function isCurrentlyVisible() {
    var rafAlive = isRafAlive();
    var intersecting = bodyIntersecting !== false;
    return rafAlive && !isHiddenOrCollapsed() && intersecting;
  }

  function rafLoop() {
    lastRafAt = Date.now();
    if (rafPaused || lastReportedVisible === false) {
      if (!isHiddenOrCollapsed() && bodyIntersecting !== false) {
        rafPaused = false;
        lastReportedVisible = true;
        currentContext.visible = true;
        currentContext.focused = hasFocusNow();
        sendPresence('update', { visible: true, rafAlive: true, focused: currentContext.focused });
        if (!global.__AGY_SSE || global.__AGY_SSE.readyState === 2) {
          getSse();
        }
        notifyWakeListeners('raf_resume');
      }
    }
    if (typeof global.requestAnimationFrame === 'function') {
      global.requestAnimationFrame(rafLoop);
    }
  }

  var intersectionObs = null;
  function initIntersectionObserver() {
    if (typeof global.IntersectionObserver !== 'function' || typeof global.document === 'undefined') {
      return;
    }
    try {
      if (intersectionObs) return;
      intersectionObs = new global.IntersectionObserver(function (entries) {
        if (!entries || !entries.length) return;
        var entry = entries[entries.length - 1];
        var isIntersecting = Boolean(entry.isIntersecting);
        var wasNotIntersecting = (bodyIntersecting === false);
        bodyIntersecting = isIntersecting;

        if (!isIntersecting) {
          pauseSse(false);
        } else {
          lastRafAt = Date.now();
          if (!isHiddenOrCollapsed()) {
            var woke = wasNotIntersecting || lastReportedVisible === false || rafPaused;
            lastReportedVisible = true;
            rafPaused = false;
            currentContext.visible = true;
            currentContext.focused = hasFocusNow();
            sendPresence('update', { visible: true, rafAlive: true, focused: currentContext.focused });
            if (!global.__AGY_SSE || global.__AGY_SSE.readyState === 2) {
              getSse();
            }
            if (woke) {
              notifyWakeListeners('intersection');
            }
          }
        }
      }, { threshold: 0 });

      var target = global.document.body || global.document.documentElement;
      if (target) {
        intersectionObs.observe(target);
      } else if (typeof global.document.addEventListener === 'function') {
        global.document.addEventListener('DOMContentLoaded', function () {
          var t = global.document.body || global.document.documentElement;
          if (t && intersectionObs) {
            try { intersectionObs.observe(t); } catch (_) {}
          }
        }, { once: true });
      }
    } catch (_) {}
  }

  function isEmbedSseDelegated() {
    if (!currentContext || !currentContext.embed) return false;
    var v = String(currentContext.view || '').toLowerCase();
    return v !== 'docx' && v !== 'gdoc' && v !== 'excel' && v !== 'gsheet' && v !== 'text';
  }

  var watchdogTimer = null;
  function startWatchdog() {
    if (watchdogTimer) return;
    lastHeartbeatSentAt = Date.now();
    watchdogTimer = global.setInterval(function () {
      var now = Date.now();
      var rafAlive = isRafAlive();
      var currentlyVisible = rafAlive && !isHiddenOrCollapsed() && bodyIntersecting !== false;

      if (!currentlyVisible) {
        if (lastReportedVisible !== false || global.__AGY_SSE) {
          rafPaused = !rafAlive;
          pauseSse(rafAlive);
        }
        return;
      }

      // currentlyVisible === true
      if (lastReportedVisible === false) {
        lastReportedVisible = true;
        rafPaused = false;
        currentContext.visible = true;
        currentContext.focused = hasFocusNow();
        sendPresence('update', { visible: true, rafAlive: true, focused: currentContext.focused });
        if (!isEmbedSseDelegated() && (!global.__AGY_SSE || global.__AGY_SSE.readyState === 2)) {
          getSse();
        }
        notifyWakeListeners('watchdog_visible');
      }

      if (isEmbedSseDelegated()) {
        return;
      }

      if (now - lastHeartbeatSentAt >= HEARTBEAT_INTERVAL_MS) {
        lastHeartbeatSentAt = now;
        currentContext.visible = true;
        currentContext.focused = hasFocusNow();
        sendPresence('heartbeat', { visible: true, focused: currentContext.focused, rafAlive: true });
      }

      // Self-healing SSE: se la pagina è visibile ma lo stream SSE risulta chiuso senza timer di riconnessione, riavvia subito
      if ((!global.__AGY_SSE || global.__AGY_SSE.readyState === 2) && !sseReconnectTimer) {
        scheduleSseReconnect();
      }
    }, WATCHDOG_TICK_MS);
  }

  function startPresenceWatchdogs() {
    if (presenceWatchdogsStarted) return;
    presenceWatchdogsStarted = true;

    if (isCurrentlyVisible()) {
      lastReportedVisible = true;
    }

    if (typeof global.requestAnimationFrame === 'function') {
      global.requestAnimationFrame(rafLoop);
    }
    initIntersectionObserver();
    startWatchdog();
  }

  function sendPresence(action, extraPatch) {
    var act = action || 'update';
    if (act === 'leave') {
      if (leaveSent) return;
      leaveSent = true;
    }

    // Refresh dynamic visibility and focus
    if (typeof global.document !== 'undefined') {
      currentContext.visible = isCurrentlyVisible();
      currentContext.focused = hasFocusNow();
    }

    var payload = {
      action: act,
      clientId: currentContext.clientId,
      clientBornAt: clientBornAt,
      view: currentContext.view || '',
      file: currentContext.file || '',
      left: currentContext.left || '',
      right: currentContext.right || '',
      table: currentContext.table || '',
      docId: currentContext.docId || '',
      sheetId: currentContext.sheetId || '',
      isCloud: Boolean(currentContext.isCloud),
      title: currentContext.title || '',
      embed: Boolean(currentContext.embed),
      visible: Boolean(currentContext.visible),
      focused: Boolean(currentContext.focused),
      timestamp: Date.now()
    };

    if (currentEditorState !== null) {
      payload.editorState = currentEditorState;
    }
    if (currentDirtyState.isDirty || currentDirtyState.hasDraft || currentDirtyState.draftPendingSync || (extraPatch && (extraPatch.isDirty !== undefined || extraPatch.hasDraft !== undefined || extraPatch.draftPendingSync !== undefined))) {
      payload.isDirty = Boolean(currentDirtyState.isDirty);
      payload.hasDraft = Boolean(currentDirtyState.hasDraft);
      payload.draftPendingSync = Boolean(currentDirtyState.draftPendingSync);
    }

    if (extraPatch && typeof extraPatch === 'object') {
      for (var k in extraPatch) {
        if (Object.prototype.hasOwnProperty.call(extraPatch, k)) {
          payload[k] = extraPatch[k];
          if (k === 'visible') {
            currentContext.visible = Boolean(extraPatch[k]);
          }
          if (k === 'focused') {
            currentContext.focused = Boolean(extraPatch[k]);
          }
          if (k === 'docId') currentContext.docId = String(extraPatch[k]);
          if (k === 'sheetId') currentContext.sheetId = String(extraPatch[k]);
          if (k === 'isCloud') currentContext.isCloud = Boolean(extraPatch[k]);
          if (k === 'title') currentContext.title = String(extraPatch[k]);
          if (k === 'isDirty') currentDirtyState.isDirty = Boolean(extraPatch[k]);
          if (k === 'hasDraft') currentDirtyState.hasDraft = Boolean(extraPatch[k]);
          if (k === 'draftPendingSync') currentDirtyState.draftPendingSync = Boolean(extraPatch[k]);
          if (k === 'editorState') currentEditorState = extraPatch[k];
        }
      }
    }

    var url = getApiUrl('api/client-presence');

    if (act === 'leave') {
      var sent = false;
      try {
        if (typeof global.navigator !== 'undefined' && typeof global.navigator.sendBeacon === 'function' && typeof global.Blob !== 'undefined') {
          var blob = new global.Blob([JSON.stringify(payload)], { type: 'application/json' });
          sent = global.navigator.sendBeacon(url, blob);
        }
      } catch (_) {
        sent = false;
      }

      if (!sent) {
        try {
          if (typeof global.fetch === 'function') {
            global.fetch(url, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(payload),
              keepalive: true
            }).catch(function () {});
          }
        } catch (_) {}
      }
      return;
    }

    // act === 'update' || act === 'heartbeat'
    try {
      if (typeof global.fetch === 'function') {
        global.fetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
          keepalive: true
        }).catch(function () {});
      }
    } catch (_) {}
  }

  // 5. LIFECYCLE LISTENERS
  function clearSseReconnectTimer() {
    if (sseReconnectTimer) {
      global.clearTimeout(sseReconnectTimer);
      sseReconnectTimer = null;
    }
  }

  function pauseSse(rafAliveVal) {
    clearSseReconnectTimer();
    sseReconnectAttempts = 0;
    var sse = global.__AGY_SSE;
    if (sse) {
      try {
        sse.close();
      } catch (_) {}
      global.__AGY_SSE = null;
    }
    setSseStatus('offline');
    lastReportedVisible = false;
    currentContext.visible = false;
    sendPresence('update', {
      visible: false,
      rafAlive: rafAliveVal !== undefined ? Boolean(rafAliveVal) : false
    });
  }

  function closeSse() {
    clearSseReconnectTimer();
    sseReconnectAttempts = 0;
    var sse = global.__AGY_SSE;
    if (sse) {
      try {
        sse.close();
      } catch (_) {}
      global.__AGY_SSE = null;
    }
    setSseStatus('offline');
    sendPresence('leave');
  }

  function checkPendingNavigate() {
    if (pendingCheckInFlight || isHiddenOrCollapsed() || typeof global.fetch !== 'function') {
      return;
    }
    pendingCheckInFlight = true;
    try {
      global.fetch(getApiUrl('api/pending-navigate?consume=1'), {
        method: 'GET',
        cache: 'no-store'
      }).then(function (res) {
        if (!res || !res.ok) return null;
        return res.json();
      }).then(function (data) {
        if (data && data.pending) {
          handleNavigatePayload(data.pending);
        }
      }).catch(function () {}).finally(function () {
        pendingCheckInFlight = false;
      });
    } catch (_) {
      pendingCheckInFlight = false;
    }
  }

  function handleVisibilityOrSizeChange() {
    if (typeof global.document !== 'undefined') {
      currentContext.visible = global.document.visibilityState !== 'hidden';
      currentContext.focused = (typeof global.document.hasFocus === 'function') ? global.document.hasFocus() : false;
    }

    if (isHiddenOrCollapsed()) {
      wasHiddenOrCollapsed = true;
      closeSse();
      return;
    }

    if (isVisibleAndExpanded()) {
      var sseClosed = sseInitializedOnce && (!global.__AGY_SSE || global.__AGY_SSE.readyState === 2);
      if (wasHiddenOrCollapsed || sseClosed) {
        wasHiddenOrCollapsed = false;
        leaveSent = false;
        lastRafAt = Date.now();
        rafPaused = false;
        lastReportedVisible = true;
        sendPresence('update');
        getSse();
        checkPendingNavigate();
        notifyWakeListeners('visibility_expand');
      }
    }
  }

  if (typeof global.addEventListener === 'function') {
    global.addEventListener('pageshow', function (event) {
      leaveSent = false;
      if (isHiddenOrCollapsed()) {
        wasHiddenOrCollapsed = true;
        closeSse();
        return;
      }
      lastRafAt = Date.now();
      rafPaused = false;
      if (event && event.persisted) {
        // Restored from bfcache
        wasHiddenOrCollapsed = false;
        lastReportedVisible = true;
        if (typeof global.document !== 'undefined') {
          currentContext.visible = global.document.visibilityState !== 'hidden';
          currentContext.focused = (typeof global.document.hasFocus === 'function') ? global.document.hasFocus() : false;
        }
        sendPresence('update');
        getSse();
        checkPendingNavigate();
        notifyWakeListeners('pageshow_bfcache');
      }
    });

    global.addEventListener('pagehide', function () {
      closeSse();
    });

    global.addEventListener('beforeunload', function () {
      closeSse();
    });

    if (typeof global.document !== 'undefined' && typeof global.document.addEventListener === 'function') {
      global.document.addEventListener('visibilitychange', function () {
        if (typeof global.document !== 'undefined') {
          currentContext.visible = global.document.visibilityState !== 'hidden';
          currentContext.focused = (typeof global.document.hasFocus === 'function') ? global.document.hasFocus() : false;
        }
        if (global.document && global.document.hidden) {
          wasHiddenOrCollapsed = true;
          closeSse();
          return;
        }
        lastRafAt = Date.now();
        rafPaused = false;
        var wasHidden = wasHiddenOrCollapsed;
        handleVisibilityOrSizeChange();
        if (!wasHidden && !isHiddenOrCollapsed()) {
          sendPresence('update');
          if (!global.__AGY_SSE || global.__AGY_SSE.readyState === 2) {
            getSse();
          }
          notifyWakeListeners('visibilitychange');
        }
      });

      global.document.addEventListener('freeze', function () {
        rafPaused = true;
        pauseSse(false);
      });

      global.document.addEventListener('resume', function () {
        lastRafAt = Date.now();
        rafPaused = false;
        if (!isHiddenOrCollapsed() && bodyIntersecting !== false) {
          lastReportedVisible = true;
          currentContext.visible = true;
          currentContext.focused = hasFocusNow();
          sendPresence('update', { visible: true, rafAlive: true, focused: currentContext.focused });
          if (!global.__AGY_SSE || global.__AGY_SSE.readyState === 2) {
            getSse();
          }
          notifyWakeListeners('resume');
        }
        if (typeof global.requestAnimationFrame === 'function') {
          global.requestAnimationFrame(rafLoop);
        }
      });
    }

    global.addEventListener('resize', function () {
      handleVisibilityOrSizeChange();
    });

    global.addEventListener('focus', function () {
      currentContext.focused = true;
      currentContext.visible = !isHiddenOrCollapsed();
      if (!isHiddenOrCollapsed()) {
        lastRafAt = Date.now();
        rafPaused = false;
        lastReportedVisible = true;
        sendPresence('update');
        if (!global.__AGY_SSE || global.__AGY_SSE.readyState === 2) {
          getSse();
        }
        notifyWakeListeners('focus');
      }
    });

    global.addEventListener('message', function (event) {
      var data = event && event.data;
      if (data && typeof data === 'object' && data.type === 'agy-check-freshness') {
        notifyWakeListeners(data.reason || 'parent_message', { force: Boolean(data.force) });
      }
    });

    global.addEventListener('blur', function () {
      currentContext.focused = false;
      if (!isHiddenOrCollapsed()) {
        sendPresence('update', { focused: false });
      }
    });

    if (typeof global.document !== 'undefined' && typeof global.document.addEventListener === 'function') {
      var lastInteractSentAt = 0;
      var notifyUserInteraction = function () {
        if (isHiddenOrCollapsed()) return;
        var nowMs = Date.now();
        if (nowMs - lastInteractSentAt < 800) return;
        lastInteractSentAt = nowMs;
        sendPresence('interact', { userAction: true, lastUserEventAt: nowMs });
      };
      global.document.addEventListener('pointerdown', notifyUserInteraction, { passive: true, capture: true });
      global.document.addEventListener('keydown', notifyUserInteraction, { passive: true, capture: true });
      global.document.addEventListener('wheel', notifyUserInteraction, { passive: true, capture: true });
    }
  }

  // ResizeObserver per rilevare immediatamente iframe nascosti 0x0 / display:none in Antigravity
  if (typeof global.ResizeObserver === 'function' && typeof global.document !== 'undefined') {
    try {
      var layoutObserver = new global.ResizeObserver(function () {
        handleVisibilityOrSizeChange();
      });
      if (global.document.documentElement) {
        layoutObserver.observe(global.document.documentElement);
      }
      if (global.document.body) {
        layoutObserver.observe(global.document.body);
      } else if (typeof global.document.addEventListener === 'function') {
        global.document.addEventListener('DOMContentLoaded', function () {
          if (global.document.body) {
            layoutObserver.observe(global.document.body);
          }
          handleVisibilityOrSizeChange();
        }, { once: true });
      }
    } catch (_) {}
  }

  // 6. SSE & NAVIGATION BROADCASTS
  function parseSsePayload(rawData) {
    if (!rawData) return null;
    if (typeof rawData === 'object') return rawData;
    try {
      return JSON.parse(rawData);
    } catch (_) {
      return null;
    }
  }

  function normalizeTargetPath(p) {
    return String(p || '').trim().replace(/\\/g, '/').replace(/^\.\//, '');
  }

  function isTargetAlreadyActive(payload) {
    if (!payload) return true;
    updateResolvedContext();
    if (payload.gdoc) {
      var cleanGdoc = extractDocId(payload.gdoc);
      if (currentContext.view === 'gdoc' && (currentContext.docId === cleanGdoc || currentContext.file === cleanGdoc)) {
        return true;
      }
      return false;
    }
    if (payload.gsheet) {
      var cleanGsheet = extractSheetId(payload.gsheet);
      if (currentContext.view === 'gsheet' && (currentContext.sheetId === cleanGsheet || currentContext.file === cleanGsheet)) {
        return true;
      }
      return false;
    }
    if (payload.mode === 'split' || payload.view === 'split' || (payload.left && payload.right)) {
      var targetLeft = normalizeTargetPath(payload.left);
      var targetRight = normalizeTargetPath(payload.right);
      if (currentContext.view === 'split' && targetLeft && targetRight) {
        if (normalizeTargetPath(currentContext.left) === targetLeft &&
            normalizeTargetPath(currentContext.right) === targetRight) {
          return true;
        }
      }
      return false;
    }
    if (payload.launcher || (payload.view === 'launcher' && !payload.path && !payload.file)) {
      return currentContext.view === 'launcher';
    }
    var pendingPath = normalizeTargetPath(payload.path || payload.file);
    if (pendingPath && currentContext.view !== 'launcher' && currentContext.view !== 'split') {
      var activeFile = normalizeTargetPath(currentContext.file);
      if (activeFile && activeFile === pendingPath) {
        if (payload.view && String(payload.view).trim().toLowerCase() !== String(currentContext.view || '').trim().toLowerCase()) {
          return false;
        }
        return true;
      }
    }
    return false;
  }

  function handleNavigatePayload(payload) {
    if (!payload) return;
    if (isTargetAlreadyActive(payload)) return;
    var targetUrl = payload.url || payload.targetUrl;
    if (!targetUrl && payload.gdoc) {
      targetUrl = '?gdoc=' + encodeURIComponent(extractDocId(payload.gdoc));
      if (payload.title) targetUrl += '&title=' + encodeURIComponent(payload.title);
    } else if (!targetUrl && payload.gsheet) {
      targetUrl = '?gsheet=' + encodeURIComponent(extractSheetId(payload.gsheet));
      if (payload.title) targetUrl += '&title=' + encodeURIComponent(payload.title);
    } else if (!targetUrl && (payload.left || payload.right)) {
      var splitParts = [];
      if (payload.left) splitParts.push('left=' + encodeURIComponent(payload.left));
      if (payload.right) splitParts.push('right=' + encodeURIComponent(payload.right));
      targetUrl = '?' + splitParts.join('&');
    } else if (!targetUrl && (payload.launcher || payload.view === 'launcher')) {
      targetUrl = '?view=launcher';
    } else if (!targetUrl && (payload.path || payload.file)) {
      targetUrl = '?file=' + encodeURIComponent(payload.path || payload.file);
      if (payload.view) targetUrl += '&view=' + encodeURIComponent(payload.view);
    }
    if (!targetUrl) return;
    var resolved = getPageUrl(targetUrl);
    if (global.location && resolved && global.location.href !== resolved) {
      global.location.assign(resolved);
    }
  }

  function buildSseQueryString(ctx) {
    if (typeof global.URLSearchParams !== 'undefined') {
      var sp = new global.URLSearchParams();
      if (ctx.clientId) sp.set('clientId', ctx.clientId);
      if (ctx.view) sp.set('view', ctx.view);
      if (ctx.file) sp.set('file', ctx.file);
      if (ctx.left) sp.set('left', ctx.left);
      if (ctx.right) sp.set('right', ctx.right);
      if (ctx.table) sp.set('table', ctx.table);
      if (ctx.docId) sp.set('docId', ctx.docId);
      if (ctx.sheetId) sp.set('sheetId', ctx.sheetId);
      if (ctx.isCloud) sp.set('isCloud', '1');
      if (ctx.title) sp.set('title', ctx.title);
      sp.set('embed', ctx.embed ? '1' : '0');
      sp.set('visible', ctx.visible ? '1' : '0');
      sp.set('focused', ctx.focused ? '1' : '0');
      sp.set('bornAt', String(clientBornAt));
      return sp.toString();
    }
    var parts = [];
    if (ctx.clientId) parts.push('clientId=' + encodeURIComponent(ctx.clientId));
    if (ctx.view) parts.push('view=' + encodeURIComponent(ctx.view));
    if (ctx.file) parts.push('file=' + encodeURIComponent(ctx.file));
    if (ctx.left) parts.push('left=' + encodeURIComponent(ctx.left));
    if (ctx.right) parts.push('right=' + encodeURIComponent(ctx.right));
    if (ctx.table) parts.push('table=' + encodeURIComponent(ctx.table));
    if (ctx.docId) parts.push('docId=' + encodeURIComponent(ctx.docId));
    if (ctx.sheetId) parts.push('sheetId=' + encodeURIComponent(ctx.sheetId));
    if (ctx.isCloud) parts.push('isCloud=1');
    if (ctx.title) parts.push('title=' + encodeURIComponent(ctx.title));
    parts.push('embed=' + (ctx.embed ? '1' : '0'));
    parts.push('visible=' + (ctx.visible ? '1' : '0'));
    parts.push('focused=' + (ctx.focused ? '1' : '0'));
    parts.push('bornAt=' + encodeURIComponent(String(clientBornAt)));
    return parts.join('&');
  }

  function scheduleSseReconnect() {
    if (sseReconnectTimer || !isCurrentlyVisible()) return;
    var delayMs = SSE_BACKOFF_STEPS_MS[Math.min(sseReconnectAttempts, SSE_BACKOFF_STEPS_MS.length - 1)];
    sseReconnectAttempts += 1;
    setSseStatus('reconnecting');
    sseReconnectTimer = global.setTimeout(function () {
      sseReconnectTimer = null;
      if (isCurrentlyVisible()) {
        getSse();
      }
    }, delayMs);
  }

  function bindTrackedSseMethods(sse) {
    var nativeAdd = sse.addEventListener.bind(sse);
    var nativeRemove = sse.removeEventListener.bind(sse);
    sse.__agyNativeAdd = nativeAdd;
    sse.__agyNativeRemove = nativeRemove;

    for (var i = 0; i < sseListeners.length; i++) {
      var sub = sseListeners[i];
      nativeAdd('message', sub.onMessage);
      nativeAdd(sub.eventName, sub.onNamed);
    }

    for (var j = 0; j < rawSseListeners.length; j++) {
      var rawItem = rawSseListeners[j];
      nativeAdd(rawItem.type, rawItem.listener, rawItem.options);
    }

    sse.addEventListener = function (type, listener, options) {
      if (typeof listener === 'function' || (listener && typeof listener.handleEvent === 'function')) {
        var exists = false;
        for (var k = 0; k < rawSseListeners.length; k++) {
          if (rawSseListeners[k].type === type && rawSseListeners[k].listener === listener) {
            exists = true;
            break;
          }
        }
        if (!exists) {
          rawSseListeners.push({ type: type, listener: listener, options: options });
        }
      }
      return nativeAdd(type, listener, options);
    };

    sse.removeEventListener = function (type, listener, options) {
      for (var k = rawSseListeners.length - 1; k >= 0; k--) {
        if (rawSseListeners[k].type === type && rawSseListeners[k].listener === listener) {
          rawSseListeners.splice(k, 1);
        }
      }
      return nativeRemove(type, listener, options);
    };
  }

  function getSse() {
    if (typeof global.EventSource === 'undefined') {
      return null;
    }

    if (isEmbedSseDelegated()) {
      return null;
    }

    if (!isCurrentlyVisible()) {
      return null;
    }

    clearSseReconnectTimer();

    if (!global.__AGY_SSE || global.__AGY_SSE.readyState === 2) {
      updateResolvedContext();
      currentContext.visible = isCurrentlyVisible();
      currentContext.focused = hasFocusNow();
      var qs = buildSseQueryString(currentContext);
      var endpoint = qs ? ('api/events?' + qs) : 'api/events';
      setSseStatus(sseEverConnected ? 'reconnecting' : 'connecting');
      global.__AGY_SSE = new global.EventSource(getApiUrl(endpoint));
      sseInitializedOnce = true;
    }

    var sse = global.__AGY_SSE;
    if (!sse.__agyNavBound) {
      sse.__agyNavBound = true;

      sse.addEventListener('open', function () {
        var wasReconnect = sseEverConnected && sseStatus !== 'connected';
        var openedAfterDelay = !sseEverConnected && (Date.now() - clientBornAt) > 300;
        sseEverConnected = true;
        sseReconnectAttempts = 0;
        clearSseReconnectTimer();
        setSseStatus('connected');
        if (wasReconnect) {
          sendPresence('update', { reconnect: true });
          checkPendingNavigate();
          notifyWakeListeners('sse_reconnect', { force: true });
        } else if (openedAfterDelay) {
          notifyWakeListeners('sse_initial_open', { force: false });
        }
      });

      sse.addEventListener('message', function (event) {
        var data = parseSsePayload(event && event.data);
        if (!data) return;
        if (data.event === 'connected') {
          sseEverConnected = true;
          sseReconnectAttempts = 0;
          clearSseReconnectTimer();
          setSseStatus('connected');
          if (data.bootId) {
            if (lastServerBootId && lastServerBootId !== data.bootId && !currentDirtyState.draftPendingSync) {
              try { global.location.reload(); } catch (_) {}
              return;
            }
            lastServerBootId = data.bootId;
          }
          return;
        }
        if (data.event === 'navigate_to') {
          handleNavigatePayload(data);
        }
      });

      sse.addEventListener('navigate_to', function (event) {
        var data = parseSsePayload(event && event.data);
        handleNavigatePayload(data);
      });

      sse.addEventListener('sse_closed', function (event) {
        var data = parseSsePayload(event && event.data) || {};
        var reason = String(data.reason || '');
        clearSseReconnectTimer();
        try {
          sse.close();
        } catch (_) {}
        if (global.__AGY_SSE === sse) {
          global.__AGY_SSE = null;
        }
        setSseStatus('offline');
        if (!isCurrentlyVisible() || reason === 'hidden') {
          pauseSse(isRafAlive());
          return;
        }
        if (reason === 'evicted' && hasFocusNow()) {
          scheduleSseReconnect();
        }
      });

      sse.addEventListener('error', function () {
        if (!isCurrentlyVisible()) {
          pauseSse(isRafAlive());
          return;
        }
        try {
          sse.close();
        } catch (_) {}
        if (global.__AGY_SSE === sse) {
          global.__AGY_SSE = null;
        }
        setSseStatus('reconnecting');
        scheduleSseReconnect();
      });

      bindTrackedSseMethods(sse);
    }

    return sse;
  }

  function onSse(eventName, callback) {
    if (typeof callback !== 'function') {
      return function () {};
    }

    var onMessage = function (event) {
      var data = parseSsePayload(event && event.data);
      if (data && data.event === eventName) {
        callback(data, event);
      }
    };

    var onNamed = function (event) {
      var data = parseSsePayload(event && event.data);
      callback(data || {}, event);
    };

    var entry = { eventName: eventName, onMessage: onMessage, onNamed: onNamed };
    sseListeners.push(entry);

    var sse = getSse();
    if (sse) {
      var addFn = sse.__agyNativeAdd || sse.addEventListener.bind(sse);
      addFn('message', onMessage);
      addFn(eventName, onNamed);
    }

    return function unsubscribe() {
      for (var i = sseListeners.length - 1; i >= 0; i--) {
        if (sseListeners[i] === entry) {
          sseListeners.splice(i, 1);
        }
      }
      var activeSse = global.__AGY_SSE;
      if (activeSse) {
        var removeFn = activeSse.__agyNativeRemove || activeSse.removeEventListener.bind(activeSse);
        removeFn('message', onMessage);
        removeFn(eventName, onNamed);
      }
    };
  }

  function openFile(filePath, view) {
    if (!filePath) return;
    var qs = '?file=' + encodeURIComponent(String(filePath).trim());
    if (view) qs += '&view=' + encodeURIComponent(String(view).trim());
    var url = getPageUrl(qs);
    global.location.assign(url);
  }

  function openGDoc(docId, title) {
    if (!docId) return;
    var cleanId = extractDocId(docId);
    if (!cleanId) return;
    var qs = '?gdoc=' + encodeURIComponent(cleanId);
    if (title) qs += '&title=' + encodeURIComponent(String(title).trim());
    global.location.assign(getPageUrl(qs));
  }

  function openGSheet(sheetId, title) {
    if (!sheetId) return;
    var cleanId = extractSheetId(sheetId);
    if (!cleanId) return;
    var qs = '?gsheet=' + encodeURIComponent(cleanId);
    if (title) qs += '&title=' + encodeURIComponent(String(title).trim());
    global.location.assign(getPageUrl(qs));
  }

  function goHome() {
    global.location.assign(getPageUrl('?view=launcher'));
  }

  function openSplit(left, right) {
    var params = [];
    if (left) params.push('left=' + encodeURIComponent(String(left).trim()));
    if (right) params.push('right=' + encodeURIComponent(String(right).trim()));
    var qs = params.length > 0 ? '?' + params.join('&') : '?left=&right=';
    global.location.assign(getPageUrl(qs));
  }

  function navigateTo(url) {
    if (!url) return;
    global.location.assign(getPageUrl(url));
  }

  // 6a. UNIFIED FILE PATH MATCHING & AUTO-REFRESH CONTROLLER (SSE + FOCUS/VISIBILITY/RECONNECT STAT CHECK)
  function normalizeFilePath(p) {
    return String(p || '')
      .trim()
      .replace(/\\/g, '/')
      .replace(/^\/+(?=[a-zA-Z]:\/)/, '')
      .replace(/\/+/g, '/')
      .replace(/^\.\//, '')
      .toLowerCase();
  }

  function isAbsoluteNormPath(normPath) {
    return /^[a-z]:\//.test(normPath) || normPath.startsWith('/');
  }

  function isSameFilePath(a, b) {
    var na = normalizeFilePath(a);
    var nb = normalizeFilePath(b);
    if (!na || !nb) return false;
    if (na === nb) return true;
    var aAbs = isAbsoluteNormPath(na);
    var bAbs = isAbsoluteNormPath(nb);
    if (aAbs && !bAbs) {
      return na.endsWith('/' + nb);
    }
    if (!aAbs && bAbs) {
      return nb.endsWith('/' + na);
    }
    if (!aAbs && !bAbs) {
      // Allow matching when one is a relative subpath of the other with directory boundary
      if (na.indexOf('/') !== -1 && nb.indexOf('/') !== -1) {
        return na.endsWith('/' + nb) || nb.endsWith('/' + na);
      }
    }
    return false;
  }

  function matchesFileEvent(eventData, target) {
    if (!eventData || typeof eventData !== 'object') return false;
    var evFull = normalizeFilePath(eventData.fullPath);
    var evFile = normalizeFilePath(eventData.file || eventData.path);
    if (!evFull && !evFile) return false;

    var tObj = (typeof target === 'string') ? { file: target } : (target || {});
    var tFull = normalizeFilePath(tObj.fullPath);
    var tResolved = normalizeFilePath(tObj.resolvedPath);
    var tFile = normalizeFilePath(tObj.file);
    if (!tFull && !tResolved && !tFile) return false;

    // 1. Exact fullPath match when both sides have fullPath (zero false positives across directories)
    if (evFull && tFull) {
      return evFull === tFull;
    }

    // 2. Compare all non-empty candidate pairs with directory-boundary suffix matching
    var evCandidates = [];
    if (evFull) evCandidates.push(evFull);
    if (evFile && evFile !== evFull) evCandidates.push(evFile);
    var tCandidates = [];
    if (tFull) tCandidates.push(tFull);
    if (tResolved && tCandidates.indexOf(tResolved) === -1) tCandidates.push(tResolved);
    if (tFile && tCandidates.indexOf(tFile) === -1) tCandidates.push(tFile);

    for (var i = 0; i < evCandidates.length; i++) {
      for (var j = 0; j < tCandidates.length; j++) {
        if (isSameFilePath(evCandidates[i], tCandidates[j])) {
          return true;
        }
      }
    }
    return false;
  }

  function watchFileChanges(options) {
    var opts = options && typeof options === 'object' ? options : {};
    var events = Array.isArray(opts.events) ? opts.events : ['file_changed'];
    var debounceMs = typeof opts.debounceMs === 'number' ? opts.debounceMs : 280;
    var minCheckGapMs = typeof opts.minCheckGapMs === 'number' ? opts.minCheckGapMs : 800;

    var destroyed = false;
    var debounceTimer = null;
    var fallbackPollTimer = null;
    var checkInFlight = false;
    var reloadInFlight = false;
    var reloadQueued = null;
    var lastCheckAt = 0;

    var knownStat = {
      file: '',
      fullPath: '',
      resolvedPath: '',
      mtimeMs: null,
      size: null
    };

    function getTarget() {
      var fileVal = '';
      try {
        fileVal = typeof opts.getFile === 'function' ? String(opts.getFile() || '').trim() : String(opts.file || currentContext.file || '').trim();
      } catch (_) {
        fileVal = '';
      }
      var fullVal = '';
      try {
        fullVal = typeof opts.getFullPath === 'function' ? String(opts.getFullPath() || '').trim() : '';
      } catch (_) {
        fullVal = '';
      }
      var resolvedVal = '';
      if (!fullVal && currentContext.fullPath && fileVal &&
          (isSameFilePath(fileVal, currentContext.file) || isSameFilePath(fileVal, currentContext.resolvedPath) || isSameFilePath(fileVal, currentContext.fullPath))) {
        fullVal = currentContext.fullPath;
        resolvedVal = currentContext.resolvedPath || '';
      }
      if (!fullVal && knownStat.fullPath && fileVal &&
          (isSameFilePath(fileVal, knownStat.file) || isSameFilePath(fileVal, knownStat.resolvedPath) || isSameFilePath(fileVal, knownStat.fullPath))) {
        fullVal = knownStat.fullPath;
        resolvedVal = resolvedVal || knownStat.resolvedPath || '';
      }
      return {
        file: fileVal,
        fullPath: fullVal,
        resolvedPath: resolvedVal
      };
    }

    function seedFromInitialContextIfMatching() {
      var t = getTarget();
      if (!t.file) return;
      var initCtx = (global.__AGY_INITIAL_CONTEXT && typeof global.__AGY_INITIAL_CONTEXT === 'object')
        ? global.__AGY_INITIAL_CONTEXT
        : null;
      if (initCtx && !initCtx.isCloud &&
          (isSameFilePath(t.file, initCtx.file) || isSameFilePath(t.file, initCtx.resolvedPath) || isSameFilePath(t.file, initCtx.fullPath))) {
        knownStat.file = t.file;
        knownStat.fullPath = String(initCtx.fullPath || t.fullPath || '');
        knownStat.resolvedPath = String(initCtx.resolvedPath || t.resolvedPath || '');
        if (typeof initCtx.mtimeMs === 'number' && isFinite(initCtx.mtimeMs)) {
          knownStat.mtimeMs = initCtx.mtimeMs;
        }
        if (typeof initCtx.size === 'number' && isFinite(initCtx.size)) {
          knownStat.size = initCtx.size;
        }
      } else {
        knownStat.file = t.file;
        knownStat.fullPath = t.fullPath;
        knownStat.resolvedPath = t.resolvedPath;
      }
    }

    function hasStatChanged(nextMtime, nextSize) {
      var hasNextM = typeof nextMtime === 'number' && isFinite(nextMtime);
      var hasNextS = typeof nextSize === 'number' && isFinite(nextSize);
      if (!hasNextM && !hasNextS) return true;
      if (knownStat.mtimeMs === null && knownStat.size === null) return false;
      if (hasNextM && knownStat.mtimeMs !== null && Math.abs(nextMtime - knownStat.mtimeMs) > 0.5) return true;
      if (hasNextS && knownStat.size !== null && nextSize !== knownStat.size) return true;
      return false;
    }

    function markLoaded(meta) {
      var t = getTarget();
      if (meta && meta.file) {
        knownStat.file = String(meta.file);
      } else if (t.file) {
        knownStat.file = t.file;
      }
      if (meta && meta.fullPath) knownStat.fullPath = String(meta.fullPath);
      if (meta && meta.resolvedPath) knownStat.resolvedPath = String(meta.resolvedPath);
      if (meta && typeof meta.mtimeMs === 'number' && isFinite(meta.mtimeMs)) {
        knownStat.mtimeMs = meta.mtimeMs;
      } else if (meta && typeof meta.mtime === 'number' && isFinite(meta.mtime)) {
        knownStat.mtimeMs = meta.mtime;
      }
      if (meta && typeof meta.size === 'number' && isFinite(meta.size)) {
        knownStat.size = meta.size;
      }
    }

    function syncStat(fileOverride) {
      var f = String(fileOverride || getTarget().file || '').trim();
      if (!f || typeof global.fetch !== 'function') return Promise.resolve(null);
      return global.fetch(getApiUrl('api/file-stat?file=' + encodeURIComponent(f) + '&_t=' + Date.now()), {
        cache: 'no-store'
      })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (st) {
          if (destroyed || !st || !st.ok || !st.exists) return null;
          var cur = getTarget();
          if (cur.file && !isSameFilePath(cur.file, f) && !isSameFilePath(cur.file, st.file) && !isSameFilePath(cur.file, st.fullPath)) {
            return null;
          }
          knownStat.file = cur.file || st.file || f;
          knownStat.fullPath = st.fullPath || knownStat.fullPath;
          knownStat.resolvedPath = st.file || knownStat.resolvedPath;
          knownStat.mtimeMs = st.mtimeMs;
          knownStat.size = st.size;
          return st;
        })
        .catch(function () { return null; });
    }

    function setFile(newFile, meta) {
      knownStat = {
        file: String(newFile || '').trim(),
        fullPath: (meta && meta.fullPath) ? String(meta.fullPath) : '',
        resolvedPath: (meta && meta.resolvedPath) ? String(meta.resolvedPath) : '',
        mtimeMs: (meta && typeof meta.mtimeMs === 'number' && isFinite(meta.mtimeMs)) ? meta.mtimeMs : null,
        size: (meta && typeof meta.size === 'number' && isFinite(meta.size)) ? meta.size : null
      };
      if (knownStat.file && knownStat.mtimeMs === null) {
        syncStat(knownStat.file);
      }
    }

    function checkTargetSwitched() {
      var t = getTarget();
      if (!t.file) return false;
      if (knownStat.file && !isSameFilePath(t.file, knownStat.file) && !isSameFilePath(t.file, knownStat.resolvedPath) && !isSameFilePath(t.file, knownStat.fullPath)) {
        setFile(t.file);
        return true;
      }
      return false;
    }

    function dispatchChange(info) {
      if (destroyed) return;
      if (typeof opts.isBusy === 'function') {
        try { if (opts.isBusy()) return; } catch (_) {}
      }
      var dirty = false;
      if (typeof opts.isDirty === 'function') {
        try { dirty = Boolean(opts.isDirty()); } catch (_) {}
      }
      if (dirty) {
        if (typeof opts.onDirtyConflict === 'function') {
          try { opts.onDirtyConflict(info); } catch (_) {}
        }
        return;
      }
      if (reloadInFlight) {
        reloadQueued = info;
        return;
      }
      if (typeof opts.onReload !== 'function') return;
      reloadInFlight = true;
      var finish = function () {
        reloadInFlight = false;
        if (info && typeof info.mtimeMs === 'number' && isFinite(info.mtimeMs)) {
          knownStat.mtimeMs = info.mtimeMs;
        }
        if (info && typeof info.size === 'number' && isFinite(info.size)) {
          knownStat.size = info.size;
        }
        if (info && info.fullPath) {
          knownStat.fullPath = info.fullPath;
        }
        if (reloadQueued && !destroyed) {
          var nextInfo = reloadQueued;
          reloadQueued = null;
          dispatchChange(nextInfo);
        }
      };
      try {
        var res = opts.onReload(info);
        if (res && typeof res.then === 'function') {
          res.then(finish, finish);
        } else {
          finish();
        }
      } catch (_) {
        finish();
      }
    }

    function scheduleDispatch(info) {
      if (destroyed) return;
      if (debounceTimer) {
        global.clearTimeout(debounceTimer);
      }
      debounceTimer = global.setTimeout(function () {
        debounceTimer = null;
        if (!destroyed) dispatchChange(info);
      }, debounceMs);
    }

    function checkNow(reason, checkOpts) {
      if (destroyed) return Promise.resolve(false);
      var force = Boolean(checkOpts && checkOpts.force);
      if (typeof opts.onFreshnessCheck === 'function') {
        try {
          var custom = opts.onFreshnessCheck(reason || 'check', { force: force });
          if (opts.customOnly) return Promise.resolve(custom);
        } catch (_) {}
      }
      if (checkTargetSwitched()) {
        return Promise.resolve(false);
      }
      var t = getTarget();
      if (!t.file || typeof global.fetch !== 'function') return Promise.resolve(false);
      if (typeof opts.isBusy === 'function') {
        try { if (opts.isBusy()) return Promise.resolve(false); } catch (_) {}
      }
      var now = Date.now();
      if (checkInFlight) return Promise.resolve(false);
      if (!force && (now - lastCheckAt) < minCheckGapMs) return Promise.resolve(false);
      checkInFlight = true;
      lastCheckAt = now;

      return global.fetch(getApiUrl('api/file-stat?file=' + encodeURIComponent(t.file) + '&_t=' + now), {
        cache: 'no-store'
      })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (st) {
          if (destroyed || !st || !st.ok || !st.exists) return false;
          var cur = getTarget();
          if (!cur.file || (!isSameFilePath(cur.file, st.file) && !isSameFilePath(cur.file, st.fullPath) && !isSameFilePath(cur.file, t.file))) {
            return false;
          }
          if (st.fullPath) knownStat.fullPath = st.fullPath;
          if (st.file) knownStat.resolvedPath = st.file;
          if (knownStat.mtimeMs === null && knownStat.size === null) {
            knownStat.file = cur.file;
            knownStat.mtimeMs = st.mtimeMs;
            knownStat.size = st.size;
            return false;
          }
          if (hasStatChanged(st.mtimeMs, st.size)) {
            dispatchChange({
              source: 'stat',
              reason: reason || 'freshness',
              file: st.file || cur.file,
              fullPath: st.fullPath || knownStat.fullPath,
              mtimeMs: st.mtimeMs,
              size: st.size
            });
            return true;
          }
          return false;
        })
        .catch(function () { return false; })
        .finally(function () { checkInFlight = false; });
    }

    seedFromInitialContextIfMatching();

    var unsubSseList = [];
    for (var i = 0; i < events.length; i++) {
      (function (evName) {
        var unsub = onSse(evName, function (data) {
          if (destroyed || !data || typeof data !== 'object') return;
          checkTargetSwitched();
          var t = getTarget();
          if (!t.file) return;
          if (!matchesFileEvent(data, t)) return;
          if (data.originClientId && data.originClientId === clientId) {
            markLoaded({
              file: t.file,
              fullPath: data.fullPath || t.fullPath,
              resolvedPath: data.file || t.resolvedPath,
              mtimeMs: data.mtimeMs,
              size: data.size
            });
            return;
          }
          var evMtime = (typeof data.mtimeMs === 'number' && isFinite(data.mtimeMs)) ? data.mtimeMs : null;
          var evSize = (typeof data.size === 'number' && isFinite(data.size)) ? data.size : null;
          var hasKnown = (knownStat.mtimeMs !== null || knownStat.size !== null);
          if (hasKnown && evMtime !== null && evSize !== null && !hasStatChanged(evMtime, evSize)) {
            return;
          }
          scheduleDispatch({
            source: 'sse',
            reason: evName,
            file: data.file || t.file,
            fullPath: data.fullPath || t.fullPath,
            mtimeMs: evMtime,
            size: evSize,
            raw: data
          });
        });
        unsubSseList.push(unsub);
      })(events[i]);
    }

    var unsubWake = onWake(function (reason, wakeOpts) {
      if (destroyed) return;
      checkNow(reason, wakeOpts);
    });

    // Safety-net polling ONLY while visible and SSE is NOT connected (0 overhead while SSE is healthy)
    fallbackPollTimer = global.setInterval(function () {
      if (destroyed || !isCurrentlyVisible() || isEmbedSseDelegated()) return;
      if (getSseStatus() !== 'connected') {
        checkNow('sse_offline_fallback', { force: false });
      }
    }, 3000);

    // If initial stat wasn't injected in HTML, seed once silently
    if (knownStat.file && knownStat.mtimeMs === null && !opts.customOnly) {
      syncStat(knownStat.file);
    }

    var controller = {
      checkNow: checkNow,
      markLoaded: markLoaded,
      syncStat: syncStat,
      setFile: setFile,
      getKnownStat: function () { return Object.assign({}, knownStat); },
      destroy: function () {
        destroyed = true;
        if (debounceTimer) {
          global.clearTimeout(debounceTimer);
          debounceTimer = null;
        }
        if (fallbackPollTimer) {
          global.clearInterval(fallbackPollTimer);
          fallbackPollTimer = null;
        }
        for (var u = 0; u < unsubSseList.length; u++) {
          try { unsubSseList[u](); } catch (_) {}
        }
        unsubSseList = [];
        try { unsubWake(); } catch (_) {}
        for (var idx = fileWatchers.length - 1; idx >= 0; idx--) {
          if (fileWatchers[idx] === controller) {
            fileWatchers.splice(idx, 1);
          }
        }
      }
    };

    fileWatchers.push(controller);
    return controller;
  }

  function checkFileFreshness(reason, opts) {
    notifyWakeListeners(reason || 'manual', opts || {});
  }

  function hasFileWatchers() {
    return fileWatchers.length > 0;
  }

  // 6b. CITE IN ANTIGRAVITY CHAT (POST /api/inject-chat + Auto-Mount Toolbar Button)
  function showInjectToast(message, isError) {
    if (typeof global.document === 'undefined') return;
    var existing = global.document.getElementById('agy-inject-chat-toast');
    if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
    var toast = global.document.createElement('div');
    toast.id = 'agy-inject-chat-toast';
    toast.textContent = message;
    toast.style.cssText = [
      'position:fixed', 'right:16px', 'bottom:18px', 'z-index:99999',
      'padding:8px 14px', 'border-radius:8px', 'font-family:system-ui,sans-serif',
      'font-size:12.5px', 'font-weight:600', 'box-shadow:0 6px 20px rgba(0,0,0,0.28)',
      'color:#f8fafc', 'background:' + (isError ? '#991b1b' : '#0f172a'),
      'border:1px solid rgba(255,255,255,0.16)', 'pointer-events:none'
    ].join(';');
    (global.document.body || global.document.documentElement).appendChild(toast);
    global.setTimeout(function () {
      if (toast && toast.parentNode) toast.parentNode.removeChild(toast);
    }, 2200);
  }

  function injectToChat(paths) {
    var list = Array.isArray(paths) ? paths : (paths ? [paths] : []);
    var cleaned = list.map(function (p) { return String(p || '').trim(); }).filter(Boolean);
    if (!cleaned.length) {
      showInjectToast('Nessun file attivo da citare.', true);
      return Promise.resolve({ ok: false });
    }
    return global.fetch(getApiUrl('api/inject-chat'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths: cleaned })
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data && data.ok) {
        showInjectToast('Allegato in chat (' + cleaned.length + ')', false);
        return data;
      }
      var fallbackText = (data && data.formatted) ? data.formatted : ('"' + cleaned[0] + '" ');
      if (global.navigator && global.navigator.clipboard && global.navigator.clipboard.writeText) {
        return global.navigator.clipboard.writeText(fallbackText).then(function () {
          showInjectToast('Percorso copiato — premi Ctrl+V in chat', false);
          return { ok: true, mode: 'clipboard' };
        }).catch(function () {
          showInjectToast('Impossibile allegare in chat.', true);
          return data || { ok: false };
        });
      }
      showInjectToast('Impossibile allegare in chat.', true);
      return data || { ok: false };
    }).catch(function () {
      showInjectToast('Errore collegamento con la chat.', true);
      return { ok: false };
    });
  }

  function ensureCiteInChatStyles() {
    if (typeof global.document === 'undefined') return;
    if (global.document.getElementById('agy-cite-chat-style')) return;
    var style = global.document.createElement('style');
    style.id = 'agy-cite-chat-style';
    style.textContent = [
      '.agy-cite-chat-btn{appearance:none;cursor:pointer;font-family:inherit;font-size:11px;font-weight:600;height:22px;padding:0 7px;border-radius:4px;border:1px solid rgba(147,197,253,0.45);background:rgba(59,130,246,0.22);color:inherit;display:inline-flex;align-items:center;justify-content:center;gap:4px;white-space:nowrap;flex-shrink:0;line-height:1;transition:background-color 0.12s ease;}',
      '.agy-cite-chat-btn:hover{background:rgba(59,130,246,0.38);}',
      '.agy-cite-chat-ico{font-size:12px;line-height:1;}',
      '@media (max-width:780px){.agy-cite-chat-btn{width:24px;min-width:24px;padding:0;}.agy-cite-chat-label{display:none;}}',
      '@media print{#agy-cite-chat-btn{display:none !important;}}'
    ].join('\n');
    (global.document.head || global.document.documentElement).appendChild(style);
  }

  function setEditorState(state, opts) {
    if (state !== undefined) {
      currentEditorState = state;
    }
    if (opts && typeof opts === 'object') {
      if (opts.isDirty !== undefined) currentDirtyState.isDirty = Boolean(opts.isDirty);
      if (opts.hasDraft !== undefined) currentDirtyState.hasDraft = Boolean(opts.hasDraft);
      if (opts.draftPendingSync !== undefined) currentDirtyState.draftPendingSync = Boolean(opts.draftPendingSync);
    }
    if (isHiddenOrCollapsed()) return;
    if (opts && opts.immediate) {
      if (editorStateTimer) {
        global.clearTimeout(editorStateTimer);
        editorStateTimer = null;
      }
      sendPresence('editor_state', {
        editorState: currentEditorState,
        isDirty: Boolean(currentDirtyState.isDirty),
        hasDraft: Boolean(currentDirtyState.hasDraft),
        draftPendingSync: Boolean(currentDirtyState.draftPendingSync),
        userAction: Boolean(opts && opts.userAction)
      });
      return;
    }
    var pendingUserAction = Boolean(opts && opts.userAction);
    if (editorStateTimer) {
      global.clearTimeout(editorStateTimer);
    }
    editorStateTimer = global.setTimeout(function () {
      editorStateTimer = null;
      if (!isHiddenOrCollapsed()) {
        sendPresence('editor_state', {
          editorState: currentEditorState,
          isDirty: Boolean(currentDirtyState.isDirty),
          hasDraft: Boolean(currentDirtyState.hasDraft),
          draftPendingSync: Boolean(currentDirtyState.draftPendingSync),
          userAction: pendingUserAction
        });
      }
    }, 220);
  }

  function injectTextToChat(input) {
    var payload = (typeof input === 'string')
      ? { quote: input }
      : (input && typeof input === 'object' ? Object.assign({}, input) : {});
    var silentToast = Boolean(payload.silentToast);
    if (Object.prototype.hasOwnProperty.call(payload, 'silentToast')) {
      delete payload.silentToast;
    }
    var rawText = String(payload.quote || payload.text || '').trim();
    if (!rawText) {
      if (!silentToast) showInjectToast('Nessun testo selezionato.', true);
      return Promise.resolve({ ok: false });
    }
    payload.clientId = payload.clientId || clientId;
    return global.fetch(getApiUrl('api/inject-chat'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data && data.ok) {
        if (!silentToast) showInjectToast('Passaggio inserito in chat', false);
        return data;
      }
      var fallbackText = (data && data.formatted) ? data.formatted : rawText;
      var ctxAttached = Boolean(data && data.contextAttached);
      if (global.navigator && global.navigator.clipboard && global.navigator.clipboard.writeText) {
        return global.navigator.clipboard.writeText(fallbackText).then(function () {
          if (!silentToast) showInjectToast('Passaggio copiato — premi Ctrl+V in chat', false);
          return {
            ok: true,
            mode: 'clipboard',
            contextAttached: ctxAttached,
            formatted: fallbackText,
            text: (data && data.text) || rawText
          };
        }).catch(function () {
          if (!silentToast) showInjectToast('Impossibile inserire in chat.', true);
          return {
            ok: ctxAttached,
            mode: 'context_only',
            contextAttached: ctxAttached,
            formatted: fallbackText,
            text: (data && data.text) || rawText
          };
        });
      }
      if (!silentToast) showInjectToast('Impossibile inserire in chat.', true);
      return {
        ok: ctxAttached,
        mode: 'context_only',
        contextAttached: ctxAttached,
        formatted: fallbackText,
        text: (data && data.text) || rawText
      };
    }).catch(function () {
      if (!silentToast) showInjectToast('Errore collegamento con la chat.', true);
      return { ok: false };
    });
  }

  function clearChatRef() {
    try {
      if (typeof global.fetch === 'function') {
        return global.fetch(getApiUrl('api/clear-chat-ref'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ clientId: clientId })
        }).then(function (r) { return r.json().catch(function () { return { ok: r.ok }; }); }).catch(function () { return { ok: false }; });
      }
    } catch (_) {}
    return Promise.resolve({ ok: false });
  }

  function mountCiteInChatButton() {
    if (typeof global.document === 'undefined') return;
    updateResolvedContext();
    if (currentContext.embed || !currentContext.view || currentContext.view === 'launcher') return;
    if (global.document.getElementById('agy-cite-chat-btn')) return;

    var container =
      global.document.querySelector('.titlebar-right') ||
      global.document.querySelector('.toolbar-right') ||
      global.document.querySelector('.header-actions') ||
      global.document.querySelector('.split-ribbon');
    if (!container) return;

    ensureCiteInChatStyles();

    var btn = global.document.createElement('button');
    btn.id = 'agy-cite-chat-btn';
    btn.className = 'agy-cite-chat-btn';
    btn.type = 'button';
    btn.title = 'Inserisci il riferimento di questo documento in chat';
    btn.setAttribute('aria-label', 'Inserisci il riferimento di questo documento in chat');
    btn.innerHTML = '<span class="agy-cite-chat-ico">💬</span><span class="agy-cite-chat-label">In chat</span>';
    btn.addEventListener('click', function () {
      updateResolvedContext();
      var targets = [];
      if (currentContext.view === 'split') {
        if (currentContext.left) targets.push(currentContext.left);
        if (currentContext.right) targets.push(currentContext.right);
      } else if (currentContext.file) {
        targets.push(currentContext.file);
      }
      injectToChat(targets);
    });

    if (container.classList && container.classList.contains('titlebar-right') && container.firstChild) {
      container.insertBefore(btn, container.firstChild);
    } else {
      container.appendChild(btn);
    }
  }

  // 7. UNIFIED DOCUMENT ZOOM CONTROLLER (Toolbar + Ctrl+/-/0 + Ctrl+Wheel)
  function ensureZoomStyles() {
    if (typeof global.document === 'undefined') return;
    if (global.document.getElementById('agy-shared-zoom-style')) return;
    var style = global.document.createElement('style');
    style.id = 'agy-shared-zoom-style';
    style.textContent = [
      '.agy-zoom-group{display:inline-flex;align-items:center;gap:2px;padding:1px 3px;border-radius:6px;user-select:none;flex-shrink:0;}',
      '.agy-zoom-group.agy-zoom-light{background:#f1f5f9;border:1px solid #cbd5e1;color:#1e293b;}',
      '.agy-zoom-group.agy-zoom-dark{background:rgba(255,255,255,0.1);border:1px solid rgba(255,255,255,0.2);color:#f8fafc;}',
      '.agy-zoom-btn{appearance:none;border:none;background:transparent;color:inherit;cursor:pointer;font-family:inherit;font-size:12px;font-weight:700;line-height:1;height:22px;min-width:22px;padding:0 5px;border-radius:4px;display:inline-flex;align-items:center;justify-content:center;transition:background-color 0.12s ease;}',
      '.agy-zoom-light .agy-zoom-btn:hover{background:#e2e8f0;}',
      '.agy-zoom-light .agy-zoom-btn:active{background:#cbd5e1;}',
      '.agy-zoom-dark .agy-zoom-btn:hover{background:rgba(255,255,255,0.18);}',
      '.agy-zoom-dark .agy-zoom-btn:active{background:rgba(255,255,255,0.28);}',
      '.agy-zoom-value{font-size:11px;font-weight:600;min-width:38px;padding:0 4px;font-variant-numeric:tabular-nums;}',
      '@media print{[data-agy-zoom-target="1"]{zoom:1 !important;}}'
    ].join('\n');
    (global.document.head || global.document.documentElement).appendChild(style);
  }

  function resolveZoomTargets(targetOpt) {
    if (!targetOpt || typeof global.document === 'undefined') return [];
    if (typeof targetOpt === 'function') {
      var res = targetOpt();
      if (!res) return [];
      if (Array.isArray(res)) return res.filter(Boolean);
      if (typeof res.length === 'number' && !res.nodeType) return Array.prototype.slice.call(res).filter(Boolean);
      return [res];
    }
    if (typeof targetOpt === 'string') {
      return Array.prototype.slice.call(global.document.querySelectorAll(targetOpt));
    }
    if (targetOpt.nodeType === 1) {
      return [targetOpt];
    }
    return [];
  }

  function initZoom(options) {
    var opts = options && typeof options === 'object' ? options : {};
    var minZoom = typeof opts.min === 'number' ? opts.min : 0.4;
    var maxZoom = typeof opts.max === 'number' ? opts.max : 2.5;
    var step = typeof opts.step === 'number' ? opts.step : 0.1;
    var wheelStep = typeof opts.wheelStep === 'number' ? opts.wheelStep : step;
    var initialZoom = typeof opts.initial === 'number' ? opts.initial : 1.0;
    var wheelDebounceMs = typeof opts.wheelDebounceMs === 'number' ? opts.wheelDebounceMs : 0;
    var theme = opts.theme === 'dark' ? 'dark' : 'light';

    var current = initialZoom;
    var pendingWheelZoom = null;
    var wheelTimer = null;
    var mountedEl = null;
    var valueBtnEl = null;

    function clampZoom(z) {
      var rounded = Math.round(z * 100) / 100;
      return Math.max(minZoom, Math.min(maxZoom, rounded));
    }

    function getZoom() {
      if (typeof opts.getZoom === 'function') {
        var v = opts.getZoom();
        if (typeof v === 'number' && !isNaN(v)) {
          current = v;
        }
      }
      return current;
    }

    function updateUiLabel(z) {
      if (valueBtnEl) {
        valueBtnEl.textContent = Math.round(z * 100) + '%';
      }
      if (typeof opts.onPreview === 'function') {
        try { opts.onPreview(z); } catch (_) {}
      }
    }

    function applyDefaultTargetZoom(z) {
      var targets = resolveZoomTargets(opts.target);
      for (var i = 0; i < targets.length; i++) {
        var el = targets[i];
        if (!el || !el.style) continue;
        el.setAttribute('data-agy-zoom-target', '1');
        el.style.zoom = String(z);
      }
    }

    function setZoom(nextZoom) {
      var clamped = clampZoom(nextZoom);
      current = clamped;
      if (typeof opts.setZoom === 'function') {
        opts.setZoom(clamped);
      } else {
        applyDefaultTargetZoom(clamped);
      }
      updateUiLabel(clamped);
      if (typeof opts.onChange === 'function') {
        try { opts.onChange(clamped); } catch (_) {}
      }
      return clamped;
    }

    function zoomIn(customStep) {
      var base = pendingWheelZoom !== null ? pendingWheelZoom : getZoom();
      var delta = typeof customStep === 'number' ? customStep : step;
      return setZoom(base + delta);
    }

    function zoomOut(customStep) {
      var base = pendingWheelZoom !== null ? pendingWheelZoom : getZoom();
      var delta = typeof customStep === 'number' ? customStep : step;
      return setZoom(base - delta);
    }

    function resetZoom() {
      if (wheelTimer) {
        global.clearTimeout(wheelTimer);
        wheelTimer = null;
      }
      pendingWheelZoom = null;
      if (typeof opts.resetZoom === 'function') {
        opts.resetZoom();
        current = getZoom();
        updateUiLabel(current);
        return current;
      }
      return setZoom(initialZoom);
    }

    function mountControls() {
      if (!opts.mount || typeof global.document === 'undefined') return;
      var container = typeof opts.mount === 'string'
        ? global.document.querySelector(opts.mount)
        : opts.mount;
      if (!container) return;

      ensureZoomStyles();

      var existing = container.querySelector('.agy-zoom-group');
      if (existing) {
        existing.remove();
      }

      var group = global.document.createElement('div');
      group.className = 'agy-zoom-group agy-zoom-' + theme;
      group.setAttribute('role', 'group');
      group.setAttribute('aria-label', 'Controlli zoom documento');

      var btnOut = global.document.createElement('button');
      btnOut.type = 'button';
      btnOut.className = 'agy-zoom-btn agy-zoom-out';
      btnOut.textContent = '−';
      btnOut.title = 'Zoom indietro (Ctrl -)';
      btnOut.setAttribute('aria-label', 'Zoom indietro');
      btnOut.addEventListener('click', function () { zoomOut(); });

      var btnVal = global.document.createElement('button');
      btnVal.type = 'button';
      btnVal.className = 'agy-zoom-btn agy-zoom-value';
      btnVal.textContent = Math.round(getZoom() * 100) + '%';
      btnVal.title = 'Ripristina zoom 100% (Ctrl 0)';
      btnVal.setAttribute('aria-label', 'Ripristina zoom 100%');
      btnVal.addEventListener('click', function () { resetZoom(); });

      var btnIn = global.document.createElement('button');
      btnIn.type = 'button';
      btnIn.className = 'agy-zoom-btn agy-zoom-in';
      btnIn.textContent = '+';
      btnIn.title = 'Zoom avanti (Ctrl +)';
      btnIn.setAttribute('aria-label', 'Zoom avanti');
      btnIn.addEventListener('click', function () { zoomIn(); });

      group.appendChild(btnOut);
      group.appendChild(btnVal);
      group.appendChild(btnIn);

      if (opts.insertBefore) {
        var refEl = typeof opts.insertBefore === 'string'
          ? container.querySelector(opts.insertBefore)
          : opts.insertBefore;
        if (refEl && refEl.parentNode === container) {
          container.insertBefore(group, refEl);
        } else {
          container.appendChild(group);
        }
      } else if (opts.prepend && container.firstChild) {
        container.insertBefore(group, container.firstChild);
      } else {
        container.appendChild(group);
      }

      mountedEl = group;
      valueBtnEl = btnVal;
    }

    function onKeyDown(e) {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      var k = e.key;
      var code = e.code;
      var isZoomIn = (k === '+' || k === '=' || code === 'NumpadAdd' || code === 'Equal');
      var isZoomOut = (k === '-' || k === '_' || code === 'NumpadSubtract' || code === 'Minus');
      var isReset = (k === '0' || code === 'Digit0' || code === 'Numpad0');

      if (!isZoomIn && !isZoomOut && !isReset) return;

      e.preventDefault();
      e.stopPropagation();

      if (isZoomIn) {
        zoomIn();
      } else if (isZoomOut) {
        zoomOut();
      } else if (isReset) {
        resetZoom();
      }
    }

    function onWheel(e) {
      if (!(e.ctrlKey || e.metaKey)) return;
      if (!e.deltaY) return;
      e.preventDefault();

      var delta = e.deltaY < 0 ? wheelStep : -wheelStep;
      var base = pendingWheelZoom !== null ? pendingWheelZoom : getZoom();
      var next = clampZoom(base + delta);

      if (wheelDebounceMs > 0) {
        pendingWheelZoom = next;
        updateUiLabel(next);
        if (wheelTimer) global.clearTimeout(wheelTimer);
        wheelTimer = global.setTimeout(function () {
          var target = pendingWheelZoom;
          pendingWheelZoom = null;
          wheelTimer = null;
          if (target !== null) {
            setZoom(target);
          }
        }, wheelDebounceMs);
      } else {
        setZoom(next);
      }
    }

    if (typeof global.document !== 'undefined') {
      ensureZoomStyles();
      if (global.document.readyState === 'loading') {
        global.document.addEventListener('DOMContentLoaded', mountControls, { once: true });
      } else {
        mountControls();
      }
    }

    if (typeof global.addEventListener === 'function') {
      global.addEventListener('keydown', onKeyDown, { capture: true });
      global.addEventListener('wheel', onWheel, { passive: false });
    }

    function destroy() {
      if (wheelTimer) {
        global.clearTimeout(wheelTimer);
        wheelTimer = null;
      }
      if (typeof global.removeEventListener === 'function') {
        global.removeEventListener('keydown', onKeyDown, { capture: true });
        global.removeEventListener('wheel', onWheel, { passive: false });
      }
      if (mountedEl && mountedEl.parentNode) {
        mountedEl.parentNode.removeChild(mountedEl);
      }
    }

    return {
      getZoom: getZoom,
      setZoom: setZoom,
      zoomIn: zoomIn,
      zoomOut: zoomOut,
      resetZoom: resetZoom,
      destroy: destroy
    };
  }

  // 8. BROWSER-STYLE DOWNLOAD HELPER & TOAST
  var DL_TOAST_MAX = 3;
  var DL_TOAST_DEFAULT_MS = 10000;
  var DL_TOAST_RESUME_MS = 4000;
  var dlToastSeq = 0;

  function ensureDownloadToastStyles() {
    if (typeof global.document === 'undefined') return;
    if (global.document.getElementById('agy-download-toast-style')) return;
    var style = global.document.createElement('style');
    style.id = 'agy-download-toast-style';
    style.textContent = [
      '@keyframes agyDlSlideIn{from{opacity:0;transform:translateY(-8px) scale(0.98);}to{opacity:1;transform:translateY(0) scale(1);}}',
      '@keyframes agyDlIndet{0%{transform:translateX(-100%);}100%{transform:translateX(300%);}}',
      '#agy-download-toast-stack{position:fixed;top:44px;right:14px;z-index:999999;width:min(352px,calc(100vw - 24px));display:flex;flex-direction:column;gap:8px;pointer-events:none;}',
      '.agy-dl-toast{position:relative;pointer-events:auto;background:#ffffff;color:#0f172a;border:1px solid #cbd5e1;border-radius:10px;box-shadow:0 10px 28px rgba(15,23,42,0.22);overflow:hidden;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;animation:agyDlSlideIn 0.18s ease-out;}',
      '.agy-dl-toast.is-error{border-color:#fca5a5;background:#fef2f2;}',
      '.agy-dl-toast-body{padding:11px 12px 10px;display:flex;flex-direction:column;gap:8px;}',
      '.agy-dl-toast-head{display:flex;align-items:flex-start;gap:9px;min-width:0;}',
      '.agy-dl-icon{width:24px;height:24px;border-radius:999px;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;font-size:13px;font-weight:700;margin-top:1px;}',
      '.agy-dl-icon.loading{background:#eff6ff;color:#1d4ed8;border:1px solid #bfdbfe;}',
      '.agy-dl-icon.done{background:#dcfce7;color:#15803d;border:1px solid #86efac;}',
      '.agy-dl-icon.error{background:#fee2e2;color:#b91c1c;border:1px solid #fca5a5;}',
      '.agy-dl-info{flex:1;min-width:0;}',
      '.agy-dl-name{appearance:none;border:none;background:transparent;padding:0;margin:0;text-align:left;width:100%;font-family:inherit;font-size:13px;font-weight:600;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:block;line-height:1.3;}',
      '.agy-dl-name.is-clickable{cursor:pointer;color:#1d4ed8;}',
      '.agy-dl-name.is-clickable:hover{text-decoration:underline;}',
      '.agy-dl-meta{font-size:11.5px;color:#475569;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}',
      '.agy-dl-toast.is-error .agy-dl-meta{color:#991b1b;}',
      '.agy-dl-close{appearance:none;border:none;background:transparent;color:#64748b;cursor:pointer;width:22px;height:22px;border-radius:5px;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;font-size:13px;line-height:1;padding:0;}',
      '.agy-dl-close:hover{background:#f1f5f9;color:#0f172a;}',
      '.agy-dl-actions{display:flex;align-items:center;gap:7px;padding-left:33px;flex-wrap:wrap;}',
      '.agy-dl-action-btn{appearance:none;border:1px solid #cbd5e1;background:#f8fafc;color:#0f172a;font-family:inherit;font-size:11.8px;font-weight:600;padding:5px 10px;border-radius:6px;cursor:pointer;display:inline-flex;align-items:center;gap:5px;line-height:1.2;transition:background-color 0.12s ease,border-color 0.12s ease;}',
      '.agy-dl-action-btn:hover:not(:disabled){background:#e2e8f0;border-color:#94a3b8;}',
      '.agy-dl-action-btn.primary{background:#eff6ff;border-color:#93c5fd;color:#1d4ed8;}',
      '.agy-dl-action-btn.primary:hover:not(:disabled){background:#dbeafe;border-color:#60a5fa;}',
      '.agy-dl-action-btn:disabled{opacity:0.65;cursor:wait;}',
      '.agy-dl-bar{position:relative;height:3px;width:100%;background:#e2e8f0;overflow:hidden;}',
      '.agy-dl-bar-fill{position:absolute;left:0;top:0;bottom:0;background:#16a34a;width:100%;transform-origin:left center;transition:width linear;}',
      '.agy-dl-bar-fill.is-loading{width:35%;background:#2563eb;animation:agyDlIndet 1.1s infinite linear;}',
      '.agy-dl-bar-fill.is-error{background:#dc2626;}',
      '@media print{#agy-download-toast-stack{display:none !important;}}'
    ].join('\n');
    (global.document.head || global.document.documentElement).appendChild(style);
  }

  function formatDownloadSize(bytes) {
    var n = Number(bytes);
    if (!isFinite(n) || n <= 0) return '';
    if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(2).replace('.', ',') + ' MB';
    return Math.max(1, Math.round(n / 1024)) + ' KB';
  }

  function getBasename(p) {
    var s = String(p || '').trim();
    if (!s) return 'documento';
    var parts = s.split(/[\\/]/);
    return parts[parts.length - 1] || 'documento';
  }

  function getDownloadToastStack() {
    ensureDownloadToastStyles();
    var stack = global.document.getElementById('agy-download-toast-stack');
    if (!stack) {
      stack = global.document.createElement('div');
      stack.id = 'agy-download-toast-stack';
      stack.setAttribute('aria-live', 'polite');
      (global.document.body || global.document.documentElement).appendChild(stack);
    }
    return stack;
  }

  function showDownloadToast(info) {
    if (typeof global.document === 'undefined') {
      return { update: function () {}, close: function () {} };
    }
    var opts = info && typeof info === 'object' ? info : {};
    var stack = getDownloadToastStack();
    var toastId = opts.id || ('agy-dl-toast-' + (++dlToastSeq));
    var el = global.document.getElementById(toastId);
    if (!el) {
      while (stack.children.length >= DL_TOAST_MAX) {
        stack.removeChild(stack.firstElementChild);
      }
      el = global.document.createElement('div');
      el.id = toastId;
      el.className = 'agy-dl-toast';
      stack.appendChild(el);
    }

    if (el.__agyDismissTimer) {
      global.clearTimeout(el.__agyDismissTimer);
      el.__agyDismissTimer = null;
    }

    var state = opts.state || 'done';
    var destPath = String(opts.destPath || '').trim();
    var destName = String(opts.destName || getBasename(destPath || opts.filename || 'documento')).trim();
    var downloadsDir = String(opts.downloadsDir || '').trim();
    var folderLabel = downloadsDir ? getBasename(downloadsDir) : 'Download';
    var sizeLabel = formatDownloadSize(opts.size);
    var autoCloseMs = typeof opts.autoCloseMs === 'number' ? opts.autoCloseMs : DL_TOAST_DEFAULT_MS;

    el.className = 'agy-dl-toast' + (state === 'error' ? ' is-error' : '');
    el.innerHTML = '';

    var body = global.document.createElement('div');
    body.className = 'agy-dl-toast-body';

    var head = global.document.createElement('div');
    head.className = 'agy-dl-toast-head';

    var icon = global.document.createElement('div');
    icon.className = 'agy-dl-icon ' + state;
    icon.textContent = state === 'loading' ? '⏳' : (state === 'error' ? '!' : '✓');
    head.appendChild(icon);

    var infoBox = global.document.createElement('div');
    infoBox.className = 'agy-dl-info';

    var canOpenDisk = (state === 'done' && Boolean(destPath));
    var titleEl = global.document.createElement(canOpenDisk ? 'button' : 'div');
    if (canOpenDisk) titleEl.type = 'button';
    titleEl.className = 'agy-dl-name' + (canOpenDisk ? ' is-clickable' : '');
    titleEl.textContent = destName;
    if (destPath) titleEl.title = destPath;
    infoBox.appendChild(titleEl);

    var metaEl = global.document.createElement('div');
    metaEl.className = 'agy-dl-meta';
    if (state === 'loading') {
      metaEl.textContent = opts.message || 'Salvataggio nella cartella Download...';
    } else if (state === 'error') {
      metaEl.textContent = opts.message || 'Salvataggio non riuscito.';
    } else if (canOpenDisk) {
      metaEl.textContent = 'Salvato in ' + folderLabel + (sizeLabel ? (' · ' + sizeLabel) : '');
      metaEl.title = destPath;
    } else {
      metaEl.textContent = opts.message || 'Download avviato nel browser';
    }
    infoBox.appendChild(metaEl);
    head.appendChild(infoBox);

    var closeBtn = global.document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'agy-dl-close';
    closeBtn.textContent = '✕';
    closeBtn.title = 'Chiudi notifica';
    closeBtn.setAttribute('aria-label', 'Chiudi notifica');
    head.appendChild(closeBtn);
    body.appendChild(head);

    function closeNow() {
      if (el.__agyDismissTimer) {
        global.clearTimeout(el.__agyDismissTimer);
        el.__agyDismissTimer = null;
      }
      if (el && el.parentNode) el.parentNode.removeChild(el);
    }

    closeBtn.addEventListener('click', closeNow);

    var barFill = null;
    function startCountdown(ms) {
      if (el.__agyDismissTimer) {
        global.clearTimeout(el.__agyDismissTimer);
        el.__agyDismissTimer = null;
      }
      if (!ms || ms <= 0) return;
      if (barFill) {
        barFill.style.transition = 'none';
        barFill.style.width = '100%';
        void barFill.offsetWidth;
        barFill.style.transition = 'width ' + ms + 'ms linear';
        barFill.style.width = '0%';
      }
      el.__agyDismissTimer = global.setTimeout(closeNow, ms);
    }

    function pauseCountdown() {
      if (el.__agyDismissTimer) {
        global.clearTimeout(el.__agyDismissTimer);
        el.__agyDismissTimer = null;
      }
      if (barFill && state !== 'loading') {
        barFill.style.transition = 'none';
        barFill.style.width = '100%';
      }
    }

    function triggerOpenNative(btn) {
      if (!destPath) return;
      var orig = btn ? btn.textContent : '';
      if (btn) btn.disabled = true;
      global.fetch(getApiUrl('api/open-native?file=' + encodeURIComponent(destPath)))
        .then(function (r) {
          return r.json().catch(function () { return { ok: r.ok }; }).then(function (d) {
            return { ok: r.ok && d && d.ok !== false, data: d };
          });
        })
        .then(function (res) {
          if (res.ok) {
            if (btn) btn.textContent = '✓ Aperto';
            metaEl.textContent = 'Aperto con il programma predefinito';
          } else {
            if (btn) btn.textContent = 'Usa Apri cartella';
            metaEl.textContent = (res.data && res.data.error) ? res.data.error : 'Apertura diretta non disponibile';
          }
          global.setTimeout(function () {
            if (btn && btn.isConnected) {
              btn.textContent = orig;
              btn.disabled = false;
            }
          }, 2200);
        })
        .catch(function () {
          if (btn && btn.isConnected) {
            btn.textContent = 'Errore apertura';
            global.setTimeout(function () {
              if (btn.isConnected) {
                btn.textContent = orig;
                btn.disabled = false;
              }
            }, 2200);
          }
        });
    }

    function triggerReveal(btn) {
      if (!destPath) return;
      var orig = btn ? btn.textContent : '';
      if (btn) btn.disabled = true;
      global.fetch(getApiUrl('api/reveal?file=' + encodeURIComponent(destPath) + '&json=1'))
        .then(function (r) { return r.json().catch(function () { return { ok: r.ok }; }); })
        .then(function (d) {
          if (btn) btn.textContent = (d && d.ok !== false) ? '✓ Aperta' : 'Errore';
          global.setTimeout(function () {
            if (btn && btn.isConnected) {
              btn.textContent = orig;
              btn.disabled = false;
            }
          }, 2200);
        })
        .catch(function () {
          if (btn && btn.isConnected) {
            btn.textContent = 'Errore';
            global.setTimeout(function () {
              if (btn.isConnected) {
                btn.textContent = orig;
                btn.disabled = false;
              }
            }, 2200);
          }
        });
    }

    if (canOpenDisk) {
      titleEl.addEventListener('click', function () { triggerOpenNative(openBtn); });

      var actions = global.document.createElement('div');
      actions.className = 'agy-dl-actions';

      var openBtn = global.document.createElement('button');
      openBtn.type = 'button';
      openBtn.className = 'agy-dl-action-btn primary';
      openBtn.textContent = '📄 Apri file';
      openBtn.title = 'Apri ' + destName;
      openBtn.addEventListener('click', function () { triggerOpenNative(openBtn); });

      var folderBtn = global.document.createElement('button');
      folderBtn.type = 'button';
      folderBtn.className = 'agy-dl-action-btn';
      folderBtn.textContent = '📂 Apri cartella';
      folderBtn.title = 'Mostra in Esplora Risorse';
      folderBtn.addEventListener('click', function () { triggerReveal(folderBtn); });

      actions.appendChild(openBtn);
      actions.appendChild(folderBtn);
      body.appendChild(actions);
    }

    el.appendChild(body);

    var bar = global.document.createElement('div');
    bar.className = 'agy-dl-bar';
    barFill = global.document.createElement('div');
    barFill.className = 'agy-dl-bar-fill' + (state === 'loading' ? ' is-loading' : (state === 'error' ? ' is-error' : ''));
    bar.appendChild(barFill);
    el.appendChild(bar);

    if (!el.__agyHoverBound) {
      el.__agyHoverBound = true;
      el.addEventListener('mouseenter', function () {
        if (typeof el.__agyPause === 'function') el.__agyPause();
      });
      el.addEventListener('mouseleave', function () {
        if (typeof el.__agyResume === 'function') el.__agyResume();
      });
    }
    el.__agyPause = function () {
      if (el.__agyState !== 'loading') pauseCountdown();
    };
    el.__agyResume = function () {
      if (el.__agyState !== 'loading') startCountdown(DL_TOAST_RESUME_MS);
    };
    el.__agyState = state;

    if (state !== 'loading') {
      startCountdown(autoCloseMs);
    }

    return {
      id: toastId,
      update: function (nextOpts) {
        var merged = Object.assign({}, nextOpts || {}, { id: toastId });
        return showDownloadToast(merged);
      },
      close: closeNow
    };
  }

  function triggerBrowserDownloadFallback(url, filename) {
    if (!url || typeof global.document === 'undefined') return;
    var a = global.document.createElement('a');
    a.href = url;
    a.download = filename || 'documento';
    global.document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function downloadFile(filePath, options) {
    var opts = options && typeof options === 'object' ? options : {};
    var cleanPath = String(filePath || '').trim();
    var displayName = String(opts.filename || getBasename(cleanPath)).trim();
    var btn = opts.button || null;
    var origBtnDisabled = btn ? Boolean(btn.disabled) : false;

    if (!cleanPath && !opts.fallbackUrl) {
      return Promise.resolve({ ok: false, error: 'Nessun file selezionato.' });
    }

    if (btn) btn.disabled = true;
    var toast = showDownloadToast({
      state: 'loading',
      destName: displayName,
      message: 'Salvataggio nella cartella Download...'
    });

    function releaseBtn() {
      if (btn && btn.isConnected) btn.disabled = origBtnDisabled;
    }

    if (!cleanPath) {
      triggerBrowserDownloadFallback(opts.fallbackUrl, displayName);
      toast.update({ state: 'done', destName: displayName, message: 'Download avviato nel browser' });
      releaseBtn();
      return Promise.resolve({ ok: true, mode: 'fallback' });
    }

    return global.fetch(getApiUrl('api/copy-downloads?file=' + encodeURIComponent(cleanPath)))
      .then(function (resp) {
        return resp.json().catch(function () { return {}; }).then(function (data) {
          return { ok: resp.ok && data && data.ok, data: data || {} };
        });
      })
      .then(function (res) {
        releaseBtn();
        if (res.ok) {
          toast.update({
            state: 'done',
            destPath: res.data.dest_path || '',
            destName: res.data.dest_name || displayName,
            downloadsDir: res.data.downloads_dir || '',
            size: res.data.size
          });
          if (typeof opts.onSuccess === 'function') {
            try { opts.onSuccess(res.data); } catch (_) {}
          }
          return res.data;
        }
        if (opts.fallbackUrl) {
          triggerBrowserDownloadFallback(opts.fallbackUrl, displayName);
          toast.update({
            state: 'done',
            destName: displayName,
            message: 'Download avviato nel browser'
          });
          return { ok: true, mode: 'fallback' };
        }
        var errMsg = res.data.error || 'Impossibile salvare in Download.';
        toast.update({ state: 'error', destName: displayName, message: errMsg });
        if (typeof opts.onError === 'function') {
          try { opts.onError(new Error(errMsg)); } catch (_) {}
        }
        return { ok: false, error: errMsg };
      })
      .catch(function (err) {
        releaseBtn();
        if (opts.fallbackUrl) {
          triggerBrowserDownloadFallback(opts.fallbackUrl, displayName);
          toast.update({
            state: 'done',
            destName: displayName,
            message: 'Download avviato nel browser'
          });
          return { ok: true, mode: 'fallback' };
        }
        var errMsg = (err && err.message) ? err.message : 'Errore di rete durante il download.';
        toast.update({ state: 'error', destName: displayName, message: errMsg });
        if (typeof opts.onError === 'function') {
          try { opts.onError(err); } catch (_) {}
        }
        return { ok: false, error: errMsg };
      });
  }

  function openNativeFile(filePath, options) {
    var opts = options && typeof options === 'object' ? options : {};
    var cleanPath = String(filePath || '').trim();
    var btn = opts.button || null;
    var origBtnDisabled = btn ? Boolean(btn.disabled) : false;

    if (!cleanPath) {
      showInjectToast('Nessun file attivo da aprire.', true);
      return Promise.resolve({ ok: false, error: 'Nessun file selezionato.' });
    }

    if (btn) btn.disabled = true;
    function releaseBtn() {
      if (btn && btn.isConnected) btn.disabled = origBtnDisabled;
    }

    return global.fetch(getApiUrl('api/open-native?file=' + encodeURIComponent(cleanPath)), {
      cache: 'no-store'
    })
      .then(function (resp) {
        return resp.json().catch(function () { return {}; }).then(function (data) {
          return { ok: resp.ok && data && data.ok !== false, data: data || {} };
        });
      })
      .then(function (res) {
        releaseBtn();
        if (res.ok) {
          showInjectToast(opts.message || 'Aperto con programma predefinito', false);
          if (typeof opts.onSuccess === 'function') {
            try { opts.onSuccess(res.data); } catch (_) {}
          }
          return res.data;
        }
        var errMsg = (res.data && res.data.error) ? res.data.error : 'Impossibile aprire il file con il programma predefinito.';
        showInjectToast(errMsg, true);
        if (typeof opts.onError === 'function') {
          try { opts.onError(new Error(errMsg)); } catch (_) {}
        }
        return { ok: false, error: errMsg };
      })
      .catch(function (err) {
        releaseBtn();
        var errMsg = (err && err.message) ? err.message : 'Errore di rete durante apertura file.';
        showInjectToast(errMsg, true);
        if (typeof opts.onError === 'function') {
          try { opts.onError(err); } catch (_) {}
        }
        return { ok: false, error: errMsg };
      });
  }

  function revealFileInExplorer(filePath, options) {
    var opts = options && typeof options === 'object' ? options : {};
    var cleanPath = String(filePath || '').trim();
    var btn = opts.button || null;
    var origBtnDisabled = btn ? Boolean(btn.disabled) : false;

    if (!cleanPath) {
      showInjectToast('Nessun file attivo da mostrare.', true);
      return Promise.resolve({ ok: false, error: 'Nessun file selezionato.' });
    }

    if (btn) btn.disabled = true;
    function releaseBtn() {
      if (btn && btn.isConnected) btn.disabled = origBtnDisabled;
    }

    return global.fetch(getApiUrl('api/reveal?file=' + encodeURIComponent(cleanPath) + '&json=1'), {
      cache: 'no-store'
    })
      .then(function (resp) {
        return resp.json().catch(function () { return {}; }).then(function (data) {
          return { ok: resp.ok && data && data.ok !== false, data: data || {} };
        });
      })
      .then(function (res) {
        releaseBtn();
        if (res.ok) {
          showInjectToast(opts.message || 'Cartella aperta in Esplora Risorse', false);
          if (typeof opts.onSuccess === 'function') {
            try { opts.onSuccess(res.data); } catch (_) {}
          }
          return res.data;
        }
        var errMsg = (res.data && res.data.error) ? res.data.error : 'Impossibile aprire la cartella in Esplora Risorse.';
        showInjectToast(errMsg, true);
        if (typeof opts.onError === 'function') {
          try { opts.onError(new Error(errMsg)); } catch (_) {}
        }
        return { ok: false, error: errMsg };
      })
      .catch(function (err) {
        releaseBtn();
        var errMsg = (err && err.message) ? err.message : 'Errore di rete durante apertura cartella.';
        showInjectToast(errMsg, true);
        if (typeof opts.onError === 'function') {
          try { opts.onError(err); } catch (_) {}
        }
        return { ok: false, error: errMsg };
      });
  }

  // 9. ADAPTIVE OVERFLOW TOOLBAR (PRIORITY+ WITH 35% 2-ROW WRAP THRESHOLD)
  function ensureAdaptiveToolbarStyles() {
    if (typeof global.document === 'undefined') return;
    if (global.document.getElementById('agy-adaptive-toolbar-style')) return;
    var style = global.document.createElement('style');
    style.id = 'agy-adaptive-toolbar-style';
    style.textContent = [
      '.agy-tb-enhanced { box-sizing: border-box; }',
      '.agy-tb-measuring { flex-wrap: nowrap !important; overflow: visible !important; }',
      '.agy-tb-measuring .agy-tb-item, .agy-tb-mode-overflow .agy-tb-item, .agy-tb-mode-wrap-overflow .agy-tb-item { margin-left: 0 !important; }',
      '.agy-tb-mode-single, .agy-tb-mode-overflow { flex-wrap: nowrap !important; overflow: visible !important; }',
      '.agy-tb-mode-wrap, .agy-tb-mode-wrap-overflow { flex-wrap: wrap !important; overflow: visible !important; }',
      '.agy-tb-group-empty, .agy-tb-sep-hidden, .agy-tb-item-hidden { display: none !important; }',
      '.agy-tb-last-group { border-right: none !important; padding-right: 0 !important; margin-right: 0 !important; }',
      '.agy-tb-unit { display: inline-flex; align-items: center; gap: 3px; flex-shrink: 0; }',
      '.agy-tb-more-btn { display: none; align-items: center; justify-content: center; height: 24px; min-width: 26px; padding: 0 6px; margin-left: auto; flex-shrink: 0; border-radius: 3px; background: #e2e8f0; border: 1px solid #cbd5e1; color: #0f172a; font-weight: 700; font-size: 13px; line-height: 1; cursor: pointer; transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease; user-select: none; }',
      '.agy-tb-mode-overflow > .agy-tb-more-btn, .agy-tb-mode-wrap-overflow > .agy-tb-more-btn { display: inline-flex !important; }',
      '.agy-tb-more-btn:hover, .agy-tb-more-btn.active { background-color: var(--agy-tb-accent, #185abd); color: #ffffff; border-color: var(--agy-tb-accent, #185abd); }',
      '.agy-tb-popover { display: none; position: fixed; z-index: 2500; background: #ffffff; border: 1px solid #cbd5e1; border-radius: 6px; box-shadow: 0 10px 28px rgba(15, 23, 42, 0.24), 0 2px 8px rgba(15, 23, 42, 0.12); padding: 6px 8px; max-width: min(380px, calc(100vw - 16px)); box-sizing: border-box; }',
      '.agy-tb-popover.open { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; }',
      '.agy-tb-popover .agy-tb-item { margin-left: 0 !important; }',
      '@media print { .agy-tb-more-btn, .agy-tb-popover { display: none !important; } }'
    ].join('\n');
    (global.document.head || global.document.documentElement).appendChild(style);
  }

  function initAdaptiveToolbar(target, options) {
    if (typeof global.document === 'undefined') return null;
    var toolbar = typeof target === 'string'
      ? global.document.querySelector(target)
      : target;
    if (!toolbar || toolbar.nodeType !== 1) return null;

    if (toolbar.__agyAdaptiveToolbar) {
      toolbar.__agyAdaptiveToolbar.relayout();
      return toolbar.__agyAdaptiveToolbar;
    }

    var opts = options && typeof options === 'object' ? options : {};
    var wrapThreshold = typeof opts.wrapThreshold === 'number' ? opts.wrapThreshold : 0.35;
    var maxRows = (typeof opts.maxRows === 'number' && opts.maxRows > 0) ? Math.floor(opts.maxRows) : 0;
    var hidePastRowSelector = typeof opts.hidePastRowSelector === 'string' ? opts.hidePastRowSelector : '';
    var hidePastRowMax = (typeof opts.hidePastRowMax === 'number' && opts.hidePastRowMax > 0) ? Math.floor(opts.hidePastRowMax) : 2;
    var accent = opts.accent || '#185abd';
    var groupSelector = opts.groupSelector || '.ribbon-group, .toolbar-group';
    var separatorSelector = opts.separatorSelector || '.toolbar-divider, .ribbon-sep';

    ensureAdaptiveToolbarStyles();
    toolbar.classList.add('agy-tb-enhanced');
    toolbar.style.setProperty('--agy-tb-accent', accent);

    var items = [];
    var groups = [];
    var separators = [];

    function registerItem(el, group) {
      if (!el || el.nodeType !== 1) return;
      if (el.classList.contains('agy-tb-more-btn')) return;
      el.classList.add('agy-tb-item');
      var slot = global.document.createComment('agy-tb-slot');
      if (el.parentNode) {
        el.parentNode.insertBefore(slot, el.nextSibling);
      }
      var rawWeight = parseInt(el.getAttribute('data-tb-weight') || '', 10);
      var weight = (!isNaN(rawWeight) && rawWeight > 0)
        ? rawWeight
        : (el.classList.contains('agy-zoom-group') ? 3 : 1);
      items.push({ el: el, slot: slot, group: group || null, weight: weight });
    }

    var directChildren = Array.prototype.slice.call(toolbar.children);
    for (var i = 0; i < directChildren.length; i++) {
      var child = directChildren[i];
      if (!child || child.nodeType !== 1) continue;
      if (child.classList.contains('agy-tb-more-btn')) continue;
      if (separatorSelector && child.matches && child.matches(separatorSelector)) {
        separators.push(child);
      } else if (groupSelector && child.matches && child.matches(groupSelector)) {
        var displayVal = '';
        try { displayVal = global.getComputedStyle(child).display; } catch (_) {}
        var subChildren = Array.prototype.slice.call(child.children);
        if (displayVal === 'contents') {
          for (var j = 0; j < subChildren.length; j++) {
            registerItem(subChildren[j], null);
          }
        } else {
          groups.push(child);
          for (var k = 0; k < subChildren.length; k++) {
            registerItem(subChildren[k], child);
          }
        }
      } else {
        registerItem(child, null);
      }
    }

    var moreBtn = global.document.createElement('button');
    moreBtn.type = 'button';
    moreBtn.className = 'agy-tb-more-btn';
    moreBtn.setAttribute('aria-haspopup', 'true');
    moreBtn.setAttribute('aria-expanded', 'false');
    moreBtn.setAttribute('aria-label', 'Altri strumenti');
    moreBtn.title = 'Altri strumenti';
    moreBtn.textContent = '⋯';
    toolbar.appendChild(moreBtn);

    var popoverEl = global.document.createElement('div');
    popoverEl.className = 'agy-tb-popover';
    popoverEl.setAttribute('role', 'menu');
    (global.document.body || global.document.documentElement).appendChild(popoverEl);

    var isOpen = false;
    var lastWidth = 0;
    var rafId = null;
    var destroyed = false;

    function positionPopover() {
      if (!moreBtn.isConnected) return;
      var r = moreBtn.getBoundingClientRect();
      var vh = global.innerHeight || 768;
      var vw = global.innerWidth || 1024;
      popoverEl.style.top = Math.min(vh - 48, Math.round(r.bottom + 4)) + 'px';
      popoverEl.style.right = Math.max(8, Math.round(vw - r.right)) + 'px';
      popoverEl.style.left = 'auto';
    }

    function openPopover() {
      if (popoverEl.children.length === 0) return;
      isOpen = true;
      popoverEl.classList.add('open');
      moreBtn.classList.add('active');
      moreBtn.setAttribute('aria-expanded', 'true');
      positionPopover();
    }

    function closePopover() {
      isOpen = false;
      popoverEl.classList.remove('open');
      moreBtn.classList.remove('active');
      moreBtn.setAttribute('aria-expanded', 'false');
    }

    function togglePopover(e) {
      if (e) e.stopPropagation();
      if (isOpen) {
        closePopover();
      } else {
        openPopover();
      }
    }

    moreBtn.addEventListener('click', togglePopover);

    function onDocClick(e) {
      if (!isOpen) return;
      var t = e.target;
      if (!t) return;
      if (moreBtn.contains(t) || popoverEl.contains(t)) return;
      if (t.closest && (t.closest('.stamp-popover') || t.closest('.popover-menu'))) return;
      closePopover();
    }

    function onDocKeyDown(e) {
      if (isOpen && e.key === 'Escape') {
        closePopover();
      }
    }

    global.document.addEventListener('click', onDocClick);
    global.document.addEventListener('keydown', onDocKeyDown);

    function restoreAll() {
      for (var m = 0; m < items.length; m++) {
        var it = items[m];
        it.el.classList.remove('agy-tb-item-hidden');
        if (it.slot && it.slot.parentNode) {
          it.slot.parentNode.insertBefore(it.el, it.slot);
        }
      }
      for (var g = 0; g < groups.length; g++) {
        groups[g].classList.remove('agy-tb-group-empty', 'agy-tb-last-group');
      }
      for (var s = 0; s < separators.length; s++) {
        separators[s].classList.remove('agy-tb-sep-hidden');
      }
    }

    function cleanupDecorations(isOverflowMode) {
      var nonEmptyGroups = [];
      for (var g = 0; g < groups.length; g++) {
        var grp = groups[g];
        var hasItem = Boolean(grp.querySelector('.agy-tb-item:not(.agy-tb-item-hidden)'));
        if (!hasItem) {
          grp.classList.add('agy-tb-group-empty');
          grp.classList.remove('agy-tb-last-group');
        } else {
          grp.classList.remove('agy-tb-group-empty');
          grp.classList.remove('agy-tb-last-group');
          nonEmptyGroups.push(grp);
        }
      }
      if (nonEmptyGroups.length > 0 && isOverflowMode) {
        nonEmptyGroups[nonEmptyGroups.length - 1].classList.add('agy-tb-last-group');
      }

      var lastVisible = null;
      var lastSep = null;
      var children = toolbar.children;
      for (var c = 0; c < children.length; c++) {
        var ch = children[c];
        if (!ch || ch === moreBtn) continue;
        var isSep = separatorSelector && ch.matches && ch.matches(separatorSelector);
        if (isSep) {
          ch.classList.remove('agy-tb-sep-hidden');
          if (!lastVisible || lastVisible === 'sep') {
            ch.classList.add('agy-tb-sep-hidden');
          } else {
            lastVisible = 'sep';
            lastSep = ch;
          }
        } else {
          if (ch.classList.contains('agy-tb-group-empty')) continue;
          var st = '';
          try { st = global.getComputedStyle(ch).display; } catch (_) {}
          if (st === 'none') continue;
          lastVisible = 'content';
          lastSep = null;
        }
      }
      if (lastSep) {
        lastSep.classList.add('agy-tb-sep-hidden');
      }
    }

    function setMode(mode) {
      toolbar.classList.remove('agy-tb-measuring', 'agy-tb-mode-single', 'agy-tb-mode-overflow', 'agy-tb-mode-wrap', 'agy-tb-mode-wrap-overflow');
      if (mode) {
        toolbar.classList.add('agy-tb-' + mode);
      }
    }

    function measureRowInfo(elList) {
      var rowCenters = [];
      var raw = [];
      for (var i = 0; i < elList.length; i++) {
        var el = elList[i];
        if (!el || !el.isConnected) continue;
        var rect = el.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) continue;
        var cy = rect.top + rect.height / 2;
        var clusterIdx = -1;
        for (var c = 0; c < rowCenters.length; c++) {
          if (Math.abs(cy - rowCenters[c]) <= 10) {
            clusterIdx = c;
            break;
          }
        }
        if (clusterIdx === -1) {
          clusterIdx = rowCenters.length;
          rowCenters.push(cy);
        }
        raw.push({ el: el, cy: cy, rect: rect });
      }
      rowCenters.sort(function (a, b) { return a - b; });
      var map = new Map();
      for (var j = 0; j < raw.length; j++) {
        var r = raw[j];
        var bestRow = 1;
        var bestDist = Infinity;
        for (var k = 0; k < rowCenters.length; k++) {
          var d = Math.abs(r.cy - rowCenters[k]);
          if (d < bestDist) {
            bestDist = d;
            bestRow = k + 1;
          }
        }
        map.set(r.el, { row: bestRow, rect: r.rect });
      }
      return { totalRows: rowCenters.length, map: map };
    }

    function applyWrapLayout(activeItems, padR, wasOpen) {
      restoreAll();
      setMode('mode-wrap');
      cleanupDecorations(false);

      if (hidePastRowSelector) {
        var hideInfo = measureRowInfo(activeItems.map(function (a) { return a.el; }));
        var hidAny = false;
        for (var h = 0; h < activeItems.length; h++) {
          var hEl = activeItems[h].el;
          if (hEl.matches && hEl.matches(hidePastRowSelector)) {
            var hMeta = hideInfo.map.get(hEl);
            if (hMeta && hMeta.row > hidePastRowMax) {
              hEl.classList.add('agy-tb-item-hidden');
              hidAny = true;
            }
          }
        }
        if (hidAny) {
          cleanupDecorations(false);
        }
      }

      if (!maxRows) {
        closePopover();
        return;
      }

      var wrapActive = activeItems.filter(function (a) {
        return !a.el.classList.contains('agy-tb-item-hidden');
      });
      var rowInfo = measureRowInfo(wrapActive.map(function (a) { return a.el; }));
      if (rowInfo.totalRows <= maxRows) {
        closePopover();
        return;
      }

      setMode('mode-wrap-overflow');
      var keepCount = wrapActive.length;
      for (var w = 0; w < wrapActive.length; w++) {
        var wMeta = rowInfo.map.get(wrapActive[w].el);
        if (wMeta && wMeta.row > maxRows) {
          keepCount = w;
          break;
        }
      }
      for (var p = keepCount; p < wrapActive.length; p++) {
        popoverEl.appendChild(wrapActive[p].el);
      }
      cleanupDecorations(true);

      var guard = 0;
      while (keepCount > 0 && guard < wrapActive.length) {
        guard++;
        var checkEls = wrapActive.slice(0, keepCount).map(function (a) { return a.el; });
        checkEls.push(moreBtn);
        var checkInfo = measureRowInfo(checkEls);
        var btnMeta = checkInfo.map.get(moreBtn);
        var curTbRect = toolbar.getBoundingClientRect();
        if (
          btnMeta &&
          btnMeta.row <= maxRows &&
          checkInfo.totalRows <= maxRows &&
          btnMeta.rect.right <= curTbRect.right - padR + 1.5
        ) {
          break;
        }
        keepCount--;
        popoverEl.insertBefore(wrapActive[keepCount].el, popoverEl.firstChild);
        cleanupDecorations(true);
      }

      var overflowCount = popoverEl.children.length;
      moreBtn.title = 'Altri strumenti (' + overflowCount + ')';
      moreBtn.setAttribute('aria-label', 'Altri strumenti (' + overflowCount + ')');

      if (wasOpen && overflowCount > 0) {
        openPopover();
      } else {
        closePopover();
      }
    }

    function layout(force) {
      if (destroyed) return;
      if (!toolbar.isConnected || toolbar.offsetParent === null || toolbar.clientWidth <= 20) {
        lastWidth = 0;
        closePopover();
        return;
      }
      var curWidth = toolbar.clientWidth;
      if (!force && Math.abs(curWidth - lastWidth) < 1) return;
      lastWidth = curWidth;
      var wasOpen = isOpen;

      restoreAll();
      setMode('measuring');

      var cs = global.getComputedStyle(toolbar);
      var padL = parseFloat(cs.paddingLeft) || 0;
      var padR = parseFloat(cs.paddingRight) || 0;
      var colGap = parseFloat(cs.columnGap) || parseFloat(cs.gap) || 0;
      var tbRect = toolbar.getBoundingClientRect();
      var contentLeft = tbRect.left + padL;
      var innerWidth = curWidth - padL - padR;

      var activeItems = [];
      var totalWeight = 0;
      for (var i = 0; i < items.length; i++) {
        var it = items[i];
        var itemDisplay = '';
        try { itemDisplay = global.getComputedStyle(it.el).display; } catch (_) {}
        if (itemDisplay === 'none') continue;
        var rect = it.el.getBoundingClientRect();
        if (rect.width <= 0) continue;
        activeItems.push({
          el: it.el,
          slot: it.slot,
          group: it.group,
          weight: it.weight,
          rightOffset: rect.right - contentLeft
        });
        totalWeight += it.weight;
      }

      if (activeItems.length === 0 || totalWeight === 0) {
        setMode('mode-single');
        cleanupDecorations(false);
        closePopover();
        return;
      }

      if (activeItems[activeItems.length - 1].rightOffset <= innerWidth + 0.5) {
        setMode('mode-single');
        cleanupDecorations(false);
        closePopover();
        return;
      }

      var moreReserve = Math.max(34, 28 + colGap + 2);
      var limit = innerWidth - moreReserve;

      var fitCount = 0;
      for (var f = 0; f < activeItems.length; f++) {
        if (activeItems[f].rightOffset <= limit) {
          fitCount = f + 1;
        } else {
          break;
        }
      }

      var overflowWeight = 0;
      for (var o = fitCount; o < activeItems.length; o++) {
        overflowWeight += activeItems[o].weight;
      }
      var overflowRatio = overflowWeight / totalWeight;

      if (overflowRatio >= wrapThreshold) {
        applyWrapLayout(activeItems, padR, wasOpen);
        return;
      }

      setMode('mode-overflow');
      for (var p = fitCount; p < activeItems.length; p++) {
        popoverEl.appendChild(activeItems[p].el);
      }
      cleanupDecorations(true);

      // Post-move safety guard: ensure ⋯ never overflows or wraps onto a second row
      var guard = 0;
      while (fitCount > 0 && guard < activeItems.length) {
        guard++;
        var btnRect = moreBtn.getBoundingClientRect();
        var curTbRect = toolbar.getBoundingClientRect();
        if (btnRect.right <= curTbRect.right - padR + 1.5 && btnRect.top < curTbRect.top + 28) {
          break;
        }
        fitCount--;
        var moveItem = activeItems[fitCount];
        popoverEl.insertBefore(moveItem.el, popoverEl.firstChild);
        overflowWeight += moveItem.weight;
        if ((overflowWeight / totalWeight) >= wrapThreshold) {
          applyWrapLayout(activeItems, padR, wasOpen);
          return;
        }
        cleanupDecorations(true);
      }

      var overflowCount = popoverEl.children.length;
      moreBtn.title = 'Altri strumenti (' + overflowCount + ')';
      moreBtn.setAttribute('aria-label', 'Altri strumenti (' + overflowCount + ')');

      if (wasOpen && overflowCount > 0) {
        openPopover();
      } else {
        closePopover();
      }
    }

    function scheduleLayout(force) {
      if (rafId !== null) {
        if (force) {
          if (typeof global.cancelAnimationFrame === 'function') {
            global.cancelAnimationFrame(rafId);
          }
          rafId = null;
        } else {
          return;
        }
      }
      if (typeof global.requestAnimationFrame === 'function') {
        rafId = global.requestAnimationFrame(function () {
          rafId = null;
          layout(Boolean(force));
        });
      } else {
        layout(Boolean(force));
      }
    }

    var resizeObserver = null;
    if (typeof global.ResizeObserver === 'function') {
      try {
        resizeObserver = new global.ResizeObserver(function () {
          scheduleLayout(false);
        });
        resizeObserver.observe(toolbar);
      } catch (_) {}
    }

    function onWindowResize() {
      scheduleLayout(false);
    }
    global.addEventListener('resize', onWindowResize);

    if (global.document.fonts && global.document.fonts.ready && typeof global.document.fonts.ready.then === 'function') {
      global.document.fonts.ready.then(function () {
        if (!destroyed) scheduleLayout(true);
      }).catch(function () {});
    }

    var controller = {
      relayout: function () {
        lastWidth = 0;
        layout(true);
      },
      close: closePopover,
      destroy: function () {
        destroyed = true;
        if (rafId !== null && typeof global.cancelAnimationFrame === 'function') {
          global.cancelAnimationFrame(rafId);
          rafId = null;
        }
        if (resizeObserver) {
          try { resizeObserver.disconnect(); } catch (_) {}
          resizeObserver = null;
        }
        global.removeEventListener('resize', onWindowResize);
        global.document.removeEventListener('click', onDocClick);
        global.document.removeEventListener('keydown', onDocKeyDown);
        restoreAll();
        if (moreBtn.parentNode) moreBtn.parentNode.removeChild(moreBtn);
        if (popoverEl.parentNode) popoverEl.parentNode.removeChild(popoverEl);
        toolbar.classList.remove('agy-tb-enhanced', 'agy-tb-measuring', 'agy-tb-mode-single', 'agy-tb-mode-overflow', 'agy-tb-mode-wrap', 'agy-tb-mode-wrap-overflow');
        delete toolbar.__agyAdaptiveToolbar;
      }
    };

    toolbar.__agyAdaptiveToolbar = controller;
    layout(true);
    return controller;
  }

  var api = {
    getBasePath: getBasePath,
    getApiUrl: getApiUrl,
    getPageUrl: getPageUrl,
    getSse: getSse,
    closeSse: closeSse,
    onSse: onSse,
    getSseStatus: getSseStatus,
    onSseStatus: onSseStatus,
    openFile: openFile,
    openGDoc: openGDoc,
    openGSheet: openGSheet,
    extractDocId: extractDocId,
    extractSheetId: extractSheetId,
    goHome: goHome,
    openSplit: openSplit,
    navigateTo: navigateTo,
    injectToChat: injectToChat,
    injectTextToChat: injectTextToChat,
    clearChatRef: clearChatRef,
    setEditorState: setEditorState,
    getEditorState: function () { return currentEditorState; },
    initZoom: initZoom,
    initAdaptiveToolbar: initAdaptiveToolbar,
    downloadFile: downloadFile,
    openNativeFile: openNativeFile,
    revealFileInExplorer: revealFileInExplorer,
    showDownloadToast: showDownloadToast,
    clientId: clientId,
    getContext: function () { return currentContext; },
    resolveContext: resolveContext,
    updateContext: updateContext,
    sendPresence: sendPresence,
    isCurrentlyVisible: isCurrentlyVisible,
    isRafAlive: isRafAlive,
    normalizeFilePath: normalizeFilePath,
    isSameFilePath: isSameFilePath,
    matchesFileEvent: matchesFileEvent,
    watchFileChanges: watchFileChanges,
    checkFileFreshness: checkFileFreshness,
    hasFileWatchers: hasFileWatchers,
    onWake: onWake
  };

  global.AntigravitySidecarNav = api;

  function syncUrlToContext() {
    try {
      if (currentContext.embed || !currentContext.view || currentContext.view === 'launcher') return;
      if (!global.history || typeof global.history.replaceState !== 'function' || !global.location) return;
      var params = getSearchParams();
      var explicitKeys = [
        'file', 'docx', 'xlsx', 'pdf', 'eml', 'ics', 'vcf', 'text',
        'sqlite', 'db', 'xml', 'html', 'gdoc', 'doc', 'gsheet', 'sheet',
        'left', 'right', 'view'
      ];
      for (var i = 0; i < explicitKeys.length; i++) {
        var val = params.get(explicitKeys[i]);
        if (val !== null && String(val).trim() !== '') {
          return;
        }
      }
      var qs = '';
      if (currentContext.view === 'gdoc' && (currentContext.docId || currentContext.file)) {
        qs = '?gdoc=' + encodeURIComponent(extractDocId(currentContext.docId || currentContext.file));
      } else if (currentContext.view === 'gsheet' && (currentContext.sheetId || currentContext.file)) {
        qs = '?gsheet=' + encodeURIComponent(extractSheetId(currentContext.sheetId || currentContext.file));
      } else if (currentContext.view === 'split' && (currentContext.left || currentContext.right)) {
        var parts = [];
        if (currentContext.left) parts.push('left=' + encodeURIComponent(currentContext.left));
        if (currentContext.right) parts.push('right=' + encodeURIComponent(currentContext.right));
        qs = '?' + parts.join('&');
      } else if (currentContext.file) {
        qs = '?file=' + encodeURIComponent(currentContext.file);
        if (currentContext.view === 'sepa') qs += '&view=sepa';
      }
      if (!qs) return;
      global.history.replaceState(null, '', getPageUrl(qs));
    } catch (_) {}
  }

  // Auto-init shared SSE so navigate_to broadcasts work out of the box on every page (only when visible)
  if (typeof global.document !== 'undefined') {
    if (global.document.readyState === 'loading') {
      global.document.addEventListener('DOMContentLoaded', function () {
        startPresenceWatchdogs();
        updateResolvedContext();
        syncUrlToContext();
        mountCiteInChatButton();
        if (!isHiddenOrCollapsed()) {
          getSse();
        }
      }, { once: true });
    } else {
      startPresenceWatchdogs();
      updateResolvedContext();
      syncUrlToContext();
      mountCiteInChatButton();
      if (!isHiddenOrCollapsed()) {
        getSse();
      }
    }
  }
})(typeof window !== 'undefined' ? window : globalThis);
