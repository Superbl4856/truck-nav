import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import diagnose_toll_sections as dg  # noqa: E402
from test_sections import _osm  # noqa: E402


def _run(tmp_path, sections, osm_text=None):
    osm = tmp_path / "t.osm"; osm.write_text(osm_text or _osm(), "utf-8")
    secs = tmp_path / "s.json"; secs.write_text(json.dumps({"sections": sections}), "utf-8")
    out = tmp_path / "out"
    assert dg.main([str(osm), str(secs), str(out)]) == 0
    return out


def test_diagnostics_report_files_and_verdicts(tmp_path):
    out = _run(tmp_path, [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740},
        {"road": "S99", "from": "Węzeł Beta", "to": "Węzeł Gamma", "m": 5000},
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 9000},
    ])
    txt = (out / "toll_diagnostics.txt").read_text("utf-8")
    csv_text = (out / "toll_diagnostics_sections.csv").read_text("utf-8-sig")
    assert "НЕТ НАЗВАНИЯ" in txt and "Gamma" in txt
    rows = [r.split(";") for r in csv_text.strip().splitlines()[1:]]
    verdicts = [r[12] for r in rows]
    assert verdicts[0] == "ОК" and verdicts[1] == "НЕТ НАЗВАНИЯ" and verdicts[2] == "СОМНИТЕЛЬНО"
    assert (out / "toll_diagnostics_junctions.csv").exists()


def test_diagnostics_does_not_accept_half_length(tmp_path):
    out = _run(tmp_path, [{"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 5480}])  # найдено ~2740 = 50%
    rows = (out / "toll_diagnostics_sections.csv").read_text("utf-8-sig").strip().splitlines()[1:]
    assert rows[0].split(";")[12] == "СОМНИТЕЛЬНО"


def test_gap_is_reported_with_distance(tmp_path):
    text = _osm().replace('<way id="100"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/>',
                          '<way id="100"><nd ref="1"/><nd ref="2"/><nd ref="3"/>')
    text = text.replace('<way id="101"><nd ref="4"/><nd ref="5"/><nd ref="6"/><nd ref="7"/>',
                        '<way id="101"><nd ref="5"/><nd ref="6"/><nd ref="7"/>')
    # встречная проезжая часть тоже разорвана, чтобы пути в обе стороны не было
    text = text.replace('<way id="200"><nd ref="14"/><nd ref="13"/>', '<way id="200"><nd ref="13"/>')
    out = _run(tmp_path, [{"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740}], text)
    txt = (out / "toll_diagnostics.txt").read_text("utf-8")
    assert "РАЗРЫВ" in txt and "разрыв" in txt
