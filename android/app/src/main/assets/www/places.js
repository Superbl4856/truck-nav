"use strict";
// «Мои места» в телефоне: папки с яркими цветами, точки на карте, обмен с ноутбуком. Работает без интернета.
const PLACE_COLORS = ["#e6194b", "#2e9e3f", "#2f5be7", "#f57c00", "#8e24aa", "#00a3b4", "#ff4fc3", "#e0b000", "#8d5524", "#86c400"];
const newId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
const table = key => ({
  all() { try { return JSON.parse(ls(key) || "[]"); } catch (e) { return []; } },
  save(a) { ls(key, JSON.stringify(a)); },
  live() { return this.all().filter(x => !x.deleted); },
  put(x) { this.save(this.all().filter(y => y.id !== x.id).concat([x])); }
});
const places = table("places"), folders = table("folders");
let selPlace = null, curFolder = "all", showPlaces = ls("showPlaces") !== "0", armedDel = null;
// ближе 15 м — то же самое место, второй раз не записываем
const twinOf = x => places.live().find(p => p.id !== x.id && hav([p.lat, p.lon], [x.lat, x.lon]) < 15);
const folderOf = (x, list) => (list || folders.live()).find(f => f.id === x.folder);

function renderPlaces() {
  const fs = folders.live(), all = places.live();
  if (curFolder !== "all" && curFolder && !fs.some(f => f.id === curFolder)) curFolder = "all";
  const idOf = x => folderOf(x, fs) ? x.folder : "";
  const count = id => all.filter(x => idOf(x) === id).length;
  const tab = (id, name, n, color) => `<button type="button" data-folder="${esc(id)}" aria-pressed="${curFolder === id}"${color ? ` style="--c:${esc(color)}"` : ""}>${color ? '<i class="fdot"></i>' : ""}${esc(name)} <small>${n}</small></button>`;
  const loose = count("");
  $("folderTabs").innerHTML = tab("all", "Все", all.length) + fs.map(f => tab(f.id, f.name, count(f.id), f.color)).join("")
    + (loose && fs.length ? tab("", "Без папки", loose, "#7d8a96") : "") + '<button type="button" id="folderNew">＋ Новая папка</button>';
  $("folderTools").hidden = !fs.some(f => f.id === curFolder);
  armedDel = null; $("folderDel").textContent = "Удалить папку";
  const q = $("placeSearch").value.trim().toLocaleLowerCase("ru");
  const a = all.filter(x => (curFolder === "all" || idOf(x) === curFolder) && (x.name + " " + (x.note || "")).toLocaleLowerCase("ru").includes(q))
    .sort((x, y) => x.name.localeCompare(y.name, "ru"));
  $("placesList").innerHTML = a.length ? a.map(x => `<div class="pl"><i class="fdot" style="--c:${esc(folderOf(x, fs)?.color || "#7d8a96")}"></i>
    <div class="b"><div class="n">${esc(x.name)}</div>${x.note ? `<div class="m">${esc(x.note)}</div>` : ""}</div>
    <button type="button" data-show="${esc(x.id)}" aria-label="Показать на карте">🗺</button><button type="button" data-edit="${esc(x.id)}" aria-label="Изменить">✎</button></div>`).join("")
    : `<div class="hint">${all.length ? "Здесь мест нет." : "Мест пока нет. Нажмите «Синхронизировать с ноутбуком»."}</div>`;
}

// ---------- точки на карте ----------
function placesGeo() {
  const fs = folders.live();
  // выбранная папка и выбранная точка рисуются сверху: иначе соседняя точка другого цвета их закрывает
  const rank = x => x.id === selPlace ? 2 : curFolder !== "all" && (folderOf(x, fs) ? x.folder : "") === curFolder ? 1 : 0;
  return {type: "FeatureCollection", features: places.live().map(x => ({type: "Feature",
    properties: {id: x.id, color: folderOf(x, fs)?.color || "#7d8a96", rank: rank(x)}, geometry: {type: "Point", coordinates: [x.lon, x.lat]}}))};
}
function addPlaceLayer() {
  const m = S.map; if (!m) return;
  if (m.getSource("places")) m.getSource("places").setData(placesGeo());
  else m.addSource("places", {type: "geojson", data: placesGeo()});
  if (!m.getLayer("places-dot")) m.addLayer({id: "places-dot", type: "circle", source: "places",
    paint: {"circle-color": ["get", "color"], "circle-stroke-color": "#fff", "circle-stroke-width": 2,
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 5, ["case", ["==", ["get", "rank"], 2], 7, 4],
        10, ["case", ["==", ["get", "rank"], 2], 10, 7], 15, ["case", ["==", ["get", "rank"], 2], 15, 11]]},
    layout: {"circle-sort-key": ["get", "rank"]}});
  m.setLayoutProperty("places-dot", "visibility", showPlaces ? "visible" : "none");
}
function redrawPlaces() {
  renderPlaces();
  if (S.map && S.map.isStyleLoaded()) addPlaceLayer(); else if (S.map) S.map.once("idle", addPlaceLayer);
}
function showOnMap(x) {
  if (!S.map) return;
  if (!showPlaces) { showPlaces = true; ls("showPlaces", "1"); addPlaceLayer(); }
  selPlace = x.id; addPlaceLayer();
  S.centerOnFix = false; closeMenu();
  S.map.jumpTo({center: [x.lon, x.lat], zoom: 15});
}

