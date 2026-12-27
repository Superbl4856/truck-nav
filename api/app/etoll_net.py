"""Сеть платных дорог e-TOLL (api/app/etoll_net.json.gz, собирается scripts/build_etoll_net.py из siatka_drog.json).

Участок маршрута платный, если он идёт вдоль линии этой сети: не дальше 15 м и в пределах 30 градусов по направлению.
"""
from __future__ import annotations

import gzip
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

NET_PATH = Path(__file__).resolve().parent / "etoll_net.json.gz"
NEAR_M, ANGLE_DEG, STEP_M, SHARE, CELL = 15.0, 30.0, 25.0, 0.6, 0.005
M_LAT = 111320.0
K_LON = M_LAT * math.cos(math.radians(52.0))


def _xy(p):  # [lat, lon] -> метры (для Польши достаточно одной широты масштаба)
    return p[1] * K_LON, p[0] * M_LAT


def _heading(a, b) -> float:  # направление без учёта стороны движения, 0..180
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180


class TollNet:
    def __init__(self, data: dict):
        self.lines = data["lines"]
        self.grid: dict = defaultdict(list)
        for i, line in enumerate(self.lines):
            for p, q in zip(line["p"], line["p"][1:]):
                a, b = _xy(p), _xy(q)
                seg = (a, b, _heading(a, b), i)
                for x in range(int(min(p[0], q[0]) / CELL), int(max(p[0], q[0]) / CELL) + 1):
                    for y in range(int(min(p[1], q[1]) / CELL), int(max(p[1], q[1]) / CELL) + 1):
                        self.grid[(x, y)].append(seg)

    @classmethod
    def load(cls, path: Path = NET_PATH) -> "TollNet":
        return cls(json.loads(gzip.decompress(Path(path).read_bytes())))

    def nearest(self, point, heading: float) -> int | None:
        """Номер линии рядом с точкой [lat, lon], идущей в том же направлении."""
        px, py = _xy(point)
        cx, cy = int(point[0] / CELL), int(point[1] / CELL)
        best, found = NEAR_M, None
        for x in (cx - 1, cx, cx + 1):
            for y in (cy - 1, cy, cy + 1):
                for (ax, ay), (bx, by), h, i in self.grid.get((x, y), ()):
                    diff = abs(h - heading)
                    if min(diff, 180 - diff) > ANGLE_DEG:
                        continue
                    dx, dy = bx - ax, by - ay
                    n = dx * dx + dy * dy
                    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / n)) if n else 0.0
                    d = math.hypot(px - ax - t * dx, py - ay - t * dy)
                    if d <= best:
                        best, found = d, i
        return found

    def match(self, coords: list) -> dict | None:
        """Ребро маршрута (точки [lat, lon]) -> линия сети, по которой оно идёт, или None."""
        samples = []
        for p, q in zip(coords, coords[1:]):
            a, b = _xy(p), _xy(q)
            d = math.dist(a, b)
            if d == 0:
                continue
            n, h = max(1, math.ceil(d / STEP_M)), _heading(a, b)
            samples += [((p[0] + (q[0] - p[0]) * (k + 0.5) / n, p[1] + (q[1] - p[1]) * (k + 0.5) / n), h, d / n)
                        for k in range(n)]
        total = sum(w for _, _, w in samples)
        hits: Counter = Counter()
        for point, h, w in samples:
            i = self.nearest(point, h)
            if i is not None:
                hits[i] += w
        if not total or sum(hits.values()) < SHARE * total:
            return None
        return self.lines[hits.most_common(1)[0][0]]

    def map_sections(self) -> list[dict]:
        """Участки для показа на карте: по одному на участок ITD, линии без названия по одной."""
        out: dict = {}
        for k, line in enumerate(self.lines):
            key = line.get("id") or f"line-{k}"
            item = out.setdefault(key, {"id": key, "cat": line.get("kind") or ("G" if line["c"] == "GPG" else "S"),
                                        "road": line.get("road"), "name": line.get("name"), "m": line.get("m"),
                                        "sure": line.get("sure", False), "lines": []})
            item["lines"].append(line["p"])
        return list(out.values())
