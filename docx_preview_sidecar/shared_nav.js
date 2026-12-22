/**
 * Antigravity Sidecar Shared Navigation, Context & Presence Helper
 * Preserves reverse-proxy base paths, maintains a single shared EventSource,
 * and tracks active client presence and viewer context across all suite modules.
 */
(function (global) {
  'use strict';

  var GATEWAY_SIDECAR_PREFIX_RE = /^(\/gateway\/v\d+\/sidecars\/(?:[^\/]+%2f[^\/]+|[^\/]+(?:\/(?!(?:api|assets|static|vendor|launcher|excel|pdf|fatturapa|sepa|sqlite|eml|ics|vcf|split)(?:\/|$))[^\/.]+(?=\/|$))?))(?=\/|$)/i;
  var KNOWN_ROUTE_SUFFIX_RE = /\/(?:(?:api|assets|static|vendor)(?:\/.*)?|index\.html|launcher\.html|launcher|excel_editor\.html|excel|pdf_editor\.html|pdf|fatturapa_viewer\.html|fatturapa|sepa_viewer\.html|sepa|sqlite_viewer\.html|sqlite|eml_viewer\.html|eml|ics_viewer\.html|ics|vcf_viewer\.html|vcf|split_viewer\.html|split|shared_nav\.js)\/?$/i;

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
  var currentDirtyState = { isDirty: false, hasDraft: false };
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
    return (Date.now() - lastRafAt) < 2000;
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
        bodyIntersecting = isIntersecting;

        if (!isIntersecting) {
          lastReportedVisible = false;
          currentContext.visible = false;
          sendPresence('update', { visible: false, rafAlive: false });
        } else {
          if (isRafAlive() && !isHiddenOrCollapsed()) {
            lastReportedVisible = true;
            rafPaused = false;
            currentContext.visible = true;
            currentContext.focused = hasFocusNow();
            sendPresence('update', { visible: true, rafAlive: true, focused: currentContext.focused });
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

  var watchdogTimer = null;
  function startWatchdog() {
    if (watchdogTimer) return;
    lastHeartbeatSentAt = Date.now();
    watchdogTimer = global.setInterval(function () {
      var now = Date.now();
      var rafAlive = isRafAlive();
      var currentlyVisible = rafAlive && !isHiddenOrCollapsed() && bodyIntersecting !== false;

      if (!currentlyVisible) {
        if (lastReportedVisible !== false) {
          lastReportedVisible = false;
          rafPaused = !rafAlive;
          currentContext.visible = false;
          sendPresence('update', { visible: false, rafAlive: rafAlive });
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
    if (currentDirtyState.isDirty || currentDirtyState.hasDraft || (extraPatch && (extraPatch.isDirty !== undefined || extraPatch.hasDraft !== undefined))) {
      payload.isDirty = Boolean(currentDirtyState.isDirty);
      payload.hasDraft = Boolean(currentDirtyState.hasDraft);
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
        sendPresence('update');
        getSse();
        checkPendingNavigate();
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
      if (event && event.persisted) {
        // Restored from bfcache
        wasHiddenOrCollapsed = false;
        if (typeof global.document !== 'undefined') {
          currentContext.visible = global.document.visibilityState !== 'hidden';
          currentContext.focused = (typeof global.document.hasFocus === 'function') ? global.document.hasFocus() : false;
        }
        sendPresence('update');
        getSse();
        checkPendingNavigate();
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
        var wasHidden = wasHiddenOrCollapsed;
        handleVisibilityOrSizeChange();
        if (!wasHidden && !isHiddenOrCollapsed()) {
          sendPresence('update');
        }
      });

      global.document.addEventListener('freeze', function () {
        lastReportedVisible = false;
        rafPaused = true;
        currentContext.visible = false;
        sendPresence('update', { visible: false, rafAlive: false });
      });

      global.document.addEventListener('resume', function () {
        lastRafAt = Date.now();
        rafPaused = false;
        if (!isHiddenOrCollapsed() && bodyIntersecting !== false) {
          lastReportedVisible = true;
          currentContext.visible = true;
          currentContext.focused = hasFocusNow();
          sendPresence('update', { visible: true, rafAlive: true, focused: currentContext.focused });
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
        sendPresence('update');
      }
    });

    global.addEventListener('blur', function () {
      currentContext.focused = false;
      if (!isHiddenOrCollapsed()) {
        sendPresence('update');
      }
    });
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
    return parts.join('&');
  }

  function scheduleSseReconnect() {
    if (sseReconnectTimer || isHiddenOrCollapsed()) return;
    var delayMs = SSE_BACKOFF_STEPS_MS[Math.min(sseReconnectAttempts, SSE_BACKOFF_STEPS_MS.length - 1)];
    sseReconnectAttempts += 1;
    setSseStatus('reconnecting');
    sseReconnectTimer = global.setTimeout(function () {
      sseReconnectTimer = null;
      if (!isHiddenOrCollapsed()) {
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

    if (isHiddenOrCollapsed()) {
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
        sseEverConnected = true;
        sseReconnectAttempts = 0;
        clearSseReconnectTimer();
        setSseStatus('connected');
        if (wasReconnect) {
          sendPresence('update');
          checkPendingNavigate();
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

      sse.addEventListener('error', function () {
        if (isHiddenOrCollapsed()) {
          closeSse();
          return;
        }
        if (sse.readyState === 2) {
          setSseStatus('offline');
          scheduleSseReconnect();
        } else {
          setSseStatus('reconnecting');
        }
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
        hasDraft: Boolean(currentDirtyState.hasDraft)
      });
      return;
    }
    if (editorStateTimer) {
      global.clearTimeout(editorStateTimer);
    }
    editorStateTimer = global.setTimeout(function () {
      editorStateTimer = null;
      if (!isHiddenOrCollapsed()) {
        sendPresence('editor_state', {
          editorState: currentEditorState,
          isDirty: Boolean(currentDirtyState.isDirty),
          hasDraft: Boolean(currentDirtyState.hasDraft)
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
    clientId: clientId,
    getContext: function () { return currentContext; },
    resolveContext: resolveContext,
    updateContext: updateContext,
    sendPresence: sendPresence,
    isCurrentlyVisible: isCurrentlyVisible,
    isRafAlive: isRafAlive
  };

  global.AntigravitySidecarNav = api;

  // Auto-init shared SSE so navigate_to broadcasts work out of the box on every page (only when visible)
  if (typeof global.document !== 'undefined') {
    if (global.document.readyState === 'loading') {
      global.document.addEventListener('DOMContentLoaded', function () {
        startPresenceWatchdogs();
        updateResolvedContext();
        mountCiteInChatButton();
        if (!isHiddenOrCollapsed()) {
          getSse();
        }
      }, { once: true });
    } else {
      startPresenceWatchdogs();
      updateResolvedContext();
      mountCiteInChatButton();
      if (!isHiddenOrCollapsed()) {
        getSse();
      }
    }
  }
})(typeof window !== 'undefined' ? window : globalThis);
