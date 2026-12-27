"""Постоянный справочник мест Truck Nav."""
from __future__ import annotations
import json, os, threading, time, uuid
from pathlib import Path

_lock = threading.Lock()

def _load(path: str) -> list[dict]:
    p=Path(path)
    if not p.is_file(): return []
    try:
        data=json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data,list): return data
    except ValueError:
        pass
    # повреждённый файл не затираем: откладываем копию, чтобы список можно было восстановить
    os.replace(p, p.with_name(f"{p.name}.broken-{int(time.time())}"))
    return []

def _save(path: str, items: list[dict]) -> None:
    p=Path(path); p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    tmp.write_text(json.dumps(items,ensure_ascii=False,indent=2),encoding="utf-8")
    os.replace(tmp,p)

def clean(item: dict) -> dict:
    name=str(item.get("name") or "").strip()[:100]
    lat=float(item["lat"]); lon=float(item["lon"])
    if not name or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Укажите название и корректные координаты места.")
    return {"id":str(item.get("id") or uuid.uuid4().hex)[:40],"name":name,
            "lat":round(lat,6),"lon":round(lon,6),
            "created":int(item.get("created") or time.time()*1000),
            "updated":int(time.time()*1000)}

def list_places(path: str) -> list[dict]:
    with _lock: return sorted(_load(path),key=lambda x:x.get("name","").casefold())

def upsert(path: str, item: dict) -> dict:
    value=clean(item)
    with _lock:
        items=_load(path); found=False
        for i,old in enumerate(items):
            if old.get("id")==value["id"]:
                value["created"]=old.get("created",value["created"]); items[i]=value; found=True; break
        if not found: items.append(value)
        _save(path,items)
    return value

def remove(path: str, place_id: str) -> bool:
    with _lock:
        items=_load(path); kept=[x for x in items if x.get("id")!=place_id]
        if len(kept)==len(items): return False
        _save(path,kept); return True
