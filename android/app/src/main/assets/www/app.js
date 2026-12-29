"use strict";
// Truck Nav: ведение по готовому маршруту, голосовые подсказки, e-TOLL и запретные участки.
const $ = id => document.getElementById(id);
const A = window.Android || null;
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const rad = Math.PI / 180;

function ls(k, v) {
  try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; }
}
function decode6(s) {
  const out = []; let i = 0, lat = 0, lon = 0;
  while (i < s.length) {
    for (let axis = 0; axis < 2; axis++) {
      let shift = 0, result = 0, b;
      do { b = s.charCodeAt(i++) - 63; result |= (b & 31) << shift; shift += 5; } while (b >= 32);
      const d = (result & 1) ? ~(result >> 1) : (result >> 1);
      if (axis === 0) lat += d; else lon += d;
    }
    out.push([lat / 1e6, lon / 1e6]);
  }
  return out;
}
function hav(a, b) {
  const dLat = (b[0] - a[0]) * rad, dLon = (b[1] - a[1]) * rad;
  const x = Math.sin(dLat / 2) ** 2 + Math.cos(a[0] * rad) * Math.cos(b[0] * rad) * Math.sin(dLon / 2) ** 2;
  return 12742000 * Math.asin(Math.min(1, Math.sqrt(x)));
}
function bearing(a, b) {
  const y = Math.sin((b[1] - a[1]) * rad) * Math.cos(b[0] * rad);
  const x = Math.cos(a[0] * rad) * Math.sin(b[0] * rad) - Math.sin(a[0] * rad) * Math.cos(b[0] * rad) * Math.cos((b[1] - a[1]) * rad);
  return (Math.atan2(y, x) / rad + 360) % 360;
}

// ---------- слова и числа ----------
function plural(n, f) {
  const a = n % 10, b = n % 100;
  return (a === 1 && b !== 11) ? f[0] : (a >= 2 && a <= 4 && (b < 12 || b > 14)) ? f[1] : f[2];
}
function distWords(m) {
  if (m >= 1000) {
    const km = Math.round(m / 500) / 2;
    return Number.isInteger(km) ? km + " " + plural(km, ["километр", "километра", "километров"])
      : String(km).replace(".", ",") + " километра";
  }
  const r = m >= 300 ? Math.round(m / 100) * 100 : Math.max(50, Math.round(m / 50) * 50);
  return r + " " + plural(r, ["метр", "метра", "метров"]);
}
function fmtDist(m) {
  if (m < 1000) return (m < 200 ? Math.round(m / 10) * 10 : Math.round(m / 50) * 50) + " м";
  return (m / 1000).toFixed(1).replace(".", ",") + " км";
}
const fmtKm = km => km.toFixed(1).replace(".", ",") + " км";
const fmtMin = min => { const m = Math.round(min); return m >= 60 ? Math.floor(m / 60) + " ч " + String(m % 60).padStart(2, "0") + " мин" : m + " мин"; };
const zl = v => v.toLocaleString("ru-RU", {minimumFractionDigits: 2, maximumFractionDigits: 2}) + " zł";
const lc = t => t ? t.charAt(0).toLowerCase() + t.slice(1) : t;
const clean = t => String(t || "").replace(/\s+/g, " ").replace(/\s+([.,])/g, "$1").trim();

// ---------- состояние ----------
const S = {
  remote: [],
  map: null, hasTiles: false, night: ls("night") === "1", layer: ls("layer") || "map", showRestr: ls("showRestr") !== "0", showEtoll: ls("showEtoll") === "1", headUp: true, follow: true, muted: ls("muted") === "1",
  route: null, geo: null, nav: null, mode: "map", gpsTest: false, centerOnFix: true, gpsOn: null, markers: [], me: null, lastHeading: 0,
  lastSaid: "", lastFix: null, cbs: {}, cbId: 1, watchId: null
};

// ---------- платформа: приложение (мост Android) или обычный браузер ----------
const native = {
  speak(t) {
    if (A) A.speak(t);
    else if ("speechSynthesis" in window) { const u = new SpeechSynthesisUtterance(t); u.lang = "ru-RU"; speechSynthesis.speak(u); }
  },
  startGps() {
    if (A) { A.startGps(); return; }
    if (!navigator.geolocation) { S.gpsOn = false; renderChips(); return; }
    if (S.watchId !== null) return;
    S.watchId = navigator.geolocation.watchPosition(p => {
      S.gpsOn = true;
      handleFix({lat: p.coords.latitude, lon: p.coords.longitude, speed: p.coords.speed, bearing: p.coords.heading, acc: p.coords.accuracy});
    }, () => { S.gpsOn = false; renderChips(); }, {enableHighAccuracy: true, maximumAge: 1000});
  },
  stopGps() {
    if (A) A.stopGps();
    else if (S.watchId !== null) { navigator.geolocation.clearWatch(S.watchId); S.watchId = null; }
  },
  fetchText(url, cb) {
    if (A) { const id = S.cbId++; S.cbs[id] = cb; A.fetchText(url, id); return; }
    fetch(url).then(r => r.ok ? r.text() : Promise.reject(new Error("сервер ответил " + r.status)))
      .then(t => cb(true, t), e => cb(false, e.message));
  },
  postText(url, body, cb) {
    if (A) { const id = S.cbId++; S.cbs[id] = cb; A.postText(url, body, id); return; }
    fetch(url, {method: "POST", headers: {"Content-Type": "application/json"}, body})
      .then(r => r.ok ? r.text() : Promise.reject(new Error("сервер ответил " + r.status)))
      .then(t => cb(true, t), e => cb(false, e.message));
  },
  downloadFile(url, name, cb) { const id = S.cbId++; S.cbs[id] = cb; A.downloadFile(url, name, id); },
  importUrl(url, cb) {
    if (A) { const id = S.cbId++; S.cbs[id] = cb; A.importFromUrl(url, id); return; }
    fetch(url).then(r => r.ok ? r.text() : Promise.reject(new Error("сервер ответил " + r.status)))
      .then(t => cb(true, JSON.stringify(store.addText(t))), e => cb(false, e.message));
  }
};

const store = {
  list() { try { return JSON.parse(A ? A.listRoutes() : (ls("web.routes") || "[]")); } catch (e) { return []; } },
  read(id) { return A ? A.readRoute(id) : (ls("web.route." + id) || ""); },
  remove(id) {
    if (A) { A.deleteRoute(id); return; }
    ls("web.routes", JSON.stringify(this.list().filter(m => m.id !== id)));
    try { localStorage.removeItem("web.route." + id); } catch (e) { /* нет */ }
  },
  addText(text) {  // только для браузера; в приложении это делает Android
    const doc = JSON.parse(text);
    if (doc.format !== "truck-nav-route") throw new Error("Это не файл маршрута Truck Nav");
    const id = String(Date.now());
    const meta = {id, name: doc.name || "Маршрут", km: doc.distance_km, min: doc.duration_min,
      toll: doc.toll ? doc.toll.total : 0, created: doc.created || ""};
    ls("web.route." + id, text);
    ls("web.routes", JSON.stringify([meta, ...this.list()]));
    return meta;
  }
};

// ---------- подготовка маршрута ----------
function project(r, lat, lon, from, count) {
  const pts = r.pts;
  if (pts.length < 2) return {d: 1e12, i: 0, s: 0, lat: pts[0][0], lon: pts[0][1]};
  const lo = Math.max(0, from - 5), hi = Math.min(pts.length - 2, from + count);
  const kx = Math.cos(lat * rad) * 111320, ky = 110540;
  let best = {d: 1e12, i: lo, t: 0};
  for (let i = lo; i <= hi; i++) {
    const a = pts[i], b = pts[i + 1];
    const ax = (a[1] - lon) * kx, ay = (a[0] - lat) * ky, bx = (b[1] - lon) * kx, by = (b[0] - lat) * ky;
    const dx = bx - ax, dy = by - ay, L2 = dx * dx + dy * dy;
    let t = L2 > 0 ? -(ax * dx + ay * dy) / L2 : 0;
    t = Math.max(0, Math.min(1, t));
    const d = Math.hypot(ax + t * dx, ay + t * dy);
    if (d < best.d) best = {d, i, t};
  }
  const a = pts[best.i], b = pts[best.i + 1];
  best.s = r.cum[best.i] + best.t * (r.cum[best.i + 1] - r.cum[best.i]);
  best.lat = a[0] + (b[0] - a[0]) * best.t; best.lon = a[1] + (b[1] - a[1]) * best.t;
  best.brg = bearing(a, b);
  return best;
}
function pointAt(r, s) {
  const cum = r.cum;
  let lo = 0, hi = cum.length - 2;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (cum[mid] <= s) lo = mid; else hi = mid - 1; }
  const a = r.pts[lo], b = r.pts[lo + 1], L = cum[lo + 1] - cum[lo], t = L > 0 ? Math.min(1, Math.max(0, (s - cum[lo]) / L)) : 0;
  return {lat: a[0] + (b[0] - a[0]) * t, lon: a[1] + (b[1] - a[1]) * t, bearing: bearing(a, b)};
}
function prepare(doc) {
  const pts = [], mans = [], stops = [];
  (doc.legs || []).forEach(leg => {
    const c = decode6(leg.shape || ""); if (!c.length) return;
    const skip = pts.length && hav(pts[pts.length - 1], c[0]) < 3 ? 1 : 0;
    const base = pts.length - skip;
    (leg.maneuvers || []).forEach(m => { if (m.begin_shape_index != null) mans.push(Object.assign({}, m, {gi: base + m.begin_shape_index})); });
    for (let k = skip; k < c.length; k++) pts.push(c[k]);
    stops.push(c[c.length - 1]);
  });
  stops.pop();   // последняя — это финиш
  if (pts.length < 2) throw new Error("В маршруте нет линии");
  const cum = [0];
  for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + hav(pts[i - 1], pts[i]));
  mans.forEach(m => { m.s = cum[Math.min(m.gi, pts.length - 1)]; });
  const r = {doc, name: doc.name || "Маршрут", pts, stops, cum, total: cum[cum.length - 1], mans,
    km: doc.distance_km, min: doc.duration_min, tollTotal: doc.toll ? doc.toll.total : 0,
    warnings: doc.warnings || [], tolls: [], restr: []};
  const zone = (sec, kind) => {
    const c = decode6(sec.shape); if (c.length < 2) return null;
    const p0 = project(r, c[0][0], c[0][1], 0, pts.length), p1 = project(r, c[c.length - 1][0], c[c.length - 1][1], 0, pts.length);
    return Object.assign({}, sec, {kind, coords: c, s0: Math.min(p0.s, p1.s), s1: Math.max(p0.s, p1.s)});
  };
  r.tolls = ((doc.toll && doc.toll.sections) || []).filter(s => s.shape).map(s => zone(s, "toll")).filter(Boolean);
  r.privs = ((doc.toll && doc.toll.private_sections) || []).filter(s => s.shape).map(s => zone(s, "priv")).filter(Boolean);
  r.restrAll = (doc.restricted || []).filter(s => s.shape).map(s => zone(s, s.kind === "forbidden" ? "bad" : "dest")).filter(Boolean);
  setZones(r);
  return r;
}