// ---------- окно места ----------
function openPlace(x) {
  const fs = folders.live(), old = places.live().some(p => p.id === x.id);
  $("pmTitle").textContent = old ? "Место" : "Новое место";
  const also = places.live().filter(p => p.id !== x.id && hav([p.lat, p.lon], [x.lat, x.lon]) < 15);
  $("pmPos").textContent = x.lat.toFixed(5) + ", " + x.lon.toFixed(5) + (also.length ? ". Здесь же: " + also.map(p => p.name).join("; ") : "");
  $("pmName").value = x.name || ""; $("pmNote").value = x.note || "";
  $("pmFolder").innerHTML = '<option value="">Без папки</option>' + fs.map(f => `<option value="${esc(f.id)}">${esc(f.name)}</option>`).join("");
  $("pmFolder").value = folderOf(x, fs) ? x.folder : "";
  $("pmDel").hidden = $("pmShow").hidden = !old; $("pmDel").textContent = "Удалить"; $("pmErr").hidden = true;
  $("pmSave").onclick = () => {
    const name = $("pmName").value.trim();
    if (!name) { $("pmErr").textContent = "Введите название."; $("pmErr").hidden = false; return; }
    const twin = !old && twinOf(x);
    if (twin) { $("pmErr").textContent = "Здесь уже есть место «" + twin.name + "»."; $("pmErr").hidden = false; return; }
    places.put({...x, name, note: $("pmNote").value.trim(), folder: $("pmFolder").value, updated: Date.now(), deleted: false});
    $("placeMenu").hidden = true; redrawPlaces();
  };
  $("pmShow").onclick = () => { $("placeMenu").hidden = true; showOnMap(x); };
  $("pmDel").onclick = () => {
    if ($("pmDel").textContent === "Удалить") { $("pmDel").textContent = "Точно удалить?"; return; }
    places.put({...x, deleted: true, updated: Date.now()}); $("placeMenu").hidden = true; redrawPlaces();
  };
  $("placeMenu").hidden = false;
}
const newPlace = (lat, lon) => openPlace({id: newId(), name: "", note: "", lat, lon, created: Date.now(),
  folder: curFolder === "all" ? "" : curFolder});
$("pmCancel").onclick = () => { $("placeMenu").hidden = true; };

// ---------- окно папки ----------
function openFolder(f) {
  const used = folders.live().map(x => x.color), free = PLACE_COLORS.filter(c => !used.includes(c));
  let color = f ? f.color : (free.length ? free : PLACE_COLORS)[Math.floor(Math.random() * (free.length || PLACE_COLORS.length))];
  const colors = PLACE_COLORS.includes(color) ? PLACE_COLORS : [color].concat(PLACE_COLORS);
  const paint = () => {
    $("fmColors").innerHTML = colors.map(c => `<button type="button" data-color="${esc(c)}" style="--c:${esc(c)}" aria-pressed="${c === color}" aria-label="Цвет ${esc(c)}"></button>`).join("");
  };
  $("fmTitle").textContent = f ? "Папка" : "Новая папка"; $("fmName").value = f ? f.name : ""; $("fmErr").hidden = true; paint();
  $("fmColors").onclick = e => { const b = e.target.closest("[data-color]"); if (b) { color = b.dataset.color; paint(); } };
  $("fmSave").onclick = () => {
    const name = $("fmName").value.trim();
    const twin = folders.live().some(x => x.name.toLocaleLowerCase("ru") === name.toLocaleLowerCase("ru") && (!f || x.id !== f.id));
    if (!name || twin) { $("fmErr").textContent = name ? "Папка с таким названием уже есть." : "Введите название."; $("fmErr").hidden = false; return; }
    const value = {id: f ? f.id : newId(), name, color, updated: Date.now(), deleted: false};
    folders.put(value); curFolder = value.id; $("folderMenu").hidden = true; redrawPlaces();
  };
  $("folderMenu").hidden = false;
}
$("fmCancel").onclick = () => { $("folderMenu").hidden = true; };

