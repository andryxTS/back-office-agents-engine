// Reusable ExtendScript (ES3) helper library for Adobe Photoshop CS5.1-CC (Windows).
// Include in cu_script(mode:"adobe_jsx") with: // @cu-include recipes/lib/ps_helpers.jsx
// Strict ES3 only: var, function(){}, no let/const/arrow/template literals/trailing commas.

var _cuFontIndexReady = false;
var _cuFontSet = {};
var _cuFontLower = {};
var _cuFontNameMap = {};
var _cuFontFamilyMap = {};
var _cuFontFirst = null;

function _cuBuildFontIndex() {
  if (_cuFontIndexReady) { return; }
  _cuFontIndexReady = true;
  try {
    var fonts = app.fonts;
    var n = fonts.length;
    for (var i = 0; i < n; i++) {
      try {
        var f = fonts[i];
        var ps = f.postScriptName;
        if (!ps) { continue; }
        if (!_cuFontFirst) { _cuFontFirst = ps; }
        _cuFontSet[ps] = ps;
        _cuFontLower[ps.toLowerCase()] = ps;
        if (f.name) {
          var nl = String(f.name).toLowerCase();
          if (!_cuFontNameMap[nl]) { _cuFontNameMap[nl] = ps; }
        }
        if (f.family) {
          var fl = String(f.family).toLowerCase();
          var st = f.style ? String(f.style).toLowerCase() : '';
          if (!_cuFontFamilyMap[fl] || st === 'regular' || st === 'normal') {
            _cuFontFamilyMap[fl] = ps;
          }
        }
      } catch (eItem) {}
    }
  } catch (eFonts) {}
}

function safeFont(preferred) {
  _cuBuildFontIndex();
  var list = [];
  if (preferred instanceof Array) {
    list = preferred;
  } else if (preferred !== undefined && preferred !== null && String(preferred).length > 0) {
    list = [String(preferred)];
  }
  var wantsBold = false;
  for (var i = 0; i < list.length; i++) {
    var cand = String(list[i]);
    if (!cand) { continue; }
    var low = cand.toLowerCase();
    if (low.indexOf('bold') >= 0 || low.indexOf('black') >= 0 || low.indexOf('heavy') >= 0) {
      wantsBold = true;
    }
    if (_cuFontSet[cand]) { return _cuFontSet[cand]; }
    if (_cuFontLower[low]) { return _cuFontLower[low]; }
    if (_cuFontNameMap[low]) { return _cuFontNameMap[low]; }
    if (_cuFontFamilyMap[low]) { return _cuFontFamilyMap[low]; }
  }
  var fallbacks = wantsBold
    ? ['Arial-BoldMT', 'ArialMT', 'SegoeUI-Bold', 'Tahoma-Bold']
    : ['ArialMT', 'Arial-BoldMT', 'SegoeUI', 'Tahoma'];
  for (var j = 0; j < fallbacks.length; j++) {
    if (_cuFontSet[fallbacks[j]]) { return _cuFontSet[fallbacks[j]]; }
  }
  return _cuFontFirst || 'ArialMT';
}

function makeRGB(r, g, b) {
  var c = new SolidColor();
  c.rgb.red = r;
  c.rgb.green = g;
  c.rgb.blue = b;
  return c;
}

function _cuPxToPt(doc, px) {
  var dpi = (doc && doc.resolution) ? doc.resolution : 72;
  return new UnitValue((px * 72) / dpi, 'pt');
}

function _cuGetDoc(layer) {
  var p = layer ? layer.parent : null;
  while (p && p.typename !== 'Document') {
    p = p.parent;
  }
  return p;
}

function _cuResolveJustification(just, fallback) {
  if (!just) { return fallback; }
  if (typeof just === 'string') {
    var u = just.toUpperCase();
    if (u === 'CENTER') { return Justification.CENTER; }
    if (u === 'RIGHT') { return Justification.RIGHT; }
    if (u === 'LEFT') { return Justification.LEFT; }
    if (u === 'LEFTJUSTIFIED') { return Justification.LEFTJUSTIFIED; }
    if (u === 'CENTERJUSTIFIED') { return Justification.CENTERJUSTIFIED; }
    if (u === 'RIGHTJUSTIFIED') { return Justification.RIGHTJUSTIFIED; }
    if (u === 'FULLYJUSTIFIED') { return Justification.FULLYJUSTIFIED; }
    return fallback;
  }
  return just;
}