// ---------- значки знаков: такие же, как в планировщике на ноутбуке ----------
// Дорожные кружки; не налезают друг на друга (близкие встают в ряд, лишние прячутся до приближения);
// пока карта отдалена, значков нет (цветные линии остаются).
const SIGN_ZOOM = 12;   // уровень карты телефона, соответствует 13-му на ноутбуке
const signs = (function () {
  const sets = {corr: [], route: [], restr: []};
  let shown = [], lastKey = "";
  const small = t => '<i style="font-style:normal;font-size:.62em;line-height:1">' + t + "</i>";
  function html(type, value, size) {
    const v = String(value == null ? "" : value).replace(".", ",").replace(/</g, "&lt;");
    const color = {itd: "#7a4cd6", scale: "#7a4cd6", allow: "#1f9d55", dest: "#f08a24"}[type] || "#e5484d";
    let body = "✕";
    if (type === "itd") body = "ITD";
    else if (type === "scale") body = "весы";
    else if (type === "allow") body = "✓";
    else if (type === "dest") body = "дост";
    else if (v && type === "height") body = small("▼") + "<span>" + v + "м</span>" + small("▲");
    else if (v && type === "width") body = "<span>" + small("▶") + v + small("◀") + "</span>";
    else if (v && type === "length") body = "<span>" + v + "м</span>" + small("◀▶");
    else if (v && type === "weight") body = "<span>" + v + "т</span>";
    else if (v && type === "axle") body = "<span>" + v + "т</span>" + small("●—●");
    return '<div style="width:' + size + "px;height:" + size + "px;box-sizing:border-box;border-radius:50%;background:#fff;color:#111;border:" +
      Math.round(size / 9) + "px solid " + color + ";display:flex;flex-direction:column;align-items:center;justify-content:center;font:700 " +
      Math.round(size * .27) + 'px/1.05 Arial,sans-serif;white-space:nowrap;box-shadow:0 1px 4px #0006">' + body + "</div>";
  }
  function clear() { shown.forEach(m => m.remove()); shown = []; }
  function draw() {
    const map = S.map; if (!map) return;
    const z = map.getZoom();
    if (z < SIGN_ZOOM) { clear(); lastKey = ""; return; }
    const size = z >= 14 ? 44 : z >= 13 ? 38 : 32, step = size + 2, groups = [];
    const cv = map.getCanvas(), W = cv.clientWidth, H = cv.clientHeight, b = map.getBounds();
    const dLat = b.getNorth() - b.getSouth(), dLon = b.getEast() - b.getWest();
    // порядок важности: мои отметки, потом маршрут, потом слой запретов
    sets.corr.concat(sets.route, sets.restr).forEach(it => {
      if (it.lat < b.getSouth() - dLat / 2 || it.lat > b.getNorth() + dLat / 2 ||
          it.lon < b.getWest() - dLon / 2 || it.lon > b.getEast() + dLon / 2) return;
      const pt = map.project([it.lon, it.lat]);
      if (pt.x < -W || pt.x > 2 * W || pt.y < -H || pt.y > 2 * H) return;
      const key = it.type + "|" + (it.value == null ? "" : it.value);
      const g = groups.find(g => Math.abs(g.pt.x - pt.x) < step && Math.abs(g.pt.y - pt.y) < step);
      if (!g) groups.push({pt, items: [it], keys: [key]});
      else if (g.items.length < 4 && g.keys.indexOf(key) < 0) { g.items.push(it); g.keys.push(key); }
    });
    const taken = [], plan = [];
    groups.forEach(g => {
      const w = g.items.length * step;
      const box = [g.pt.x - w / 2, g.pt.y - step / 2, g.pt.x + w / 2, g.pt.y + step / 2];
      if (taken.some(t => box[0] < t[2] && box[2] > t[0] && box[1] < t[3] && box[3] > t[1])) return;
      taken.push(box);
      const at = g.items[0];
      g.items.forEach((it, i) => plan.push({it, lat: at.lat, lon: at.lon, dx: (i + .5) * step - w / 2}));
    });
    // во время езды карта двигается постоянно: значки пересоздаём, только если расклад изменился
    const key = size + ";" + plan.map(p => [p.lat, p.lon, p.it.type, p.it.value, p.dx].join()).join(";");
    if (key === lastKey) return;
    lastKey = key; clear();
    plan.forEach(p => {
      const d = document.createElement("div"); d.className = "rsign";
      d.innerHTML = html(p.it.type, p.it.value, size);
      if (p.it.tap) d.addEventListener("click", ev => { ev.stopPropagation(); p.it.tap(); });
      shown.push(new maplibregl.Marker({element: d, offset: [p.dx, 0]}).setLngLat([p.lon, p.lat]).addTo(map));
    });
  }
  return {
    draw,
    set(name, list) { sets[name] = list; lastKey = ""; draw(); },
    // надпись с сервера ("В3.5", "12т", "X") или со знака маршрута ("↕3.5 м", "8 т/ось", "dest") -> вид и число
    parse(label) {
      const t = String(label || ""), num = (t.match(/[0-9]+([.,][0-9]+)?/) || [null])[0];
      const type = t === "ITD" ? "itd" : t === "весы" ? "scale" : t === "дост" || t === "dest" ? "dest" : !num ? "no" :
        /^[В↕]/.test(t) ? "height" : /^[Ш↔]/.test(t) ? "width" : /^О|т\/ось$/.test(t) ? "axle" : /т$/.test(t) ? "weight" : "length";
      return {type, value: num};
    }
  };
})();

// ---------- знаки из карты, убранные или изменённые водителем ----------
const osm = (function () {
  const NAMES = {height: "высота", weight: "масса", width: "ширина", length: "длина", axle: "нагрузка на ось",
    no: "проезд запрещён", dest: "только доставка", itd: "контроль ITD", scale: "весы"};
  const UNIT = {height: "м", weight: "т", width: "м", length: "м", axle: "т"};
  const num = v => v == null ? null : Number(String(v).replace(",", "."));
  const parse = label => { const p = signs.parse(label); return {type: p.type, value: num(p.value)}; };
  const key = label => { const p = parse(label); return p.type + "|" + (p.value == null ? "" : p.value); };
  function off(p, path) {   // расстояние от точки [широта, долгота] до ломаной, м
    const M = 111195, k = M * Math.cos(p[0] * Math.PI / 180);
    let best = Infinity;
    for (let i = 0; i < path.length; i++) {
      const a = path[i], b = path[i + 1] || path[i];
      const ax = (a[1] - p[1]) * k, ay = (a[0] - p[0]) * M, dx = (b[1] - a[1]) * k, dy = (b[0] - a[0]) * M, n = dx * dx + dy * dy;
      const t = n ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / n)) : 0;
      best = Math.min(best, Math.hypot(ax + t * dx, ay + t * dy));
    }
    return best;
  }
  const hidden = (hides, label, pts) => { const k = key(label); return hides.some(h => key(h.label) === k && pts.every(p => off(p, h.path) <= 15)); };
  const ll = c => [c[1], c[0]];
  const ends = f => [ll(f.geometry.coordinates[0]), ll(f.geometry.coordinates[f.geometry.coordinates.length - 1])];
  const near = (f, p, label) => key(f.properties.label) === key(label) && ends(f).some(e => off(p, [e]) <= 2);
  return {
    hidden, parse,
    // человеческое название: "высота 3.5 м"
    title(label) { const p = parse(label); return NAMES[p.type] + (p.value != null ? " " + p.value + " " + UNIT[p.type] : ""); },
    // убрать из слоя запретов то, что водитель убрал
    filter(fc, hides) {
      if (!fc || !hides.length) return fc;
      const vis = fc.features.filter(f => f.geometry.type === "LineString" && !hidden(hides, f.properties.label, f.geometry.coordinates.map(ll)));
      const pts = fc.features.filter(f => {
        if (f.geometry.type !== "Point") return false;
        const p = ll(f.geometry.coordinates), label = f.properties.label;
        return !hidden(hides, label, [p]) || vis.some(l => near(l, p, label));
      });
      return {type: "FeatureCollection", features: vis.concat(pts)};
    },
    // какие линии относятся к значку, стоящему в точке at
    pathsAt(fc, at, label) {
      const found = fc ? fc.features.filter(f => f.geometry.type === "LineString" && near(f, at, label)).map(f => f.geometry.coordinates.map(ll)) : [];
      return found.length ? found : [[at]];
    },
    hides(label, at, paths) {
      return paths.map(path => ({id: Date.now().toString(36) + Math.random().toString(36).slice(2, 7), lat: at[0], lon: at[1],
        kind: "hide", sign: "other", value: null, label, path: path.slice(0, 2000), note: "", updated: Date.now(), deleted: false}));
    },
    // заготовка своей отметки взамен знака из карты
    replacement(label, path) {
      const p = parse(label), a = path[0], b = path[path.length - 1];
      const d = {sign: UNIT[p.type] ? p.type : "other", value: p.value, lat: a[0], lon: a[1]};
      if (path.length > 1 && off(b, [a]) > 30) {
        const step = Math.max(1, Math.ceil((path.length - 1) / 50));
        d.lat2 = b[0]; d.lon2 = b[1]; d.path = path.slice(0, 400); d.mids = [];
        for (let i = 0; i + 1 < path.length; i += step) d.mids.push([(path[i][0] + path[i + 1][0]) / 2, (path[i][1] + path[i + 1][1]) / 2]);
      }
      return d;
    }
  };
})();

