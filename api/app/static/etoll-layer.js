/* Слой «Участки e-TOLL»: та же сеть, по которой считается стоимость (siatka_drog.json + названия ITD).
   Используется планировщиком (index.html) и отдельным экраном /etoll. Данные: /etoll/data.json */
(function () {
  "use strict";
  var CAT = {A: "#7b2ff7", S: "#e6007e", G: "#00838f"};
  var CAT_NAME = {A: "A — автомагистраль", S: "S — скоростная", G: "G — прочие платные (DK)"};

  function esc(t) {
    return String(t == null ? "" : t).replace(/[&<>"]/g, function (c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c];
    });
  }
  function popup(s) {
    var h = '<div style="max-width:260px;font:13px/1.4 system-ui,sans-serif">';
    if (!s.name) return h + "Платный участок e-TOLL<br><span style=\"color:#666\">Название не определено.</span></div>";
    return h + "<b>" + esc(s.road) + "</b> · категория " + esc(s.cat) + "<br>" + esc(s.name) + "<br>Официальная длина: <b>" +
      (s.m / 1000).toFixed(2) + " км</b>" +
      (s.sure ? "" : '<br><span style="color:#b35900">Название подобрано предположительно.</span>') +
      '<br><span style="color:#999">' + esc(s.id) + "</span></div>";
  }

  function EtollLayer(map) {
    if (!map.getPane("etoll")) { map.createPane("etoll").style.zIndex = 390; }   // ниже маршрута
    var renderer = L.canvas({pane: "etoll", tolerance: 6, padding: 0.3});
    var group = L.layerGroup(), shapes = {}, data = null, loading = null;
    var on = {A: true, S: true, G: true};

    function make(s) {
      var opt = {renderer: renderer, color: CAT[s.cat], weight: 5, opacity: 0.9, bubblingMouseEvents: false};
      var g = L.featureGroup(s.lines.map(function (c) { return L.polyline(c, opt); }));
      g.bindPopup(popup(s));
      return g;
    }
    function shape(s) { return shapes[s.id] || (shapes[s.id] = make(s)); }
    function draw() {
      group.clearLayers();
      if (data) data.sections.forEach(function (s) { if (on[s.cat]) group.addLayer(shape(s)); });
    }
    function load() {
      if (!loading) {
        loading = fetch("/etoll/data.json", {cache: "no-cache"}).then(function (r) {
          if (!r.ok) throw new Error("Ошибка " + r.status);
          return r.json();
        }).then(function (d) { data = d; draw(); return d; }, function (e) { loading = null; throw e; });
      }
      return loading;
    }
    return {
      group: group, load: load, CAT: CAT, CAT_NAME: CAT_NAME,
      set: function (key, value) { on[key] = value; draw(); },
      show: function (s) {
        var g = shape(s);
        group.addLayer(g);
        map.fitBounds(g.getBounds(), {maxZoom: 14, padding: [40, 40]});
        g.openPopup();
      }
    };
  }
  window.EtollLayer = EtollLayer;

  // встраивание в планировщик: пункт в переключателе слоёв, по умолчанию выключен
  if (!window.ETOLL_STANDALONE && typeof map !== "undefined" && typeof layersCtl !== "undefined") {
    var layer = EtollLayer(map);
    layersCtl.addOverlay(layer.group, "Участки e-TOLL");
    map.on("overlayadd", function (e) {
      if (e.layer === layer.group) layer.load().catch(function (err) { alert(err.message); });
    });
  }
})();