function _cuRevealSelectionMask() {
  var desc = new ActionDescriptor();
  desc.putClass(charIDToTypeID('Nw  '), charIDToTypeID('Chnl'));
  var ref = new ActionReference();
  ref.putEnumerated(charIDToTypeID('Chnl'), charIDToTypeID('Chnl'), charIDToTypeID('Msk '));
  desc.putReference(charIDToTypeID('At  '), ref);
  desc.putEnumerated(charIDToTypeID('Usng'), charIDToTypeID('UsrM'), charIDToTypeID('RvlS'));
  executeAction(charIDToTypeID('Mk  '), desc, DialogModes.NO);
}

function _cuEnsureFolder(folder) {
  if (!folder || folder.exists) { return; }
  if (folder.parent && !folder.parent.exists) {
    _cuEnsureFolder(folder.parent);
  }
  folder.create();
}

function createDoc(w, h, dpi, name, bgR, bgG, bgB) {
  app.preferences.rulerUnits = Units.PIXELS;
  app.preferences.typeUnits = TypeUnits.PIXELS;
  var res = (typeof dpi === 'number' && dpi > 0) ? dpi : 72;
  var docName = name || 'Document';
  var doc = app.documents.add(
    new UnitValue(w, 'px'),
    new UnitValue(h, 'px'),
    res,
    docName,
    NewDocumentMode.RGB,
    DocumentFill.WHITE,
    1.0,
    BitsPerChannelType.EIGHT
  );
  if (bgR !== undefined && bgR !== null) {
    var gVal = (bgG !== undefined && bgG !== null) ? bgG : bgR;
    var bVal = (bgB !== undefined && bgB !== null) ? bgB : bgR;
    doc.selection.selectAll();
    doc.selection.fill(makeRGB(bgR, gVal, bVal));
    doc.selection.deselect();
  }
  return doc;
}

function placePhoto(doc, imgPath, targetX, targetY, targetW, targetH, mode, layerName, clip) {
  var f = new File(imgPath);
  if (!f.exists) { throw new Error('placePhoto: file not found: ' + imgPath); }
  var src = null;
  try {
    src = app.open(f);
    app.activeDocument = src;
    if (src.mode !== DocumentMode.RGB) { src.changeMode(ChangeMode.RGB); }
    if (src.bitsPerChannel !== BitsPerChannelType.EIGHT) { src.bitsPerChannel = BitsPerChannelType.EIGHT; }
    src.selection.selectAll();
    var useMerged = (src.layers.length > 1 || (src.layers.length === 1 && src.layers[0].typename === 'LayerSet'));
    if (useMerged) {
      src.selection.copy(true);
    } else {
      try {
        src.selection.copy();
      } catch (eCopy) {
        src.selection.copy(true);
      }
    }
    src.close(SaveOptions.DONOTSAVECHANGES);
    src = null;
  } finally {
    if (src) {
      try { src.close(SaveOptions.DONOTSAVECHANGES); } catch (eClose) {}
    }
    try { app.activeDocument = doc; } catch (eAct) {}
  }
  app.activeDocument = doc;
  var dup = doc.paste();
  dup.name = layerName || f.name;
  var b = dup.bounds;
  var lw = b[2].as('px') - b[0].as('px');
  var lh = b[3].as('px') - b[1].as('px');
  if (lw > 0 && lh > 0) {
    var ratio = (mode === 'contain') ? Math.min(targetW / lw, targetH / lh) : Math.max(targetW / lw, targetH / lh);
    var pct = ratio * 100;
    dup.resize(pct, pct, AnchorPosition.MIDDLECENTER);
  }
  var b2 = dup.bounds;
  var cx = (b2[0].as('px') + b2[2].as('px')) / 2;
  var cy = (b2[1].as('px') + b2[3].as('px')) / 2;
  var dx = (targetX + targetW / 2) - cx;
  var dy = (targetY + targetH / 2) - cy;
  dup.translate(new UnitValue(dx, 'px'), new UnitValue(dy, 'px'));
  var shouldClip = (clip === undefined || clip === null) ? (mode === 'cover') : !!clip;
  if (shouldClip) {
    doc.activeLayer = dup;
    doc.selection.select([
      [targetX, targetY],
      [targetX + targetW, targetY],
      [targetX + targetW, targetY + targetH],
      [targetX, targetY + targetH]
    ]);
    try {
      _cuRevealSelectionMask();
    } finally {
      try { doc.selection.deselect(); } catch (eDes) {}
    }
  }
  return dup;
}