// ---------- карта ----------
function mapInfo() { try { return A ? JSON.parse(A.mapInfo()) : {exists: false, mb: 0}; } catch (e) { return {exists: false, mb: 0}; } }
function lastCenter() {
  const p = String(ls("lastpos") || "").split(",").map(Number);
  return p.length === 2 && p[0] && p[1] ? [p[1], p[0]] : null;
}
function initMap() {
  S.hasTiles = mapInfo().exists;
  try {
    S.map = new maplibregl.Map({container: "map", style: makeStyle(S.hasTiles, S.night, S.layer), center: lastCenter() || [19.4, 52.1], zoom: lastCenter() ? 13 : 5.4,
      attributionControl: false, fadeDuration: 0, maxPitch: 60});
    S.map.on("style.load", addRestrLayers);
    S.map.on("style.load", addCorrLayers);
    S.map.on("style.load", addRouteLayers);
    S.map.on("style.load", addEtollLayer);
    S.map.on("styledata", () => { if (S.restr && S.map.isStyleLoaded() && !S.map.getSource("rdb")) addRestrLayers(); });
    S.map.on("styledata", () => { if (S.geo && S.map.isStyleLoaded() && !S.map.getSource("route")) addRouteLayers(); });
    S.map.on("moveend", signs.draw);
    S.map.on("dragstart", () => { S.centerOnFix = false; if (S.nav) { S.follow = false; $("btnRecenter").hidden = false; } });
    S.map.on("error", e => console.log("map error", e && e.error && e.error.message));
  } catch (e) { S.map = null; showHomeMsg("Карта не запустилась: " + e.message, true); }
}
function emptyLine() { return {type: "Feature", geometry: {type: "LineString", coordinates: []}}; }
function buildGeo(r) {
  const ll = c => c.map(p => [p[1], p[0]]);
  const dots = [];
  r.tolls.forEach(z => { dots.push(z.coords[0], z.coords[z.coords.length - 1]); });
  return {
    route: {type: "Feature", geometry: {type: "LineString", coordinates: ll(r.pts)}},
    done: emptyLine(), off: emptyLine(), tolldone: {type: "FeatureCollection", features: []}, privdone: {type: "FeatureCollection", features: []},
    toll: {type: "FeatureCollection", features: r.tolls.map(z => ({type: "Feature", properties: {}, geometry: {type: "LineString", coordinates: ll(z.coords)}}))},
    priv: {type: "FeatureCollection", features: r.privs.map(z => ({type: "Feature", properties: {}, geometry: {type: "LineString", coordinates: ll(z.coords)}}))},
    restr: {type: "FeatureCollection", features: r.restr.map(z => ({type: "Feature", properties: {kind: z.kind}, geometry: {type: "LineString", coordinates: ll(z.coords)}}))},
    dots: {type: "FeatureCollection", features: dots.map(p => ({type: "Feature", properties: {}, geometry: {type: "Point", coordinates: [p[1], p[0]]}}))}
  };
}
function chevronImage() {   // стрелка «›», смотрит по ходу линии
  const N = 28, c = document.createElement("canvas"); c.width = c.height = N;
  const g = c.getContext("2d"); g.lineCap = "round"; g.lineJoin = "round";
  [["#0009", 8], ["#fff", 4.5]].forEach(([col, w]) => {
    g.strokeStyle = col; g.lineWidth = w; g.beginPath(); g.moveTo(10, 7); g.lineTo(18, 14); g.lineTo(10, 21); g.stroke();
  });
  return g.getImageData(0, 0, N, N);
}
const routeBottom = m => ["route-done", "route-casing"].find(id => m.getLayer(id));
function addRouteLayers() {
  const m = S.map; if (!m || !S.geo) return;
  Object.keys(S.geo).forEach(id => { if (!m.getSource(id)) m.addSource(id, {type: "geojson", data: S.geo[id]}); });
  const line = (id, src, paint) => { if (!m.getLayer(id)) m.addLayer({id, type: "line", source: src, layout: {"line-cap": "round", "line-join": "round"}, paint}); };
  // пройденное: тусклый след без краёв и стрелок (лежит под тем, что ещё впереди)
  const W = (k, add) => ["interpolate", ["linear"], ["zoom"], 5, 3 * k + add, 12, 8 * k + add, 17, 16 * k + add];
  line("route-done", "done", {"line-color": "#1f9d55", "line-opacity": 0.35, "line-width": W(1, 0)});
  line("route-tolldone", "tolldone", {"line-color": "#0a84ff", "line-opacity": 0.35, "line-width": W(1, 0)});
  line("route-privdone", "privdone", {"line-color": "#ff7a00", "line-opacity": 0.35, "line-width": W(1, 0)});
  // впереди: тонкие края (днём красные, ночью жёлтые), внутри свой цвет и стрелки по направлению
  line("route-casing", "route", {"line-color": S.night ? "#ffd60a" : "#e5262b", "line-width": W(1, 4)});
  line("route-line", "route", {"line-color": "#1f9d55", "line-width": W(1, 0)});
  line("route-toll", "toll", {"line-color": "#0a84ff", "line-width": W(1, 0)});
  line("route-priv", "priv", {"line-color": "#ff7a00", "line-width": W(1, 0)});
  line("route-restr", "restr", {"line-color": ["match", ["get", "kind"], "bad", "#e5484d", "#f5a524"], "line-width": W(1, 0)});
  if (!m.hasImage("chev")) m.addImage("chev", chevronImage(), {pixelRatio: 2});
  if (!m.getLayer("route-arrows")) m.addLayer({id: "route-arrows", type: "symbol", source: "route",
    layout: {"symbol-placement": "line", "symbol-spacing": 34, "icon-image": "chev", "icon-rotation-alignment": "map",
      "icon-allow-overlap": true, "icon-ignore-placement": true, "icon-size": ["interpolate", ["linear"], ["zoom"], 5, 0.4, 12, 0.75, 17, 1.25]}});
  line("route-off", "off", {"line-color": "#f5a524", "line-width": 4, "line-dasharray": [2, 2]});
  if (!m.getLayer("route-dots")) m.addLayer({id: "route-dots", type: "circle", source: "dots",
    paint: {"circle-radius": 7, "circle-color": "#fff", "circle-stroke-color": "#0a84ff", "circle-stroke-width": 3}});
}
// разрезать линию на пройденную и оставшуюся часть (доля от 0 до 1)
function cutLine(c, part) {
  if (part <= 0) return [[], c];
  if (part >= 1) return [c, []];
  let total = 0; for (let i = 1; i < c.length; i++) total += hav(c[i - 1], c[i]);
  let left = total * part;
  for (let i = 1; i < c.length; i++) {
    const d = hav(c[i - 1], c[i]);
    if (d >= left) {
      const t = d > 0 ? left / d : 0, p = [c[i - 1][0] + (c[i][0] - c[i - 1][0]) * t, c[i - 1][1] + (c[i][1] - c[i - 1][1]) * t];
      return [c.slice(0, i).concat([p]), [p].concat(c.slice(i))];
    }
    left -= d;
  }
  return [c, []];
}
const lineFeature = (c, props) => ({type: "Feature", properties: props || {}, geometry: {type: "LineString", coordinates: c.length > 1 ? c.map(p => [p[1], p[0]]) : []}});
const lines = list => ({type: "FeatureCollection", features: list});
function updateProgress(r, s, i) {
  const at = pointAt(r, s), here = [at.lat, at.lon];
  const data = {done: lineFeature(r.pts.slice(0, i + 1).concat([here])), route: lineFeature([here].concat(r.pts.slice(i + 1)))};
  [["toll", r.tolls, "tolldone"], ["priv", r.privs, "privdone"], ["restr", r.restr, null]].forEach(([id, zones, doneId]) => {
    const ahead = [], done = [];
    zones.forEach(z => {
      const [a, b] = cutLine(z.coords, (s - z.s0) / Math.max(1, z.s1 - z.s0));
      const props = id === "restr" ? {kind: z.kind} : {};
      if (a.length > 1) done.push(lineFeature(a, props));
      if (b.length > 1) ahead.push(lineFeature(b, props));
    });
    data[id] = lines(ahead); if (doneId) data[doneId] = lines(done);
  });
  Object.keys(data).forEach(id => { S.geo[id] = data[id]; setGeo(id, data[id]); });
}
function setGeo(id, data) { const s = S.map && S.map.getSource(id); if (s) s.setData(data); }
function clearMarkers() { S.markers.forEach(m => m.remove()); S.markers = []; signs.set("route", []); }
function pinEl(txt, color) { const d = document.createElement("div"); d.className = "pin"; d.style.background = color; d.textContent = txt; return d; }
function addMarker(el, lnglat) { if (!S.map) return; S.markers.push(new maplibregl.Marker({element: el}).setLngLat(lnglat).addTo(S.map)); }
function showRoute(r) {
  S.route = r; S.geo = buildGeo(r);
  clearMarkers();
  if (!S.map) return;
  if (S.map.getSource("route")) Object.keys(S.geo).forEach(id => setGeo(id, S.geo[id])); else if (S.map.isStyleLoaded()) addRouteLayers();
  const a = r.pts[0], b = r.pts[r.pts.length - 1];
  addMarker(pinEl("A", "#1f9d55"), [a[1], a[0]]);
  const letter = i => String.fromCharCode(65 + i % 26);
  r.stops.forEach((p, i) => addMarker(pinEl(letter(i + 1), "#6b7785"), [p[1], p[0]]));
  addMarker(pinEl(letter(r.stops.length + 1), "#b4532a"), [b[1], b[0]]);
  setRouteSigns(r);
}
// надпись на знаке маршрута в том же виде, что в слое запретов
function routeLabel(z) {
  const p = osm.parse(z.sign === "dest" ? "dest" : z.sign), head = {height: "В", width: "Ш", length: "Д", weight: "", axle: "О"}[p.type];
  return p.type === "dest" ? "дост" : head === undefined ? "X" : head + p.value + (p.type === "weight" ? "т" : "");
}
function setRouteSigns(r) {
  signs.set("route", r.restr.map(z => Object.assign({lat: z.coords[0][0], lon: z.coords[0][1],
    tap: () => openOsmMenu(routeLabel(z), z.coords[0], [z.coords])}, signs.parse(z.sign === "dest" ? "dest" : z.sign))));
}
const removedSigns = () => corr.active().filter(c => c.kind === "hide" && c.path);
function setZones(r) {   // участки маршрута без тех знаков, что водитель убрал
  r.restr = r.restrAll.filter(z => !osm.hidden(removedSigns(), routeLabel(z), z.coords));
  r.zones = [...r.tolls, ...r.privs, ...r.restr].map((z, i) => Object.assign(z, {id: "z" + i})).sort((a, b) => a.s0 - b.s0);
}
// после изменения списка убранных знаков обновить карту, маршрут и голосовые подсказки
function applyHidden() {
  if (S.restrRaw) {
    S.restr = osm.filter(S.restrRaw, removedSigns());
    if (S.map && S.map.getSource("rdb")) S.map.getSource("rdb").setData(S.restr);
    setRestrSigns();
  }
  const r = S.route;
  if (!r || !r.restrAll) return;
  setZones(r); setRouteSigns(r);
  if (S.nav) { S.nav.watch = null; updateProgress(r, S.nav.s, S.nav.idx); }
  else if (S.geo) { S.geo.restr = buildGeo(r).restr; setGeo("restr", S.geo.restr); }
}
function fitRoute(r) {
  if (!S.map) return;
  const b = new maplibregl.LngLatBounds();
  r.pts.forEach(p => b.extend([p[1], p[0]]));
  S.map.fitBounds(b, {padding: {top: 60, left: 40, right: 40, bottom: 260}, duration: 600, bearing: 0, pitch: 0});
}
function meEl() {
  const d = document.createElement("div"); d.className = "me";
  d.innerHTML = '<svg viewBox="0 0 44 44"><circle cx="22" cy="22" r="20" fill="rgba(10,132,255,.2)"/><path d="M22 6 L34 36 L22 30 L10 36 Z" fill="#0a84ff" stroke="#fff" stroke-width="3" stroke-linejoin="round"/></svg>';
  return d;
}
function placeMe(lat, lon, heading) {
  if (!S.map) return;
  if (!S.me) S.me = new maplibregl.Marker({element: meEl(), rotationAlignment: "map", pitchAlignment: "map"}).setLngLat([lon, lat]).addTo(S.map);
  S.me.setLngLat([lon, lat]).setRotation(heading || 0);
}

