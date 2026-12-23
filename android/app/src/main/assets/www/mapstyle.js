// Стиль карты под схему OpenMapTiles (тайлы делает planetiler). Без иконок: нужны только шрифты.
const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/";
function rasterStyle(layer) {
  const r = (path, max) => ({type: "raster", tileSize: 256, maxzoom: max, tiles: [ESRI + path + "/MapServer/tile/{z}/{y}/{x}"],
    attribution: "Esri, Maxar, Earthstar Geographics"});
  const sources = {sat: r("World_Imagery", 19)}, layers = [
    {id: "bg", type: "background", paint: {"background-color": "#0b0f12"}},
    {id: "sat", type: "raster", source: "sat"}];
  if (layer === "hybrid") {
    sources.ref1 = r("Reference/World_Transportation", 17);
    sources.ref2 = r("Reference/World_Boundaries_and_Places", 17);
    layers.push({id: "ref1", type: "raster", source: "ref1"}, {id: "ref2", type: "raster", source: "ref2"});
  }
  return {version: 8, glyphs: location.origin + "/fonts/{fontstack}/{range}.pbf", sources, layers};
}
function makeStyle(hasTiles, night, layer) {
  if (layer === "sat" || layer === "hybrid") return rasterStyle(layer);
  const C = night ? {
    bg: "#1a2127", water: "#10263a", wood: "#1c2d26", grass: "#1f2f29", farm: "#222c28", res: "#222a31",
    ind: "#262b30", park: "#1f3a2c", bld: "#2a323a", txt: "#d4dde2", halo: "#1a2127", bnd: "#7c8c97",
    mw: "#c27a47", mwc: "#6b3d1f", tr: "#b9884f", trc: "#5f4524", pr: "#a8935a", prc: "#54482a",
    se: "#8f8a60", sec: "#47452d", te: "#4c565e", tec: "#2b3238", mi: "#3f4950", rail: "#6d7a83", path: "#6d7a83"
  } : {
    bg: "#f2efe9", water: "#a8d3e8", wood: "#d3e6c3", grass: "#e1ecd0", farm: "#f0ead8", res: "#ebe6dc",
    ind: "#e6e0e6", park: "#cfe8c4", bld: "#ddd6cc", txt: "#2c3237", halo: "#ffffff", bnd: "#8a7a9a",
    mw: "#f09a6a", mwc: "#c46a3a", tr: "#f7b985", trc: "#d08a4f", pr: "#fbd68e", prc: "#d9aa5b",
    se: "#fff3a6", sec: "#cfc067", te: "#ffffff", tec: "#c9c4bb", mi: "#ffffff", rail: "#8d8d8d", path: "#a58f6a"
  };
  const src = "omt";
  const w = (...stops) => ["interpolate", ["exponential", 1.5], ["zoom"], ...stops];
  const cls = (map, dflt) => ["match", ["get", "class"], ...map, dflt];
  const layers = [{id: "bg", type: "background", paint: {"background-color": C.bg}}];
  if (hasTiles) {
    const L = (l) => layers.push(Object.assign({source: src}, l));
    L({id: "landcover", type: "fill", "source-layer": "landcover", paint: {
      "fill-color": cls(["wood", C.wood, "grass", C.grass, "farmland", C.farm, "wetland", C.grass], C.grass), "fill-opacity": 0.9}});
    L({id: "landuse", type: "fill", "source-layer": "landuse", paint: {
      "fill-color": cls(["residential", C.res, "industrial", C.ind, "commercial", C.ind, "retail", C.ind,
        "cemetery", C.park, "pitch", C.park, "playground", C.park, "stadium", C.park], C.res), "fill-opacity": 0.8}});
    L({id: "park", type: "fill", "source-layer": "park", paint: {"fill-color": C.park, "fill-opacity": 0.7}});
    L({id: "water", type: "fill", "source-layer": "water", paint: {"fill-color": C.water}});
    L({id: "waterway", type: "line", "source-layer": "waterway", paint: {"line-color": C.water, "line-width": w(8, 0.5, 14, 2)}});
    L({id: "building", type: "fill", "source-layer": "building", minzoom: 14.5, paint: {"fill-color": C.bld, "fill-opacity": 0.9}});
    L({id: "boundary", type: "line", "source-layer": "boundary", filter: ["<=", ["get", "admin_level"], 4],
      paint: {"line-color": C.bnd, "line-width": 1, "line-dasharray": [4, 3]}});
    const roadFilter = (names) => ["all", ["==", ["geometry-type"], "LineString"], ["in", ["get", "class"], ["literal", names]]];
    L({id: "rail", type: "line", "source-layer": "transportation", filter: roadFilter(["rail"]), minzoom: 9,
      paint: {"line-color": C.rail, "line-width": 1, "line-dasharray": [4, 3]}});
    L({id: "path", type: "line", "source-layer": "transportation", filter: roadFilter(["path", "track"]), minzoom: 13,
      paint: {"line-color": C.path, "line-width": 1, "line-dasharray": [2, 2]}});
    const road = (id, names, fill, casing, wz, minzoom) => {
      L({id: id + "-c", type: "line", "source-layer": "transportation", filter: roadFilter(names), minzoom,
        layout: {"line-cap": "round", "line-join": "round"},
        paint: {"line-color": casing, "line-width": w(...wz.map((v, i) => (i % 2 ? v + 1.6 : v)))}});
      L({id: id, type: "line", "source-layer": "transportation", filter: roadFilter(names), minzoom,
        layout: {"line-cap": "round", "line-join": "round"},
        paint: {"line-color": fill, "line-width": w(...wz)}});
    };
    road("minor", ["minor", "service"], C.mi, C.tec, [12, 0.6, 16, 5, 19, 14], 12);
    road("tertiary", ["tertiary"], C.te, C.tec, [10, 0.8, 14, 3, 18, 14], 10);
    road("secondary", ["secondary"], C.se, C.sec, [8, 0.8, 12, 3, 16, 8, 19, 16], 8);
    road("primary", ["primary"], C.pr, C.prc, [6, 0.8, 12, 3.5, 16, 9, 19, 18], 6);
    road("trunk", ["trunk"], C.tr, C.trc, [5, 1, 12, 4, 16, 10, 19, 20], 5);
    road("motorway", ["motorway"], C.mw, C.mwc, [5, 1.2, 12, 4.5, 16, 11, 19, 22], 5);
    L({id: "road-name", type: "symbol", "source-layer": "transportation_name", minzoom: 12,
      layout: {"symbol-placement": "line", "text-field": ["coalesce", ["get", "name"], ["get", "ref"]],
        "text-font": ["Noto Sans Regular"], "text-size": 11},
      paint: {"text-color": C.txt, "text-halo-color": C.halo, "text-halo-width": 1.5}});
    const place = (id, classes, size, font, minzoom, maxzoom) => L({id, type: "symbol", "source-layer": "place",
      filter: ["in", ["get", "class"], ["literal", classes]], minzoom, maxzoom,
      layout: {"text-field": ["get", "name"], "text-font": [font], "text-size": size, "text-max-width": 8},
      paint: {"text-color": C.txt, "text-halo-color": C.halo, "text-halo-width": 1.6}});
    place("place-village", ["village", "hamlet", "suburb", "neighbourhood"], 11, "Noto Sans Regular", 11, 24);
    place("place-town", ["town"], 14, "Noto Sans Bold", 8, 24);
    place("place-city", ["city"], 17, "Noto Sans Bold", 4, 24);
  }
  const style = {version: 8, glyphs: location.origin + "/fonts/{fontstack}/{range}.pbf", sources: {}, layers};
  if (hasTiles) style.sources[src] = {type: "vector", minzoom: 0, maxzoom: 14,
    tiles: [location.origin + "/tiles/{z}/{x}/{y}.pbf"]};
  return style;
}
