/* Слой «Участки e-TOLL»: официальные участки ITD на линиях дорог из OSM. Только показывает, в расчёте маршрута не участвует.
   Используется планировщиком (index.html) и отдельным экраном /etoll. Данные: /etoll/data.json */
(function () {
  "use strict";
  var CAT = {A: "#7b2ff7", S: "#e6007e", G: "#00838f"};
  var CAT_NAME = {A: "A — автомагистраль", S: "S — скоростная", G: "G — прочие платные (DK)"};
  var ST = {MATCHED: "Надёжно сопоставлен", PARTIAL: "Найден частично", AMBIGUOUS: "Несколько вариантов",
            REVIEW: "Требует проверки", UNMATCHED: "Геометрия не найдена"};
  var DASH = {MATCHED: null, PARTIAL: "14 7", AMBIGUOUS: "3 7", REVIEW: "8 7"};

  function esc(t) {
    return String(t == null ? "" : t).replace(/[&<>"]/g, function (c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c];
    });
  }
  function km(m) { return (m / 1000).toFixed(m < 100000 ? 2 : 1) + " км"; }
  function popup(s) {
    var sure = s.status === "MATCHED";
    return '<div style="max-width:260px;font:13px/1.4 system-ui,sans-serif">' +
      "<b>" + esc(s.road) + "</b> · категория " + esc(s.cat) + "<br>" + esc(s.name) + "<br>" +
      "Официальная длина: <b>" + km(s.m) + "</b>" + (s.found_m ? "<br>Длина линии на карте: " + km(s.found_m) : "") +
      '<br>Статус: <b style="color:' + (sure ? "#1a7f37" : "#b35900") + '">' + ST[s.status] + "</b> (" + s.status + ")" +
      (sure ? "" : "<br><b>Линия не подтверждена — не считать достоверной.</b>") +
      (s.reason ? '<br><span style="color:#666">' + esc(s.reason) + "</span>" : "") +
      '<br><span style="color:#999">' + esc(s.id) + "</span></div>";
  }

  function EtollLayer(map) {
    if (!map.getPane("etoll")) { map.createPane("etoll").style.zIndex = 390; }   // ниже маршрута
    var renderer = L.canvas({pane: "etoll", tolerance: 6, padding: 0.3});
    var group = L.layerGroup(), shapes = {}, data = null, loading = null;
    var on = {cat: {A: true, S: true, G: true}, st: {MATCHED: true, PARTIAL: true, AMBIGUOUS: true, REVIEW: true, UNMATCHED: true}};

    function make(s) {
      var parts = [], sure = s.status === "MATCHED";
      var opt = {renderer: renderer, color: CAT[s.cat], weight: sure ? 5 : 4, opacity: sure ? 0.95 : 0.6,
                 dashArray: DASH[s.status] || null, bubblingMouseEvents: false};
      s.lines.forEach(function (c) { parts.push(L.polyline(c, opt)); });
      // без линии показываем только найденные точки (пустые кружки), никаких прямых между ними
      s.points.forEach(function (p) {
        parts.push(L.circleMarker(p, {renderer: renderer, radius: 5, color: CAT[s.cat], weight: 2, fillColor: "#fff",
                                      fillOpacity: 1, bubblingMouseEvents: false}));
      });
      if (!parts.length) return null;
      var g = L.featureGroup(parts);
      g.bindPopup(popup(s));
      return g;
    }
    function draw() {
      group.clearLayers();
      if (!data) return;
      data.sections.forEach(function (s) {
        if (!on.cat[s.cat] || !on.st[s.status]) return;
        if (shapes[s.id] === undefined) shapes[s.id] = make(s);
        if (shapes[s.id]) group.addLayer(shapes[s.id]);
      });
    }
    function load() {
      if (!loading) {
        loading = fetch("/etoll/data.json", {cache: "no-cache"}).then(function (r) {
          if (!r.ok) throw new Error(r.status === 404 ? "Данные карты ещё не собраны: запустите show_etoll_map.bat" : "Ошибка " + r.status);
          return r.json();
        }).then(function (d) { data = d; draw(); return d; }, function (e) { loading = null; throw e; });
      }
      return loading;
    }
    return {
      group: group, load: load, CAT: CAT, CAT_NAME: CAT_NAME, ST: ST,
      set: function (kind, key, value) { on[kind][key] = value; draw(); },
      show: function (id) {
        var s = data && data.sections.filter(function (x) { return x.id === id; })[0];
        if (!s) return false;
        if (shapes[s.id] === undefined) shapes[s.id] = make(s);
        var g = shapes[s.id];
        if (!g) return false;
        group.addLayer(g);
        map.fitBounds(g.getBounds(), {maxZoom: 14, padding: [40, 40]});
        g.openPopup();
        return true;
      }
    };
  }
  window.EtollLayer = EtollLayer;

  // встраивание в планировщик: пункт в переключателе слоёв, по умолчанию выключен
  if (!window.ETOLL_STANDALONE && typeof map !== "undefined" && typeof layersCtl !== "undefined") {
    var layer = EtollLayer(map);
    layersCtl.addOverlay(layer.group, "Участки e-TOLL (проверка)");
    map.on("overlayadd", function (e) {
      if (e.layer === layer.group) layer.load().catch(function (err) { alert(err.message); });
    });
  }
})();