// ---------- экраны ----------
function show(mode) {
  S.mode = mode;
  $("home").hidden = true;   // меню открывается только кнопкой ☰
  $("mapbar").hidden = mode !== "map";
  $("preview").hidden = mode !== "preview";
  $("hud").hidden = mode !== "nav";
}
function showPage(name) {   // меню ☰: список разделов, каждый открывается отдельно
  document.querySelectorAll("#home .page").forEach(p => p.hidden = p.dataset.page !== name);
  $("pageTitle").textContent = document.querySelector('#home .page[data-page="' + name + '"]').dataset.title;
  $("menuBack").hidden = name === "main"; $("chips").hidden = name !== "main";
  $("home").scrollTop = 0; showHomeMsg("");
}
function openMenu() { refreshRoutes(); renderChips(); renderCorrHome(); showPage("main"); $("home").hidden = false; }
$("menuBack").onclick = () => showPage("main");
document.querySelectorAll("#home [data-go]").forEach(b => b.onclick = () => showPage(b.dataset.go));
function closeMenu() { $("home").hidden = true; }
$("mMenu").onclick = openMenu;
$("btnMenu").onclick = openMenu;
$("btnToMap").onclick = closeMenu;
function goToMe() {
  if (S.lastFix && S.map) S.map.easeTo({center: [S.lastFix.lon, S.lastFix.lat], zoom: Math.max(S.map.getZoom(), 15), bearing: 0, pitch: 0, duration: 500});
  else { S.centerOnFix = true; native.startGps(); }
}
$("mLoc").onclick = goToMe;
// карта свёрнута — GPS не нужен (во время ведения по маршруту он продолжает работать)
document.addEventListener("visibilitychange", () => { if (S.nav) return; if (document.hidden) native.stopGps(); else native.startGps(); });
function applyStyle() { if (S.map) S.map.setStyle(makeStyle(S.hasTiles, S.night, S.layer), {diff: false}); }
function showLayers() {
  document.querySelectorAll("#layerMenu [data-l]").forEach(b => b.classList.toggle("on", b.dataset.l === S.layer));
  $("lyRestr").checked = S.showRestr; $("lyEtoll").checked = S.showEtoll;
  $("layerMenu").hidden = false;
}
window.__back = function () {
  if (!$("pickHint").hidden) { $("pickHint").click(); return true; }
  if (!$("osmMenu").hidden) { $("osmMenu").hidden = true; return true; }
  if (!$("signMenu").hidden) { $("signMenu").hidden = true; return true; }
  if (!$("layerMenu").hidden) { $("layerMenu").hidden = true; return true; }
  if (!$("confirm").hidden) { $("confirm").hidden = true; return true; }
  if (!$("folderMenu").hidden) { $("folderMenu").hidden = true; return true; }
  if (!$("placeMenu").hidden) { $("placeMenu").hidden = true; return true; }
  if (!$("home").hidden) { if ($("menuBack").hidden) closeMenu(); else showPage("main"); return true; }
  if (S.nav) { $("confirm").hidden = false; return true; }
  if (S.mode === "preview") { closePreview(); return true; }
  return false;
};
function showHomeMsg(t, bad) { $("homeMsg").innerHTML = t ? `<div class="${bad ? "err" : "ok"}">${esc(t)}</div>` : ""; }

function renderChips() {
  const v = A ? A.voiceState() : ("speechSynthesis" in window ? "ok" : "no");
  const mi = mapInfo();
  const chip = (txt, cls) => `<span class="chip ${cls}">${esc(txt)}</span>`;
  $("chips").innerHTML =
    chip(S.gpsOn === null ? "GPS: не проверен" : S.gpsOn ? "GPS: включён" : "GPS: выключен", S.gpsOn ? "ok" : S.gpsOn === false ? "bad" : "") +
    chip(v === "ok" ? "Голос: русский" : v === "no-ru" ? "Голос: нет русского" : "Голос: …", v === "ok" ? "ok" : v === "no-ru" ? "bad" : "") +
    chip(mi.exists ? "Карта: " + mi.mb + " МБ" : "Карта: нет", mi.exists ? "ok" : "");
  $("mapState").innerHTML = mi.exists ? `Карта Польши загружена (${mi.mb} МБ).` : "Карта не загружена.";
  $("btnMapDel").hidden = !mi.exists || mi.busy;
  $("btnMapNet").hidden = $("btnMapFile").hidden = !!mi.busy;
  $("btnMapCancel").hidden = !mi.busy;
  $("mapBar").hidden = !mi.busy;
}
function refreshRoutes() {  // один список: что ещё на ноутбуке (Скачать) и что уже на телефоне (Открыть)
  const list = store.list();
  let dl = {}; try { dl = JSON.parse(ls("dl") || "{}"); } catch (e) { /* пусто */ }
  const have = new Set(list.map(m => String(m.id))), names = new Set(list.map(m => (m.name || "").toLowerCase()));
  const remote = (S.remote || []).filter(r => !(dl[r.id] ? have.has(String(dl[r.id])) : names.has((r.name || "").toLowerCase())));
  const rows = remote.map(r => `<div class="card rt" data-id="r${esc(r.id)}">
      <div class="b"><div class="n">${esc(r.name || "Маршрут")}</div>
      <div class="m">на ноутбуке · ${esc((r.created || "").replace("T", " ").slice(0, 16))}</div></div>
      <button class="primary" data-get="${esc(r.id)}">Скачать</button></div>`)
    .concat(list.map(m => `<div class="card rt" data-id="${esc(m.id)}">
      <div class="b"><div class="n">${esc(m.name)}</div>
      <div class="m">${fmtKm(m.km || 0)} · ${fmtMin(m.min || 0)}${m.toll ? " · e-TOLL " + zl(m.toll) : ""}</div></div>
      <button class="primary" data-open="${esc(m.id)}">Открыть</button>
      <button class="x" data-del="${esc(m.id)}" aria-label="Удалить">✕</button></div>`));
  $("routes").innerHTML = rows.length ? rows.join("")
    : '<div class="hint">Маршрутов пока нет. Нажмите «С ноутбука» ниже или «Из файла».</div>';
}
$("routes").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.open) openRoute(b.dataset.open);
  else if (b.dataset.del) { store.remove(b.dataset.del); refreshRoutes(); }
  else if (b.dataset.get) {
    const before = new Set(store.list().map(m => String(m.id)));
    b.disabled = true; b.textContent = "Строю…";
    native.importUrl(laptopBase() + "/routes/" + b.dataset.get + "/app", (ok, text) => {
      if (!ok) { b.disabled = false; b.textContent = "Скачать"; showHomeMsg("Не удалось скачать: " + text, true); return; }
      const fresh = store.list().find(m => !before.has(String(m.id)));
      if (fresh) { let dl = {}; try { dl = JSON.parse(ls("dl") || "{}"); } catch (e2) { /* пусто */ } dl[b.dataset.get] = fresh.id; ls("dl", JSON.stringify(dl)); }
      refreshRoutes(); showHomeMsg("Маршрут скачан. Нажмите «Открыть».");
    });
  }
});

function openRoute(id) {
  try {
    if (S.nav) stopNav();   // из меню открыли другой маршрут
    const text = store.read(id); if (!text) throw new Error("файл маршрута не найден");
    const r = prepare(JSON.parse(text));
    showRoute(r); fitRoute(r);
    $("pvName").textContent = r.name;
    $("pvInfo").textContent = `${fmtKm(r.km)} · ${fmtMin(r.min)}` + (r.tollTotal ? ` · e-TOLL ${zl(r.tollTotal)}` : "")
      + (r.restr.some(z => z.kind === "bad") ? " · есть запретные участки" : "");
    $("pvWarn").innerHTML = r.warnings.filter(w => !/ориентировочный/.test(w)).map(esc).join("<br>");
    show("preview");
  } catch (e) { showHomeMsg("Не удалось открыть маршрут: " + e.message, true); }
}
function closePreview() {
  show("map"); openMenu();
  clearMarkers(); S.route = null; S.geo = null;
  if (S.map) ["route", "done", "toll", "priv", "tolldone", "privdone", "restr", "dots", "off"].forEach(id => setGeo(id, id === "toll" || id === "priv" || id === "tolldone" || id === "privdone" || id === "restr" || id === "dots" ? {type: "FeatureCollection", features: []} : emptyLine()));
}
$("pvClose").onclick = closePreview;
$("pvGo").onclick = () => startNav(false);
$("pvDemo").onclick = () => startNav(true);

// ---------- голос ----------
function say(t) {
  t = clean(t); if (!t) return;
  S.lastSaid = t;
  if (!S.muted) native.speak(t);
}
function setMuted(v) { S.muted = v; ls("muted", v ? "1" : "0"); $("btnMute").textContent = $("mMute").textContent = v ? "🔇" : "🔊"; if (v && A) A.stopSpeak(); }

