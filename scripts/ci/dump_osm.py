"""Сохраняет то, что сопоставитель читает из карты OSM, чтобы разбирать ошибки без самой выгрузки (только для сборки на GitHub)."""
import gzip
import pickle
import sys

sys.path.insert(0, "official/matching")
import match_osm as mo  # noqa: E402

_, secs = mo.load_official()
wanted, cross = set(), set()
for s in secs:
    wanted.add(mo.rs.road_token(s["road"])[0])
    for key in ("from", "to"):
        cross.update(v for k, v in mo.rs.parse_anchor(s[key]) if k == "cross")
osm = mo.dg.read_all(sys.argv[1], wanted, cross)
del osm["all"]
with gzip.open(sys.argv[2], "wb", compresslevel=6) as f:
    pickle.dump({"osm": osm, "info": mo.extract_info(sys.argv[1])}, f, protocol=4)