function drawRect(doc, name, x1, y1, x2, y2, r, g, b, opacity) {
  var l = doc.artLayers.add();
  l.name = name || 'Rect';
  doc.selection.select([[x1, y1], [x2, y1], [x2, y2], [x1, y2]]);
  doc.selection.fill(makeRGB(r, g, b));
  doc.selection.deselect();
  l.opacity = (typeof opacity === 'number') ? opacity : 100;
  return l;
}

function drawFrame(doc, name, x1, y1, x2, y2, r, g, b, strokePx, opacity) {
  var l = doc.artLayers.add();
  l.name = name || 'Frame';
  var sw = (typeof strokePx === 'number' && strokePx > 0) ? strokePx : 2;
  doc.selection.select([[x1, y1], [x2, y1], [x2, y2], [x1, y2]]);
  doc.selection.stroke(makeRGB(r, g, b), sw, StrokeLocation.INSIDE);
  doc.selection.deselect();
  l.opacity = (typeof opacity === 'number') ? opacity : 100;
  return l;
}

function addDropShadow(layer, opacity, angle, distPx, sizePx, r, g, b) {
  if (!layer) { return layer; }
  var doc = _cuGetDoc(layer);
  if (doc) {
    app.activeDocument = doc;
    doc.activeLayer = layer;
  }
  var op = (typeof opacity === 'number') ? opacity : 35;
  var ang = (typeof angle === 'number') ? angle : 120;
  var dist = (typeof distPx === 'number') ? distPx : 8;
  var blur = (typeof sizePx === 'number') ? sizePx : 18;
  var cr = (typeof r === 'number') ? r : 0;
  var cg = (typeof g === 'number') ? g : 0;
  var cb = (typeof b === 'number') ? b : 0;

  var desc = new ActionDescriptor();
  var ref = new ActionReference();
  ref.putProperty(charIDToTypeID('Prpr'), charIDToTypeID('Lefx'));
  ref.putEnumerated(charIDToTypeID('Lyr '), charIDToTypeID('Ordn'), charIDToTypeID('Trgt'));
  desc.putReference(charIDToTypeID('null'), ref);

  var fxDesc = new ActionDescriptor();
  fxDesc.putUnitDouble(charIDToTypeID('Scl '), charIDToTypeID('#Prc'), 100.0);

  var dsDesc = new ActionDescriptor();
  dsDesc.putBoolean(charIDToTypeID('enab'), true);
  dsDesc.putEnumerated(charIDToTypeID('Md  '), charIDToTypeID('BlnM'), charIDToTypeID('Mltp'));

  var colDesc = new ActionDescriptor();
  colDesc.putDouble(charIDToTypeID('Rd  '), cr);
  colDesc.putDouble(charIDToTypeID('Grn '), cg);
  colDesc.putDouble(charIDToTypeID('Bl  '), cb);
  dsDesc.putObject(charIDToTypeID('Clr '), charIDToTypeID('RGBC'), colDesc);

  dsDesc.putUnitDouble(charIDToTypeID('Opct'), charIDToTypeID('#Prc'), op);
  dsDesc.putBoolean(charIDToTypeID('uglg'), false);
  dsDesc.putUnitDouble(charIDToTypeID('lagl'), charIDToTypeID('#Ang'), ang);
  dsDesc.putUnitDouble(charIDToTypeID('Dstn'), charIDToTypeID('#Pxl'), dist);
  dsDesc.putUnitDouble(charIDToTypeID('Ckmt'), charIDToTypeID('#Pxl'), 0);
  dsDesc.putUnitDouble(charIDToTypeID('blur'), charIDToTypeID('#Pxl'), blur);
  dsDesc.putUnitDouble(charIDToTypeID('Nose'), charIDToTypeID('#Prc'), 0);
  dsDesc.putBoolean(charIDToTypeID('AntA'), false);
  dsDesc.putBoolean(stringIDToTypeID('layerConceals'), true);

  fxDesc.putObject(charIDToTypeID('DrSh'), charIDToTypeID('DrSh'), dsDesc);
  desc.putObject(charIDToTypeID('T   '), charIDToTypeID('Lefx'), fxDesc);
  executeAction(charIDToTypeID('setd'), desc, DialogModes.NO);
  return layer;
}