// ---------- иконки поворотов ----------
const TURN_ANGLE = {9: 45, 10: 90, 11: 135, 12: 180, 13: -180, 14: -135, 15: -90, 16: -45, 18: 45, 19: -45, 20: 45, 21: -45, 23: 25, 24: -25, 37: 20, 38: -20};
function turnSvg(type) {
  if (type === 4 || type === 5 || type === 6) return '<svg viewBox="0 0 48 48"><path d="M12 6h4v38h-4zM18 8h22l-6 8 6 8H18z"/></svg>';
  if (type === 26 || type === 27) return roundaboutSvg(0, null);
  const path = d => '<path d="' + d + '" fill="none" stroke="#fff" stroke-width="7" stroke-linejoin="round"/>';
  if (type === 12 || type === 13) {   // разворот
    const g = '<svg viewBox="0 0 48 48">' + path("M33 45 V18 a10 10 0 0 0 -20 0 V28") + '<path d="M4 26 H22 L13 40 Z"/></svg>';
    return type === 12 ? g.replace('<svg viewBox="0 0 48 48">', '<svg viewBox="0 0 48 48" style="transform:scaleX(-1)">') : g;
  }
  const a = TURN_ANGLE[type] || 0, q = a * Math.PI / 180, x = 24 + 12 * Math.sin(q), y = 25 - 12 * Math.cos(q);
  return '<svg viewBox="0 0 48 48">' + path("M24 46 V25 L" + x.toFixed(1) + " " + y.toFixed(1)) +
    '<path transform="translate(' + x.toFixed(1) + " " + y.toFixed(1) + ") rotate(" + a + ')" d="M-10 1 L0 -12 L10 1 Z"/></svg>';
}
// кольцо: въезд снизу, стрелка в сторону нужного съезда, в середине номер съезда
function roundaboutSvg(angle, exit) {
  const q = angle * Math.PI / 180, at = r => (24 + r * Math.sin(q)).toFixed(1) + " " + (23 - r * Math.cos(q)).toFixed(1);
  return '<svg viewBox="0 0 48 48"><circle cx="24" cy="23" r="10" fill="none" stroke="#fff" stroke-width="5"/>' +
    '<path d="M24 47 V33 M' + at(11) + " L" + at(17) + '" fill="none" stroke="#fff" stroke-width="6"/>' +
    '<path transform="translate(' + at(16) + ") rotate(" + angle + ')" d="M-8 1 L0 -9 L8 1 Z"/>' +
    (exit ? '<text x="24" y="28" text-anchor="middle" font-size="14" font-weight="800" fill="#fff">' + exit + "</text>" : "") + "</svg>";
}
function exitNumber(m) {
  if (m.roundabout_exit_count) return m.roundabout_exit_count;
  const t = String(m.instruction || "").toLowerCase(), d = t.match(/([0-9]+)(-?(й|ый|ий|ом|м))? *съезд/);
  if (d) return +d[1];
  const i = ["перв", "втор", "трет", "четв", "пят", "шест", "седьм", "восьм"].findIndex(w => new RegExp(w + "[а-яё]* +съезд").test(t));
  return i < 0 ? null : i + 1;
}
function manIcon(r, i) {
  const m = r.mans[i];
  if (m.type !== 26) return turnSvg(m.type);
  const out = r.mans.slice(i + 1).find(x => x.type === 27);
  const brg = (a, b) => bearing([pointAt(r, a).lat, pointAt(r, a).lon], [pointAt(r, b).lat, pointAt(r, b).lon]);
  const angle = out ? Math.round(brg(out.s + 10, out.s + 50) - brg(Math.max(0, m.s - 50), Math.max(0, m.s - 10))) : 0;
  return roundaboutSvg(angle, exitNumber(m));
}
// следующий манёвр после i: «съезд с кольца» отдельно не показываем, он уже в значке кольца
function manAfter(r, i) {
  let k = i + 1;
  if (r.mans[i] && r.mans[i].type === 26 && r.mans[k] && r.mans[k].type === 27) k++;
  while (r.mans[k] && [1, 2, 3].includes(r.mans[k].type)) k++;
  return r.mans[k] ? k : -1;
}

// ---------- навигация ----------
function startNav(demo) {
  const r = S.route; if (!r) return;
  S.nav = {route: r, mi: 0, idx: 0, s: 0, said: new Set(), off: false, offN: 0, offSaid: 0, demo, x: 1, timer: null, simS: 0, speed: 0, zoneIn: new Set()};
  S.follow = true; S.headUp = true; $("btnNorth").textContent = "⬆"; $("btnRecenter").hidden = true;
  $("demobar").hidden = !demo; $("mp").hidden = true; $("offroute").hidden = true; $("alert").hidden = true;
  setMuted(S.muted);
  show("nav");
  const first = r.mans.find(m => [1, 2, 3].includes(m.type));
  r.mans.forEach((m, i) => { if ([1, 2, 3].includes(m.type)) S.nav.said.add("n" + i), S.nav.said.add("f" + i); });
  say("Маршрут " + (demo ? "для проверки " : "") + "готов. " + fmtDistWordsKm(r.km) + ". " + (first ? clean(first.verbal_pre || first.instruction) : ""));
  if (demo) {
    const n = S.nav, p0 = pointAt(r, 0);
    handleFix({lat: p0.lat, lon: p0.lon, speed: 0, bearing: p0.bearing, acc: 3});
    n.timer = setInterval(() => {
      n.simS = Math.min(r.total - 1, n.simS + 16.7 * n.x);
      const p = pointAt(r, n.simS);
      handleFix({lat: p.lat, lon: p.lon, speed: 16.7, bearing: p.bearing, acc: 3});
    }, 1000);
  } else native.startGps();
}
function fmtDistWordsKm(km) { return Math.round(km) + " " + plural(Math.round(km), ["километр", "километра", "километров"]); }
function stopNav() {
  const n = S.nav; if (!n) return;
  if (n.timer) clearInterval(n.timer);
  if (!n.demo) native.stopGps();
  S.nav = null;
  if (A) A.stopSpeak();
  $("confirm").hidden = true;
  if (S.route) { S.geo = buildGeo(S.route); Object.keys(S.geo).forEach(id => setGeo(id, S.geo[id])); }
  if (S.map) S.map.easeTo({bearing: 0, pitch: 0, padding: {top: 0, bottom: 0, left: 0, right: 0}, duration: 400});
  if (S.route) { show("preview"); fitRoute(S.route); } else show("map");
  native.startGps();
}
$("cNo").onclick = () => { $("confirm").hidden = true; };
$("cYes").onclick = stopNav;
$("btnMute").onclick = $("mMute").onclick = () => setMuted(!S.muted);
$("btnNorth").onclick = () => {
  S.headUp = !S.headUp; $("btnNorth").textContent = S.headUp ? "⬆" : "N";
  if (S.lastFix) followCamera(S.lastFix, S.lastPos);
};
$("btnLayers").onclick = $("mLayers").onclick = showLayers;
$("pvLayers").onclick = showLayers;
$("lmClose").onclick = () => { $("layerMenu").hidden = true; };
document.querySelectorAll("#layerMenu [data-l]").forEach(b => b.onclick = () => {
  S.layer = b.dataset.l; ls("layer", S.layer); applyStyle(); $("layerMenu").hidden = true;
});
$("btnNight").onclick = $("mNight").onclick = () => {
  S.night = !S.night; ls("night", S.night ? "1" : "0");
  applyStyle();
};
$("btnRecenter").onclick = () => { S.follow = true; $("btnRecenter").hidden = true; if (S.lastFix) followCamera(S.lastFix, S.lastPos); };
document.querySelectorAll("#demobar button").forEach(b => b.onclick = () => { if (S.nav) S.nav.x = +b.dataset.x; });

function handleFix(f) {
  if (S.nav && S.nav.demo && f.demo !== true && S.nav.timer && f._real) return;
  S.lastFix = f;
  if (!S.nav) {
    S.gpsOn = true; S.lastPos = {lat: f.lat, lon: f.lon};
    placeMe(f.lat, f.lon, f.bearing || S.lastHeading); ls("lastpos", f.lat.toFixed(5) + "," + f.lon.toFixed(5));
    if (S.centerOnFix && S.mode === "map" && S.map) { S.centerOnFix = false; S.map.jumpTo({center: [f.lon, f.lat], zoom: 15}); }
    return;
  }
  navUpdate(f);
}

function navUpdate(f) {
  const n = S.nav, r = n.route;
  let p = project(r, f.lat, f.lon, n.idx, 200);
  if (p.d > 80) { const g = project(r, f.lat, f.lon, 0, r.pts.length); if (g.d < p.d) p = g; }
  const tol = Math.max(45, Math.min(120, (f.acc || 0) * 1.5));
  const onRoute = p.d <= tol;
  const speedKmh = (f.speed != null && f.speed >= 0 ? f.speed : n.speed) * 3.6;
  n.speed = f.speed != null && f.speed >= 0 ? f.speed : n.speed;
  const moving = speedKmh > 4;
  if (f.bearing != null && f.bearing >= 0 && moving) S.lastHeading = f.bearing;
  else if (onRoute && moving) S.lastHeading = p.brg;

  if (onRoute) {
    if (n.off) { n.off = false; say("Вы вернулись на маршрут."); }
    n.offN = 0; n.idx = p.i; n.s = p.s;
  } else {
    n.offN++;
    if (n.offN >= 3) {
      if (!n.off) { n.off = true; n.offSaid = Date.now(); say("Вы съехали с маршрута."); }
      else if (Date.now() - n.offSaid > 60000) { n.offSaid = Date.now(); say("Вы вне маршрута. До маршрута " + distWords(p.d)); }
    }
  }
  const pos = onRoute ? {lat: p.lat, lon: p.lon} : {lat: f.lat, lon: f.lon};
  S.lastPos = pos;
  placeMe(pos.lat, pos.lon, S.lastHeading);

  if (onRoute) updateProgress(r, n.s, p.i);   // впереди — яркая линия, позади — тусклый след
  setGeo("off", onRoute || n.offN < 3 ? emptyLine() : {type: "Feature", geometry: {type: "LineString", coordinates: [[f.lon, f.lat], [p.lon, p.lat]]}});

  voiceAndHud(n, speedKmh, p, f);
  followCamera(f, pos);
}

function followCamera(f, pos) {
  if (!S.map || !S.follow || !pos) return;
  const sp = (S.nav ? S.nav.speed : 0) * 3.6;
  const z = sp > 85 ? 13.8 : sp > 60 ? 14.6 : sp > 35 ? 15.3 : sp > 10 ? 16 : 16.8;
  S.map.easeTo({center: [pos.lon, pos.lat], zoom: z, bearing: S.headUp ? S.lastHeading : 0, pitch: S.headUp ? 45 : 0,
    padding: {top: Math.round(window.innerHeight * 0.32), bottom: 0, left: 0, right: 0}, duration: 900, easing: t => t, essential: true});
}

