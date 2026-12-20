import json
import subprocess
import sys

import pytest

from extract_toll_ways import classify_way


@pytest.mark.parametrize("tags,kw,expected", [
    ({"highway": "motorway", "toll:hgv": "yes", "toll": "no", "highway:class:pl": "A"}, {}, "AS"),
    ({"highway": "trunk", "highway:class:pl": "S", "toll": "yes"}, {}, "AS"),
    ({"highway": "primary", "toll:hgv": "yes", "highway:class:pl": "GP"}, {}, "GPG"),
    ({"highway": "primary", "toll:hgv": "no", "toll": "yes"}, {}, None),
    ({"highway": "residential", "toll": "yes"}, {}, None),
    ({"highway": "motorway_link", "toll:hgv": "yes"}, {}, None),
    ({"highway": "motorway_link", "toll:hgv": "yes"}, {"include_links": True}, "AS"),
    ({"highway": "motorway"}, {}, None),
    ({"highway": "motorway"}, {"assume_motorways": True}, "AS"),
    ({"highway": "motorway", "toll:hgv": "no"}, {"assume_motorways": True}, None),
])
def test_classify_way(tags, kw, expected):
    assert classify_way(tags, **kw) == expected


def test_extract_from_osm_xml(tmp_path):
    pytest.importorskip("osmium")
    osm = tmp_path / "t.osm"
    osm.write_text("""<?xml version='1.0' encoding='UTF-8'?>
<osm version="0.6" generator="test">
  <node id="1" lat="52.0" lon="17.0"/><node id="2" lat="52.1" lon="17.1"/>
  <way id="100"><nd ref="1"/><nd ref="2"/>
    <tag k="highway" v="motorway"/><tag k="toll:hgv" v="yes"/></way>
  <way id="200"><nd ref="1"/><nd ref="2"/>
    <tag k="highway" v="primary"/><tag k="toll:hgv" v="yes"/><tag k="highway:class:pl" v="GP"/></way>
  <way id="300"><nd ref="1"/><nd ref="2"/><tag k="highway" v="residential"/></way>
</osm>""", encoding="utf-8")
    out = tmp_path / "o.json"
    subprocess.run([sys.executable, "scripts/extract_toll_ways.py", str(osm), str(out)],
                   check=True)
    assert json.loads(out.read_text())["ways"] == {"100": "AS", "200": "GPG"}