function drawRoundedRect(doc, name, x1, y1, x2, y2, radiusPx, r, g, b, opacity, shadowOpts) {
  app.activeDocument = doc;
  var left = Math.min(x1, x2);
  var right = Math.max(x1, x2);
  var top = Math.min(y1, y2);
  var bottom = Math.max(y1, y2);
  var maxRad = Math.min((right - left) / 2, (bottom - top) / 2);
  var rad = (typeof radiusPx === 'number' && radiusPx > 0) ? Math.min(radiusPx, maxRad) : 0;

  var desc = new ActionDescriptor();
  var ref = new ActionReference();
  ref.putClass(stringIDToTypeID('contentLayer'));
  desc.putReference(charIDToTypeID('null'), ref);

  var layerDesc = new ActionDescriptor();
  var fillDesc = new ActionDescriptor();
  var colDesc = new ActionDescriptor();
  colDesc.putDouble(charIDToTypeID('Rd  '), r);
  colDesc.putDouble(charIDToTypeID('Grn '), g);
  colDesc.putDouble(charIDToTypeID('Bl  '), b);
  fillDesc.putObject(charIDToTypeID('Clr '), charIDToTypeID('RGBC'), colDesc);
  layerDesc.putObject(charIDToTypeID('Type'), stringIDToTypeID('solidColorLayer'), fillDesc);

  var shapeDesc = new ActionDescriptor();
  shapeDesc.putUnitDouble(charIDToTypeID('Top '), charIDToTypeID('#Pxl'), top);
  shapeDesc.putUnitDouble(charIDToTypeID('Left'), charIDToTypeID('#Pxl'), left);
  shapeDesc.putUnitDouble(charIDToTypeID('Btom'), charIDToTypeID('#Pxl'), bottom);
  shapeDesc.putUnitDouble(charIDToTypeID('Rght'), charIDToTypeID('#Pxl'), right);
  if (rad > 0) {
    shapeDesc.putUnitDouble(charIDToTypeID('Rds '), charIDToTypeID('#Pxl'), rad);
  }
  layerDesc.putObject(charIDToTypeID('Shp '), charIDToTypeID('Rctn'), shapeDesc);

  desc.putObject(charIDToTypeID('Usng'), stringIDToTypeID('contentLayer'), layerDesc);
  executeAction(charIDToTypeID('Mk  '), desc, DialogModes.NO);

  var l = doc.activeLayer;
  if (doc.layers.length > 1 && l !== doc.layers[0]) {
    try { l.move(doc.layers[0], ElementPlacement.PLACEBEFORE); } catch (eMove) {}
  }
  l.name = name || 'RoundedRect';
  l.opacity = (typeof opacity === 'number') ? opacity : 100;

  if (shadowOpts) {
    if (shadowOpts === true) {
      addDropShadow(l);
    } else if (typeof shadowOpts === 'object') {
      addDropShadow(
        l,
        shadowOpts.opacity,
        shadowOpts.angle,
        shadowOpts.dist !== undefined ? shadowOpts.dist : shadowOpts.distPx,
        shadowOpts.size !== undefined ? shadowOpts.size : shadowOpts.sizePx,
        shadowOpts.r,
        shadowOpts.g,
        shadowOpts.b
      );
    }
  }
  return l;
}

function addPointText(doc, name, text, x, y, sizePx, fontPS, r, g, b, justification, tracking) {
  var l = doc.artLayers.add();
  l.kind = LayerKind.TEXT;
  l.name = name || 'Text';
  var ti = l.textItem;
  ti.kind = TextType.POINTTEXT;
  ti.position = [new UnitValue(x, 'px'), new UnitValue(y, 'px')];
  ti.contents = String(text).replace(/\r\n|\n/g, '\r');
  if (fontPS) {
    try { ti.font = safeFont(fontPS); } catch (eFont) {}
  }
  ti.size = _cuPxToPt(doc, sizePx || 24);
  ti.color = makeRGB(r, g, b);
  ti.justification = _cuResolveJustification(justification, Justification.LEFT);
  if (tracking !== undefined && tracking !== null) {
    ti.tracking = tracking;
  }
  return l;
}