function buildWatch(r) {
  const list = [];
  corr.active().filter(c => c.kind === "watch").forEach(c => list.push({id: "w" + c.id, lat: c.lat, lon: c.lon, text: "пункт контроля ITD"}));
  if (S.restr) S.restr.features.forEach((f, i) => {
    if (f.properties.kind === "weigh") list.push({id: "g" + i, lat: f.geometry.coordinates[1], lon: f.geometry.coordinates[0],
      text: f.properties.label === "ITD" ? "пункт контроля ITD" : "весы, возможно пункт контроля"});
  });
  return list.map(w => { const p = project(r, w.lat, w.lon, 0, r.pts.length); return p.d <= 60 ? Object.assign(w, {s: p.s}) : null; }).filter(Boolean);
}
function voiceAndHud(n, speedKmh, p, f) {
  const r = n.route, s = n.s;
  const far = speedKmh > 85 ? 2000 : speedKmh > 55 ? 1000 : 500, near = speedKmh > 85 ? 500 : speedKmh > 55 ? 300 : 150;
  while (n.mi < r.mans.length - 1 && r.mans[n.mi].s < s - 15) n.mi++;   // промежуточные точки тоже проходим дальше
  const m = r.mans[n.mi], nx = r.mans[n.mi + 1];
  const arrive = m && [4, 5, 6].includes(m.type);
  let d = m ? m.s - s : 0;
  if (m && !n.off) {
    const pre = clean(m.verbal_pre || m.instruction);
    if (d <= near && !n.said.has("n" + n.mi)) {
      n.said.add("n" + n.mi); n.said.add("f" + n.mi);
      let t = pre;
      if (nx && nx.s - m.s < 250 && ![4, 5, 6].includes(nx.type)) t += " Затем " + lc(clean(nx.verbal_pre || nx.instruction));
      say(t);
    } else if (d > near && d <= far && !n.said.has("f" + n.mi) && !arrive) {
      n.said.add("f" + n.mi);
      say("Через " + distWords(d) + " " + lc(pre));
    }
  }
  // пункты контроля ITD: ваши метки и весы из OSM
  if (!n.watch) n.watch = buildWatch(r);
  n.watch.forEach(w => {
    const ahead = w.s - s;
    if (ahead > 0 && ahead <= 400 && !n.said.has(w.id + "b")) { n.said.add(w.id + "a"); n.said.add(w.id + "b"); say("Впереди " + w.text + "."); }
    else if (ahead > 400 && ahead <= 1500 && !n.said.has(w.id + "a")) { n.said.add(w.id + "a"); say("Через " + distWords(ahead) + " " + w.text + "."); }
  });
  // зоны: e-TOLL и запреты
  let alert = null;
  const prio = {bad: 3, dest: 2, toll: 1, priv: 1};
  r.zones.forEach(z => {
    const ahead = z.s0 - s, inside = s >= z.s0 && s <= z.s1, id = z.id;
    const reason = (z.reasons && z.reasons[0]) || "";
    if (!inside && s > z.s1) {
      if (n.zoneIn.has(id) && !n.said.has(id + "o")) {
        n.said.add(id + "o");
        if (z.kind === "toll") say("Платный участок закончился."); else if (z.kind === "priv") say("Платная дорога оператора закончилась."); else if (z.kind === "bad") say("Запретный участок закончился.");
      }
      return;
    }
    if (!inside && ahead > 0 && ahead <= far && !n.said.has(id + "a")) {
      n.said.add(id + "a");
      if (z.kind === "toll") say("Через " + distWords(ahead) + " платная дорога e-TOLL.");
      else if (z.kind === "priv") say("Через " + distWords(ahead) + " платная дорога оператора. Оплата на шлагбауме, не через e-TOLL.");
      else if (z.kind === "bad") say("Внимание! Через " + distWords(ahead) + " участок, запрещённый для вашего грузовика. " + reason);
      else say("Через " + distWords(ahead) + " участок только для местной доставки.");
    }
    if (inside) {
      n.zoneIn.add(id);
      if (!n.said.has(id + "i")) {
        n.said.add(id + "i");
        if (z.kind === "bad") say("Внимание, вы на запретном участке. " + reason);
        else if (!n.said.has(id + "a")) say(z.kind === "toll" ? "Платная дорога e-TOLL." : z.kind === "priv" ? "Платная дорога оператора. Оплата на шлагбауме." : "Участок только для местной доставки.");
      }
    }
    if (ahead <= 2500) {
      const cand = {z, ahead: Math.max(0, ahead), inside, prio: prio[z.kind]};
      if (!alert || cand.prio > alert.prio || (cand.prio === alert.prio && cand.ahead < alert.ahead)) alert = cand;
    }
  });
  const al = $("alert");
  if (alert) {
    const z = alert.z, reason = (z.reasons && z.reasons[0]) || "";
    al.className = z.kind; al.hidden = false;
    if (z.kind === "toll") al.textContent = alert.inside ? "e-TOLL · ещё " + fmtDist(z.s1 - s) : "e-TOLL через " + fmtDist(alert.ahead);
    else if (z.kind === "priv") al.textContent = alert.inside ? "Платная дорога оператора · ещё " + fmtDist(z.s1 - s) : "Платная дорога оператора через " + fmtDist(alert.ahead);
    else if (z.kind === "bad") al.textContent = (alert.inside ? "ЗАПРЕТ · ещё " + fmtDist(z.s1 - s) : "ЗАПРЕТ через " + fmtDist(alert.ahead)) + (reason ? " · " + reason : "");
    else al.textContent = alert.inside ? "Только доставка · ещё " + fmtDist(z.s1 - s) : "Только доставка через " + fmtDist(alert.ahead);
  } else al.hidden = true;

  // экран
  $("offroute").hidden = !n.off;
  if (n.off) $("offroute").textContent = "Вы вне маршрута · " + fmtDist(p.d) + " до линии";
  $("mp").hidden = !m || n.off;
  if (m) {
    const k = manAfter(r, n.mi), icon = manIcon(r, n.mi);
    $("mpIcon").innerHTML = icon;
    $("mpDist").textContent = fmtDist(Math.max(0, d));
    $("mpNext").hidden = k < 0;
    if (k >= 0) { $("mpIcon2").innerHTML = manIcon(r, k); $("mpDist2").textContent = fmtDist(Math.max(0, r.mans[k].s - m.s)); }
    $("turnIcon").innerHTML = icon;
    $("turnDist").textContent = arrive && d < 40 ? "Вы прибыли" : fmtDist(Math.max(0, d));
    $("turnStreet").textContent = clean(m.instruction);
    $("turnThen").textContent = nx && nx.s - m.s < 600 && !arrive ? "Затем: " + clean(nx.instruction) : "";
  }
  const rem = Math.max(0, r.total - s);
  $("spd").textContent = Math.round(speedKmh);
  $("rem").textContent = fmtKm(rem / 1000) + " · " + fmtMin(r.min * (rem / r.total));
  $("remSub").textContent = "осталось" + (r.tollTotal ? " · e-TOLL " + zl(r.tollTotal) : "");
}

