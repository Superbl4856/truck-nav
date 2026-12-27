import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import extract_private as ep  # noqa: E402


def test_only_private_toll_roads_are_extracted(tmp_path):
    ways = {1: {"highway": "motorway", "toll": "yes", "operator": "Gdańsk Transport Company"},
            2: {"highway": "motorway", "toll": "yes", "operator": "GDDKiA"},
            3: {"highway": "motorway", "toll": "yes", "toll:hgv": "no", "operator": "Stalexport"},
            4: {"highway": "motorway", "toll:hgv": "yes", "operator": "Autostrada Wielkopolska"}}
    xml = '<?xml version="1.0"?><osm version="0.6">' + "".join(
        f'<way id="{i}">' + "".join(f'<tag k="{k}" v="{v}"/>' for k, v in t.items()) + "</way>" for i, t in ways.items()) + "</osm>"
    pbf, out = tmp_path / "t.osm", tmp_path / "n.json"
    pbf.write_text(xml, "utf-8")
    assert ep.main([str(pbf), str(out)]) == 0
    assert set(json.loads(out.read_text("utf-8"))["private"]) == {"1", "4"}