function addBoxText(doc, name, text, x, y, w, h, sizePx, leadingPx, fontPS, r, g, b, justification, tracking) {
  var l = doc.artLayers.add();
  l.kind = LayerKind.TEXT;
  l.name = name || 'BoxText';
  var ti = l.textItem;
  ti.kind = TextType.PARAGRAPHTEXT;
  ti.width = _cuPxToPt(doc, w);
  ti.height = _cuPxToPt(doc, h);
  ti.position = [new UnitValue(x, 'px'), new UnitValue(y, 'px')];
  ti.contents = String(text).replace(/\r\n|\n/g, '\r');
  if (fontPS) {
    try { ti.font = safeFont(fontPS); } catch (eFont) {}
  }
  ti.size = _cuPxToPt(doc, sizePx || 18);
  if (typeof leadingPx === 'number' && leadingPx > 0) {
    ti.useAutoLeading = false;
    ti.leading = _cuPxToPt(doc, leadingPx);
  }
  ti.color = makeRGB(r, g, b);
  ti.justification = _cuResolveJustification(justification, Justification.LEFT);
  if (tracking !== undefined && tracking !== null) {
    ti.tracking = tracking;
  }
  return l;
}

function drawBadge(doc, name, text, cx, cy, padX, padY, radiusPx, bgRGB, txtRGB, sizePx, fontPS, shadowOpts) {
  var baseName = name || 'Badge';
  var px = (typeof padX === 'number') ? padX : 16;
  var py = (typeof padY === 'number') ? padY : 8;
  var bg = bgRGB || [30, 41, 59];
  var fg = txtRGB || [255, 255, 255];
  var sz = (typeof sizePx === 'number' && sizePx > 0) ? sizePx : 20;
  var fn = fontPS || 'Arial-BoldMT';

  var txtLayer = addPointText(doc, baseName + '_Text', text, cx, cy, sz, fn, fg[0], fg[1], fg[2], Justification.CENTER);
  var tb = txtLayer.bounds;
  var tx1 = tb[0].as('px');
  var ty1 = tb[1].as('px');
  var tx2 = tb[2].as('px');
  var ty2 = tb[3].as('px');
  var tw = Math.max(1, tx2 - tx1);
  var th = Math.max(1, ty2 - ty1);

  var pillW = tw + px * 2;
  var pillH = th + py * 2;
  var rx = Math.round(cx - pillW / 2);
  var ry = Math.round(cy - pillH / 2);
  var rad = (typeof radiusPx === 'number') ? radiusPx : Math.round(pillH / 2);
  var bgLayer = drawRoundedRect(doc, baseName + '_Bg', rx, ry, rx + pillW, ry + pillH, rad, bg[0], bg[1], bg[2], 100, shadowOpts);

  txtLayer.move(bgLayer, ElementPlacement.PLACEBEFORE);
  var dx = (rx + pillW / 2) - (tx1 + tw / 2);
  var dy = (ry + pillH / 2) - (ty1 + th / 2);
  txtLayer.translate(new UnitValue(dx, 'px'), new UnitValue(dy, 'px'));

  return { bg: bgLayer, text: txtLayer };
}

// Samples average RGB color in (x, y, w, h) via selection + channel histogram
// to avoid opening Photoshop's Info panel (colorSamplers.add forces Info panel open).
function sampleAvgColor(doc, x, y, w, h) {
  app.activeDocument = doc;
  var prevUnits = app.preferences.rulerUnits;
  var selectionMade = false;
  try {
    app.preferences.rulerUnits = Units.PIXELS;
    var docW = Math.round(doc.width.as('px'));
    var docH = Math.round(doc.height.as('px'));
    if (docW <= 0 || docH <= 0) { return [0, 0, 0]; }
    function clamp(v, lo, hi) { return v < lo ? lo : (v > hi ? hi : v); }
    var x1, y1, x2, y2;
    if (typeof w === 'number' && typeof h === 'number' && w > 0 && h > 0) {
      x1 = clamp(Math.floor(x), 0, docW - 1);
      y1 = clamp(Math.floor(y), 0, docH - 1);
      x2 = clamp(Math.ceil(x + w), x1 + 1, docW);
      y2 = clamp(Math.ceil(y + h), y1 + 1, docH);
    } else {
      x1 = clamp(Math.floor(x), 0, docW - 1);
      y1 = clamp(Math.floor(y), 0, docH - 1);
      x2 = Math.min(x1 + 1, docW);
      y2 = Math.min(y1 + 1, docH);
    }
    doc.selection.select([[x1, y1], [x2, y1], [x2, y2], [x1, y2]]);
    selectionMade = true;

    var compChannels = [];
    for (var c = 0; c < doc.channels.length; c++) {
      if (doc.channels[c].kind == ChannelType.COMPONENT) {
        compChannels.push(doc.channels[c]);
      }
    }
    function histMean(hist) {
      var sum = 0;
      var total = 0;
      for (var i = 0; i < hist.length; i++) {
        var cnt = hist[i];
        if (cnt > 0) {
          sum += i * cnt;
          total += cnt;
        }
      }
      return total > 0 ? Math.round(sum / total) : 0;
    }
    if (compChannels.length >= 3) {
      return [
        histMean(compChannels[0].histogram),
        histMean(compChannels[1].histogram),
        histMean(compChannels[2].histogram)
      ];
    }
    if (compChannels.length === 1) {
      var v = histMean(compChannels[0].histogram);
      return [v, v, v];
    }
    return [0, 0, 0];
  } finally {
    if (selectionMade) {
      try { doc.selection.deselect(); } catch (eDes) {}
    }
    try { app.preferences.rulerUnits = prevUnits; } catch (eUnits) {}
  }
}