// ---------- ноутбук, файлы, карта ----------
function laptopBase() {
  let v = $("ip").value.trim().replace(/\/+$/, "");
  if (!v) return "";
  if (!/^https?:\/\//.test(v)) v = "http://" + (v.includes(":") ? v : v + ":8080");
  return v;
}
$("ip").value = ls("ip") || "";
$("btnFind").onclick = () => {
  if (!A) { showHomeMsg("Поиск ноутбука работает только в приложении.", true); return; }
  showHomeMsg(""); $("btnFind").disabled = true; $("btnFind").textContent = "Ищу…";
  $("laptopList").innerHTML = '<div class="hint">Проверяю адреса в сети, до 15 секунд…</div>';
  const id = S.cbId++;
  S.cbs[id] = (ok, text) => {
    $("btnFind").disabled = false; $("btnFind").textContent = "Найти ноутбук"; $("laptopList").innerHTML = "";
    let found = [], info = {}; try { info = ok ? JSON.parse(text) : {}; found = info.found || []; } catch (e) { /* пусто */ }
    if (!found.length) {
      const own = (info.own || []).join(", "), seen = (info.seen || []).join(", ");
      showHomeMsg("Ноутбук не найден. " + (own ? "Проверены сети телефона: " + own + ". " : "Телефон не подключён ни к одной подходящей сети (видны адреса: " + (seen || "нет") + "). ")
        + "Откройте в браузере телефона http://АДРЕС_НОУТБУКА:8080/health. Если страница не открывается, порт 8080 закрыт брандмауэром Windows.", true);
      return;
    }
    if (found.length > 1) {
      $("laptopList").innerHTML = found.map(a => `<div class="item rt"><div class="b"><div class="n">${esc(a)}</div></div>
        <button class="primary" data-ip="${esc(a)}">Выбрать</button></div>`).join("");
      return;
    }
    $("ip").value = found[0]; ls("ip", found[0]); showHomeMsg("Ноутбук найден: " + found[0]);
    $("btnLaptop").click();
  };
  A.findLaptop(id);
};
$("laptopList").addEventListener("click", e => {
  const b = e.target.closest("button[data-ip]"); if (!b) return;
  $("ip").value = b.dataset.ip; ls("ip", b.dataset.ip); $("btnLaptop").click();
});
$("btnLaptop").onclick = () => {
  const base = laptopBase(); if (!base) { showHomeMsg("Введите адрес ноутбука.", true); return; }
  ls("ip", $("ip").value.trim());
  $("laptopList").innerHTML = '<div class="hint">Подключаюсь…</div>'; showHomeMsg("");
  native.fetchText(base + "/routes", (ok, text) => {
    if (!ok) { $("laptopList").innerHTML = ""; showHomeMsg("Ноутбук не отвечает: " + text + ". Проверьте, что он в той же Wi-Fi и сервер запущен.", true); return; }
    let items = []; try { items = JSON.parse(text); } catch (e) { /* пусто */ }
    S.remote = items; $("laptopList").innerHTML = ""; refreshRoutes();
    showHomeMsg(items.length ? "На ноутбуке маршрутов: " + items.length + ". Они в списке «Маршруты» выше, у новых кнопка «Скачать»."
      : "На ноутбуке нет сохранённых маршрутов. Постройте маршрут и нажмите «Сохранить маршрут».", !items.length);
  });
};
$("btnFile").onclick = () => { if (A) A.pickRouteFile(); else $("fileIn").click(); };
$("fileIn").onchange = e => {
  const f = e.target.files[0]; if (!f) return;
  f.text().then(t => { try { store.addText(t); refreshRoutes(); showHomeMsg("Маршрут добавлен."); } catch (err) { showHomeMsg(err.message, true); } });
};
$("btnMapNet").onclick = () => {
  const base = laptopBase(); if (!base) { showHomeMsg("Введите адрес ноутбука в разделе «Ноутбук».", true); return; }
  if (!A) { showHomeMsg("Загрузка карты работает только в приложении.", true); return; }
  ls("ip", $("ip").value.trim()); showHomeMsg(""); A.downloadMap(base + "/map/poland.mbtiles"); setTimeout(renderChips, 200);
};
$("btnMapFile").onclick = () => { if (A) { showHomeMsg(""); A.pickMapFile(); setTimeout(renderChips, 800); } else showHomeMsg("Только в приложении.", true); };
$("btnMapDel").onclick = () => { if (A) A.deleteMap(); };
$("btnMapCancel").onclick = () => { if (A) A.cancelMap(); };
$("btnVoice").onclick = () => {
  const v = A ? A.voiceState() : "ok";
  $("testOut").textContent = v === "no-ru" ? "На телефоне нет русского голоса: Настройки → Общие → Синтез речи → добавьте русский язык." : "";
  native.speak("Проверка голоса. Через триста метров поверните направо.");
  renderChips();
};
$("btnGps").onclick = () => {
  $("testOut").textContent = "Ищу спутники… выйдите на открытое место.";
  S.gpsTest = true; native.startGps();
};

window.__native = {
  onGps(lat, lon, speed, brg, acc) {
    S.gpsOn = true;
    if (S.gpsTest) { S.gpsTest = false; $("testOut").textContent = `GPS работает: ${lat.toFixed(5)}, ${lon.toFixed(5)} (точность ${Math.round(acc)} м)`; renderChips(); }
    handleFix({lat, lon, speed: speed < 0 ? null : speed, bearing: brg < 0 ? null : brg, acc: acc < 0 ? null : acc, _real: true});
  },
  onGpsState(on) { S.gpsOn = on; if (!on) $("testOut").textContent = "GPS выключен: включите геолокацию в настройках телефона."; renderChips(); },
  onPermission(ok) { if (!ok) { S.gpsOn = false; showHomeMsg("Без доступа к местоположению ведение по маршруту не работает.", true); } renderChips(); },
  onError(msg) { showHomeMsg(msg, true); },
  onRouteImported(meta) { refreshRoutes(); showHomeMsg("Маршрут добавлен: " + (JSON.parse(meta).name || "")); },
  onFetch(id, ok, text) { const cb = S.cbs[id]; delete S.cbs[id]; if (cb) cb(ok, text); },
  onMapProgress(done, total) {
    $("mapBar").hidden = false; $("btnMapNet").hidden = $("btnMapFile").hidden = true; $("btnMapCancel").hidden = false;
    $("mapFill").style.width = (total > 0 ? Math.min(100, done / total * 100) : 50) + "%";
    $("mapState").textContent = "Загрузка карты: " + Math.round(done / 1e6) + (total > 0 ? " из " + Math.round(total / 1e6) : "") + " МБ";
  },
  onMapDone(ok, msg) {
    S.hasTiles = mapInfo().exists; renderChips();
    if (!ok) showHomeMsg("Карта: " + msg, true);
    else { showHomeMsg(S.hasTiles ? "Карта готова." : "Карта удалена."); applyStyle(); }
  }
};

// ---------- старт ----------
// ---------- мои отметки знаков ----------
const SIGN_RU = {height: "высота", weight: "вес", width: "ширина", length: "длина", axle: "ось", other: "знак"};
const SIGN_UNIT = {height: "м", weight: "т", width: "м", length: "м", axle: "т", other: ""};
const corr = {
  list() { try { return JSON.parse(ls("corr") || "[]"); } catch (e) { return []; } },
  save(a) { ls("corr", JSON.stringify(a)); },
  active() { return this.list().filter(c => !c.deleted); },
  upsert(c) { this.save(this.list().filter(x => x.id !== c.id).concat([c])); },
  text(c) {
    if (c.kind === "hide") return "Убран знак: " + osm.title(c.label);
    if (c.kind === "watch") return "Контроль ITD" + (c.note ? " · " + c.note : "");
    if (c.kind === "allow") return "Можно проехать" + (c.note ? " · " + c.note : "");
    return "Нельзя: " + SIGN_RU[c.sign] + (c.value != null ? " " + c.value + " " + SIGN_UNIT[c.sign] : "") + (c.note ? " · " + c.note : "");
  }
};
S.cmarkers = []; S.cdraft = null;
function corrSegGeo() {
  return {type: "FeatureCollection", features: corr.active().filter(c => c.lat2 != null).map(c => ({
    type: "Feature", properties: {dashed: c.path ? 0 : 1},
    geometry: {type: "LineString", coordinates: (c.path || [[c.lat, c.lon], [c.lat2, c.lon2]]).map(p => [p[1], p[0]])}}))};
}
function addCorrLayers() {
  const m = S.map; if (!m) return;
  if (m.getSource("cseg")) { m.getSource("cseg").setData(corrSegGeo()); return; }
  m.addSource("cseg", {type: "geojson", data: corrSegGeo()});
  const before = routeBottom(m);
  const w = ["interpolate", ["linear"], ["zoom"], 8, 2, 12, 5, 17, 10];
  m.addLayer({id: "cseg-line", type: "line", source: "cseg", filter: ["==", ["get", "dashed"], 0],
    layout: {"line-cap": "round", "line-join": "round"}, paint: {"line-color": "#e5484d", "line-width": w}}, before);
  m.addLayer({id: "cseg-dash", type: "line", source: "cseg", filter: ["==", ["get", "dashed"], 1],
    paint: {"line-color": "#e5484d", "line-width": 4, "line-dasharray": [2, 2]}}, before);
}
function renderCorrMarkers() {
  if (!S.map) return;
  if (S.map.isStyleLoaded()) addCorrLayers();
  const list = [];
  corr.active().filter(c => c.kind !== "hide").forEach(c => {
    const type = c.kind === "watch" ? "itd" : c.kind === "allow" ? "allow" : c.value != null && c.sign !== "other" ? c.sign : "no";
    const pts = [[c.lat, c.lon]].concat(c.lat2 != null ? [[c.lat2, c.lon2]] : []);
    pts.forEach(p => list.push({lat: p[0], lon: p[1], type, value: c.value, tap: () => openSignMenu(c.lat, c.lon, c)}));
  });
  signs.set("corr", list);
  applyHidden();
}
function renderCorrHome() {
  const a = corr.active().slice().sort((x, y) => (y.updated || 0) - (x.updated || 0));
  $("corrList").innerHTML = a.length ? a.map(c => `<div class="citem"><div class="b">${esc(corr.text(c))}<div class="hint">${c.lat.toFixed(4)}, ${c.lon.toFixed(4)}</div></div>
      <button data-cdel="${esc(c.id)}">${c.kind === "hide" ? "Вернуть" : "✕"}</button></div>`).join("") : '<div class="hint">Отметок пока нет.</div>';
}
function signRender() {
  const d = S.cdraft; if (!d) return;
  document.querySelectorAll("#smKind [data-k]").forEach(b => b.classList.toggle("on", b.dataset.k === d.kind));
  document.querySelectorAll("#smSigns [data-s]").forEach(b => b.classList.toggle("on", b.dataset.s === d.sign));
  $("smSignWrap").hidden = d.kind !== "deny";
  $("smSeg").hidden = d.kind !== "deny";
  $("smValWrap").hidden = d.sign === "other";
  $("smSegInfo").textContent = d.lat2 != null
    ? "Участок до точки " + d.lat2.toFixed(5) + ", " + d.lon2.toFixed(5) + (d.path ? " (дорога найдена ноутбуком)" : " (после синхронизации ноутбук найдёт дорогу)")
    : "Нужна вся улица? Укажите, где она заканчивается.";
  $("smEnd").textContent = d.lat2 != null ? "Изменить конец участка" : "Указать конец участка";
  $("smEndClear").hidden = d.lat2 == null;
  $("smUnit").textContent = SIGN_UNIT[d.sign] ? "(" + SIGN_UNIT[d.sign] + ")" : "";
}
function picking(text) {   // ждём нового места на карте; значки не мешают нажать рядом со старой точкой
  document.body.classList.toggle("picking", !!text);
  $("pickHint").hidden = !text; if (text) $("pickHint").textContent = text + " Нажмите здесь, чтобы отменить.";
}
function openSignMenu(lat, lon, existing) {
  S.cdraft = existing ? Object.assign({}, existing)
    : {id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), lat, lon, kind: "deny", sign: "height", value: null, note: ""};
  $("smPos").textContent = (existing ? "Отметка · " : "Новая отметка · ") + lat.toFixed(5) + ", " + lon.toFixed(5);
  $("smVal").value = S.cdraft.value != null ? String(S.cdraft.value) : "";
  $("smNote").value = S.cdraft.note || "";
  $("smDel").hidden = !(existing && corr.list().some(c => c.id === existing.id && !c.deleted)); $("smErr").hidden = true;
  $("smMove").hidden = $("smDel").hidden;
  $("smPlace").hidden = !$("smDel").hidden;
  signRender(); $("signMenu").hidden = false;
}
document.querySelectorAll("#smKind [data-k]").forEach(b => b.onclick = () => { S.cdraft.kind = b.dataset.k; signRender(); });
document.querySelectorAll("#smSigns [data-s]").forEach(b => b.onclick = () => { S.cdraft.sign = b.dataset.s; signRender(); });
$("smCancel").onclick = () => { $("signMenu").hidden = true; S.cdraft = null; };
function captureDraft() {
  const d = S.cdraft; d.note = $("smNote").value.trim().slice(0, 100);
  const v = parseFloat($("smVal").value.replace(",", ".")); d.value = v > 0 ? v : null;
}
$("smEnd").onclick = () => {
  captureDraft(); S.cdraft.pickEnd = true; $("signMenu").hidden = true;
  picking("Долгое нажатие на карте там, где участок заканчивается.");
};
$("smMove").onclick = () => {
  captureDraft(); S.cdraft.pickStart = true; $("signMenu").hidden = true;
  picking("Долгое нажатие на карте в новом месте точки.");
};
$("pickHint").onclick = () => { picking(""); if (S.cdraft) { delete S.cdraft.pickEnd; delete S.cdraft.pickStart; openSignMenu(S.cdraft.lat, S.cdraft.lon, S.cdraft); } };
$("smEndClear").onclick = () => { const d = S.cdraft; ["lat2", "lon2", "path", "mids", "endChanged"].forEach(k => delete d[k]); signRender(); };
function onMapPoint(lat, lon) {
  const d = S.cdraft;
  if (d && d.pickStart) {
    delete d.pickStart; d.lat = lat; d.lon = lon; d.endChanged = true; picking("");
    openSignMenu(d.lat, d.lon, d); return;
  }
  if (d && d.pickEnd) {
    delete d.pickEnd; d.lat2 = lat; d.lon2 = lon; d.endChanged = true; picking("");
    openSignMenu(d.lat, d.lon, d); return;
  }
  openSignMenu(lat, lon);
}
$("smSave").onclick = () => {
  const d = S.cdraft; if (!d) return;
  let v = null;
  if (d.kind === "deny" && d.sign !== "other") {
    v = parseFloat($("smVal").value.replace(",", "."));
    if (!(v > 0 && v <= 100)) { $("smErr").textContent = "Введите число со знака, например 3.9."; $("smErr").hidden = false; return; }
  }
  d.value = d.kind === "deny" ? v : null;
  if (d.kind !== "deny") { d.sign = "other"; ["lat2", "lon2", "path", "mids"].forEach(k => delete d[k]); }
  d.note = $("smNote").value.trim().slice(0, 100);
  d.updated = Date.now(); d.deleted = false;
  if (d.endChanged) { delete d.path; delete d.mids; delete d.endChanged; }
  (d._hide || []).forEach(h => corr.upsert(h)); delete d._hide;
  corr.upsert(d); $("signMenu").hidden = true;
  renderCorrMarkers(); renderCorrHome();
};
let osmPick = null;
function openOsmMenu(label, at, paths) {
  if (S.cdraft && S.cdraft.pickEnd) return;
  osmPick = {label, at, paths};
  const p = osm.parse(label);
  $("omTitle").textContent = "Знак из карты: " + osm.title(label);
  $("omEdit").hidden = p.type === "itd" || p.type === "scale";
  $("osmMenu").hidden = false;
}
$("omCancel").onclick = () => { $("osmMenu").hidden = true; };
$("omDel").onclick = () => {
  const o = osmPick; $("osmMenu").hidden = true;
  osm.hides(o.label, o.at, o.paths).forEach(h => corr.upsert(h));
  renderCorrMarkers(); renderCorrHome();
};
$("omEdit").onclick = () => {
  const o = osmPick; $("osmMenu").hidden = true;
  const r = osm.replacement(o.label, o.paths.reduce((a, b) => b.length > a.length ? b : a));
  openSignMenu(r.lat, r.lon);
  Object.assign(S.cdraft, r, {_hide: osm.hides(o.label, o.at, o.paths)});
  $("smPos").textContent = "Изменить знак из карты: " + osm.title(o.label);
  $("smVal").value = r.value != null ? String(r.value) : ""; signRender();
};
$("smDel").onclick = () => {
  const d = S.cdraft; if (!d) return;
  d.deleted = true; d.updated = Date.now(); corr.upsert(d); $("signMenu").hidden = true;
  renderCorrMarkers(); renderCorrHome();
};
$("corrList").addEventListener("click", e => {
  const b = e.target.closest("button[data-cdel]"); if (!b) return;
  const c = corr.list().find(x => x.id === b.dataset.cdel); if (!c) return;
  c.deleted = true; c.updated = Date.now(); corr.upsert(c); renderCorrMarkers(); renderCorrHome();
});
$("btnSign").onclick = $("mSign").onclick = () => {
  const p = S.lastPos || (S.map ? {lat: S.map.getCenter().lat, lon: S.map.getCenter().lng} : null);
  if (p) openSignMenu(p.lat, p.lon);
};
$("btnCorrSync").onclick = () => {
  const msg = (t, bad) => { $("corrMsg").innerHTML = `<div class="${bad ? "err" : "ok"}">${esc(t)}</div>`; };
  const btn = $("btnCorrSync");
  const base = laptopBase(); if (!base) { msg("Введите адрес ноутбука в разделе «Ноутбук» (например 192.168.0.17:8080).", true); return; }
  ls("ip", $("ip").value.trim());
  if (!native) { msg("Синхронизация работает только в приложении.", true); return; }
  btn.disabled = true; msg("Отправляю отметки на ноутбук…");
  const done = () => { btn.disabled = false; };
  const guard = setTimeout(() => { done(); msg("Ноутбук не ответил за 20 секунд. Проверьте, что он включён и Docker запущен.", true); }, 20000);
  native.postText(base + "/corrections/sync", JSON.stringify({items: corr.list()}), (ok, text) => {
    clearTimeout(guard); done();
    if (!ok) { msg("Не удалось синхронизировать: " + text, true); return; }
    let remote = []; try { remote = JSON.parse(text); } catch (e) { msg("Ноутбук ответил непонятно: " + String(text).slice(0, 120), true); return; }
    const m = {}; corr.list().concat(remote).forEach(c => { if (!m[c.id] || (c.updated || 0) > (m[c.id].updated || 0)
      || ((c.updated || 0) === (m[c.id].updated || 0) && c.path && !m[c.id].path)) m[c.id] = c; });
    corr.save(Object.values(m)); renderCorrMarkers(); renderCorrHome();
    msg("Готово: отправлено " + corr.active().length + " отм. Обновите страницу планировщика на ноутбуке (F5). Маршруты постройте заново.");
  });
};
function setupLongPress() {
  if (!S.map) return;
  let lp = null;
  const cancel = () => { if (lp) { clearTimeout(lp); lp = null; } };
  S.map.on("touchstart", e => {
    cancel();
    if (e.originalEvent && e.originalEvent.touches && e.originalEvent.touches.length > 1) return;
    lp = setTimeout(() => { lp = null; onMapPoint(e.lngLat.lat, e.lngLat.lng); }, 650);
  });
  ["touchend", "touchcancel", "dragstart"].forEach(ev => S.map.on(ev, cancel));
  S.map.on("contextmenu", e => onMapPoint(e.lngLat.lat, e.lngLat.lng));
  renderCorrMarkers();
}