$("folderTabs").onclick = e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.id === "folderNew") { openFolder(null); return; }
  curFolder = b.dataset.folder; selPlace = null; redrawPlaces();
};
$("folderEdit").onclick = () => { const f = folders.live().find(x => x.id === curFolder); if (f) openFolder(f); };
$("folderDel").onclick = () => {   // сами места остаются, только без папки
  const f = folders.live().find(x => x.id === curFolder); if (!f) return;
  if (armedDel !== f.id) { armedDel = f.id; $("folderDel").textContent = "Удалить? Точки останутся"; return; }
  folders.put({...f, deleted: true, updated: Date.now()});
  places.live().filter(x => x.folder === f.id).forEach(x => places.put({...x, folder: "", updated: Date.now()}));
  curFolder = "all"; redrawPlaces();
};
$("placeSearch").oninput = renderPlaces;
$("placesList").onclick = e => {
  const b = e.target.closest("button"); if (!b) return;
  const x = places.live().find(p => p.id === (b.dataset.show || b.dataset.edit)); if (!x) return;
  if (b.dataset.show) showOnMap(x); else openPlace(x);
};
const placesMsg = (t, bad) => { $("placesMsg").innerHTML = t ? `<div class="${bad ? "err" : "ok"}">${esc(t)}</div>` : ""; };
$("placeHere").onclick = () => {
  const p = S.lastFix;
  if (!p) { native.startGps(); placesMsg("Пока нет сигнала GPS. Подождите несколько секунд или поставьте место долгим нажатием на карту.", true); return; }
  placesMsg(""); newPlace(p.lat, p.lon);
};
$("smPlace").onclick = () => {
  const d = S.cdraft; if (!d) return;
  $("signMenu").hidden = true; newPlace(d.lat, d.lon);
};
$("lyPlaces").checked = showPlaces;
$("lyPlaces").onchange = e => { showPlaces = e.target.checked; ls("showPlaces", showPlaces ? "1" : "0"); addPlaceLayer(); };

// ---------- обмен с ноутбуком ----------
$("btnPlacesSync").onclick = () => {
  const btn = $("btnPlacesSync"), base = laptopBase();
  if (!base) { placesMsg("Сначала введите адрес ноутбука в разделе «Ноутбук».", true); return; }
  ls("ip", $("ip").value.trim());
  btn.disabled = true; placesMsg("Обмениваюсь с ноутбуком…");
  let waiting = true;
  const guard = setTimeout(() => { waiting = false; btn.disabled = false; placesMsg("Ноутбук не ответил за 20 секунд. Проверьте, что он включён и Docker запущен.", true); }, 20000);
  native.postText(base + "/places/sync", JSON.stringify({places: places.all(), folders: folders.all()}), (ok, text) => {
    if (!waiting) return;
    clearTimeout(guard); btn.disabled = false;
    if (!ok) { placesMsg("Не удалось синхронизировать: " + text + ". Проверьте, что на ноутбуке запускали update.bat.", true); return; }
    let remote; try { remote = JSON.parse(text); if (!Array.isArray(remote.places) || !Array.isArray(remote.folders)) throw 0; }
    catch (e) { placesMsg("Ноутбук ответил непонятно: " + String(text).slice(0, 120), true); return; }
    [[places, remote.places], [folders, remote.folders]].forEach(([t, list]) => {
      const m = {}; t.all().concat(list).forEach(x => { if (!m[x.id] || (x.updated || 0) >= (m[x.id].updated || 0)) m[x.id] = x; });
      t.save(Object.values(m));
    });
    redrawPlaces();
    placesMsg("Готово: мест в телефоне " + places.live().length + ", папок " + folders.live().length + ".");
  });
};

if (S.map) {
  S.map.on("style.load", addPlaceLayer);
  S.map.on("click", "places-dot", e => {
    if (S.nav || (S.cdraft && (S.cdraft.pickEnd || S.cdraft.pickStart))) return;
    const x = places.live().find(p => p.id === e.features[0].properties.id); if (x) openPlace(x);
  });
}
redrawPlaces();