function fitTextToWidth(layer, maxWidthPx, minSizePx) {
  if (!layer || layer.kind !== LayerKind.TEXT || !maxWidthPx || maxWidthPx <= 0) { return layer; }
  var doc = _cuGetDoc(layer);
  var dpi = (doc && doc.resolution) ? doc.resolution : 72;
  var minPx = (typeof minSizePx === 'number' && minSizePx > 0) ? minSizePx : 10;
  var minPt = (minPx * 72) / dpi;
  var ti = layer.textItem;
  for (var pass = 0; pass < 2; pass++) {
    var b = layer.bounds;
    var curW = b[2].as('px') - b[0].as('px');
    if (curW <= maxWidthPx || curW <= 0) { break; }
    var raw = ti.size;
    var curPt = (raw && typeof raw.as === 'function') ? raw.as('pt') : parseFloat(raw);
    if (!curPt || curPt <= 0) { break; }
    var nextPt = curPt * (maxWidthPx / curW) * 0.98;
    if (nextPt < minPt) { nextPt = minPt; }
    ti.size = new UnitValue(nextPt, 'pt');
    if (nextPt <= minPt) { break; }
  }
  return layer;
}

function savePsdAndJpg(doc, psdPath, jpgPath, jpgQuality) {
  app.activeDocument = doc;
  var res = { psd: null, jpg: null };
  if (psdPath) {
    var pf = new File(psdPath);
    _cuEnsureFolder(pf.parent);
    var psdOpts = new PhotoshopSaveOptions();
    psdOpts.layers = true;
    psdOpts.embedColorProfile = true;
    psdOpts.alphaChannels = true;
    doc.saveAs(pf, psdOpts, true, Extension.LOWERCASE);
    res.psd = pf.fsName;
  }
  if (jpgPath) {
    var jf = new File(jpgPath);
    _cuEnsureFolder(jf.parent);
    var jpgOpts = new JPEGSaveOptions();
    jpgOpts.quality = (typeof jpgQuality === 'number' && jpgQuality >= 1 && jpgQuality <= 12) ? Math.round(jpgQuality) : 10;
    jpgOpts.embedColorProfile = true;
    jpgOpts.formatOptions = FormatOptions.STANDARDBASELINE;
    if (doc.mode !== DocumentMode.RGB || doc.bitsPerChannel !== BitsPerChannelType.EIGHT) {
      var tmp = null;
      try {
        tmp = doc.duplicate('_cu_jpg_tmp', true);
        app.activeDocument = tmp;
        if (tmp.mode !== DocumentMode.RGB) { tmp.changeMode(ChangeMode.RGB); }
        if (tmp.bitsPerChannel !== BitsPerChannelType.EIGHT) { tmp.bitsPerChannel = BitsPerChannelType.EIGHT; }
        tmp.saveAs(jf, jpgOpts, true, Extension.LOWERCASE);
      } finally {
        if (tmp) {
          try { tmp.close(SaveOptions.DONOTSAVECHANGES); } catch (eTmp) {}
        }
        try { app.activeDocument = doc; } catch (eAct) {}
      }
    } else {
      doc.saveAs(jf, jpgOpts, true, Extension.LOWERCASE);
    }
    res.jpg = jf.fsName;
  }
  return res;
}