// ---------- запретные для вашего грузовика дороги (всегда на карте) ----------
S.restr = null;
function restrFileSize() { try { return A ? A.fileSize("restrictions.json") : ""; } catch (e) { return ""; } }
function addRestrLayers() {
  const m = S.map; if (!m || !S.restr) return;
  setRestrSigns();
  if (m.getSource("rdb")) { m.getSource("rdb").setData(S.restr); return; }
  m.addSource("rdb", {type: "geojson", data: S.restr});
  const col = ["match", ["get", "kind"], "forbidden", "#e5484d", "#f08a24"];
  const before = routeBottom(m);
  m.addLayer({id: "rdb-line", type: "line", source: "rdb", minzoom: 8, filter: ["==", ["geometry-type"], "LineString"],
    layout: {"line-cap": "round", "line-join": "round", visibility: S.showRestr ? "visible" : "none"},
    paint: {"line-color": col, "line-opacity": 0.9, "line-width": ["interpolate", ["linear"], ["zoom"], 8, 1.5, 12, 4, 17, 9]}}, before);
}
function setRestrSigns() {
  signs.set("restr", !S.restr ? [] : S.restr.features.filter(f => f.geometry.type === "Point").map(f => Object.assign(
    {lat: f.geometry.coordinates[1], lon: f.geometry.coordinates[0]}, signs.parse(f.properties.label),
    {tap: () => { const at = [f.geometry.coordinates[1], f.geometry.coordinates[0]]; openOsmMenu(f.properties.label, at, osm.pathsAt(S.restr, at, f.properties.label)); }}))
    .filter(it => S.showRestr || it.type === "itd" || it.type === "scale"));
}
// ---------- дороги e-TOLL (та же сеть, по которой считается стоимость) ----------
let etollData = null, etollLoading = false;
function addEtollLayer() {
  const m = S.map; if (!m || !S.showEtoll) return;
  if (!etollData) {
    if (etollLoading) return;
    etollLoading = true;
    fetch("etoll.json").then(r => r.ok ? r.json() : Promise.reject()).then(list => {
      etollData = {type: "FeatureCollection", features: list.map(s => ({type: "Feature", properties: {cat: s.cat},
        geometry: {type: "MultiLineString", coordinates: s.lines.map(l => l.map(p => [p[1], p[0]]))}}))};
      etollLoading = false;
      if (S.map.isStyleLoaded()) addEtollLayer(); else S.map.once("idle", addEtollLayer);
    }).catch(() => { etollLoading = false; showHomeMsg("Не удалось открыть дороги e-TOLL.", true); });
    return;
  }
  if (!m.getSource("etoll")) m.addSource("etoll", {type: "geojson", data: etollData});
  if (m.getLayer("etoll-line")) { m.setLayoutProperty("etoll-line", "visibility", "visible"); return; }
  const before = ["rdb-line", "cseg-line", "cseg-dash", "route-done", "route-casing"].find(id => m.getLayer(id));   // под запретами и маршрутом
  m.addLayer({id: "etoll-line", type: "line", source: "etoll", layout: {"line-cap": "round", "line-join": "round"},
    paint: {"line-color": ["match", ["get", "cat"], "A", "#7b2ff7", "S", "#e6007e", "#00838f"], "line-opacity": 0.9,
      "line-width": ["interpolate", ["linear"], ["zoom"], 5, 1.5, 12, 4, 17, 9]}}, before);
}
function applyLayers() {
  const m = S.map; if (!m) return;
  if (m.getLayer("rdb-line")) m.setLayoutProperty("rdb-line", "visibility", S.showRestr ? "visible" : "none");
  setRestrSigns();
  if (S.showEtoll) addEtollLayer();
  else if (m.getLayer("etoll-line")) m.setLayoutProperty("etoll-line", "visibility", "none");
}
$("lyRestr").onchange = e => { S.showRestr = e.target.checked; ls("showRestr", S.showRestr ? "1" : "0"); applyLayers(); };
$("lyEtoll").onchange = e => { S.showEtoll = e.target.checked; ls("showEtoll", S.showEtoll ? "1" : "0"); applyLayers(); };

function loadRestrFromDevice() {
  if (!restrFileSize()) return;
  fetch("/files/restrictions.json").then(r => r.ok ? r.json() : Promise.reject()).then(g => {
    S.restrRaw = g; S.restr = osm.filter(g, removedSigns()); if (S.map) { if (S.map.isStyleLoaded()) addRestrLayers(); else S.map.once("idle", addRestrLayers); }
    renderRestrState();
  }).catch(() => { S.restr = S.restrRaw = null; renderRestrState(); });
}
function renderRestrState() {
  const sz = restrFileSize();
  $("restrState").textContent = (sz || !A) && S.restr
    ? `Запретные участки загружены (${(sz / 1e6).toFixed(1)} МБ, объектов: ${S.restr.features.length}).`
    : "Запретные участки не загружены.";
  $("btnRestrDel").hidden = !sz;
}
function vehicleQuery() {  // габариты берём из последнего сохранённого маршрута
  for (const m of store.list()) {
    try {
      const v = JSON.parse(store.read(m.id)).vehicle;
      if (v) return ["weight_t", "height_m", "width_m", "length_m", "axle_load_t"]
        .filter(k => v[k] != null).map(k => k + "=" + encodeURIComponent(v[k])).join("&");
    } catch (e) { /* дальше */ }
  }
  return "";
}
$("btnRestr").onclick = () => {
  const base = laptopBase(); if (!base) { showHomeMsg("Введите адрес ноутбука в разделе «Ноутбук».", true); return; }
  ls("ip", $("ip").value.trim());
  $("restrState").textContent = "Загрузка запретных участков…";
  if (!A) { fetch(base + "/map/restrictions?" + vehicleQuery()).then(r => r.ok ? r.json() : Promise.reject(new Error("ответ " + r.status)))
      .then(g => { S.restrRaw = g; S.restr = osm.filter(g, removedSigns()); addRestrLayers(); renderRestrState(); }, e => showHomeMsg("Не удалось: " + e.message, true)); return; }
  native.downloadFile(base + "/map/restrictions?" + vehicleQuery(), "restrictions.json", (ok, text) => {
    if (!ok) { renderRestrState(); showHomeMsg("Не удалось загрузить запретные участки: " + text, true); return; }
    loadRestrFromDevice();
  });
};
$("btnRestrDel").onclick = () => { if (A) A.deleteFile("restrictions.json"); S.restr = S.restrRaw = null; setRestrSigns();
  if (S.map) { ["rdb-txt", "rdb-pt", "rdb-line"].forEach(id => S.map.getLayer(id) && S.map.removeLayer(id)); if (S.map.getSource("rdb")) S.map.removeSource("rdb"); }
  renderRestrState(); };

initMap();
setupLongPress();
renderRestrState();
setTimeout(loadRestrFromDevice, 300);
renderCorrHome();
refreshRoutes(); renderChips(); setMuted(S.muted); show("map");
native.startGps();
if (A) setTimeout(renderChips, 1500);  // голос успевает инициализироваться
