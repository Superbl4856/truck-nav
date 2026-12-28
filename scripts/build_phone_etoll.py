#!/usr/bin/env python3
"""Линии участков e-TOLL для приложения на телефоне (слой «Дороги e-TOLL»).
Берёт ту же сеть, по которой считается стоимость. Запускается при сборке APK."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
from app.etoll_net import TollNet  # noqa: E402

OUT = ROOT / "android/app/src/main/assets/www/etoll.json"


def main() -> None:
    sections = TollNet.load(str(ROOT / "api/app/etoll_net.json.gz")).map_sections()
    if not sections:
        raise SystemExit("Сеть e-TOLL пуста: проверьте api/app/etoll_net.json.gz")
    data = [{"cat": s["cat"], "lines": s["lines"]} for s in sections]
    OUT.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    print(f"{OUT.name}: участков {len(data)}, {OUT.stat().st_size // 1024} КБ")


if __name__ == "__main__":
    main()
