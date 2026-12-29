"""Постоянный справочник мест Truck Nav."""
from __future__ import annotations
import colorsys, hashlib, json, math, os, random, re, threading, time, uuid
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
            "folder":str(item.get("folder") or "")[:40],"note":str(item.get("note") or "").strip()[:500],
            "lat":round(lat,6),"lon":round(lon,6),
            "created":int(item.get("created") or time.time()*1000),
            "updated":int(time.time()*1000)}

def _now() -> int:
    return int(time.time()*1000)

def _alive(items: list[dict]) -> list[dict]:
    return [x for x in items if not x.get("deleted")]

SAME_M = 15   # ближе этого — то же самое место, второй раз не записываем

def _twin(items: list[dict], value: dict) -> dict | None:
    """Уже сохранённое место в той же точке (кроме самого себя)."""
    k = math.cos(math.radians(value["lat"]))
    for x in _alive(items):
        if x.get("id") != value["id"] and math.hypot((x["lat"] - value["lat"]) * 111320,
                                                     (x["lon"] - value["lon"]) * 111320 * k) < SAME_M:
            return x
    return None

def list_places(path: str) -> list[dict]:
    with _lock: return sorted(_alive(_load(path)),key=lambda x:x.get("name","").casefold())

def upsert(path: str, item: dict) -> dict:
    value=clean(item)
    with _lock:
        items=_load(path); found=False
        # новое место в уже занятой точке не записываем; править свои старые можно
        if not any(x.get("id")==value["id"] for x in _alive(items)):
            twin=_twin(items,value)
            if twin: raise ValueError(f"Здесь уже есть место «{twin['name']}».")
        for i,old in enumerate(items):
            if old.get("id")==value["id"]:
                value["created"]=old.get("created",value["created"]); items[i]=value; found=True; break
        if not found: items.append(value)
        _save(path,items)
    return value

def remove(path: str, place_id: str) -> bool:
    with _lock:
        items=_load(path); found=[x for x in _alive(items) if x.get("id")==place_id]
        if not found: return False
        for x in found: x.update(deleted=True,updated=_now())
        _save(path,items); return True


# ---- папки («вкладки») мест ----
# только яркие и заметно разные цвета: без белого, серого и бледных
COLORS = ["#e6194b", "#2e9e3f", "#2f5be7", "#f57c00", "#8e24aa", "#00a3b4",
          "#ff4fc3", "#e0b000", "#8d5524", "#86c400"]

def _folders_path(path: str) -> str:
    return str(Path(path).with_name("folders.json"))

def _color(used: set[str]) -> str:
    free = [c for c in COLORS if c not in used]
    if free: return random.choice(free)
    r, g, b = colorsys.hls_to_rgb(random.random(), 0.45, 0.85)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))

def _folder(folders: list[dict], name: str) -> dict:
    """Папка с таким названием; если её нет, создаётся с новым цветом (folders меняется)."""
    for f in _alive(folders):
        if f["name"].casefold() == name.casefold(): return f
    f = {"id": uuid.uuid4().hex[:12], "name": name, "color": _color({x["color"] for x in _alive(folders)}), "updated": _now()}
    folders.append(f)
    return f

def list_folders(path: str) -> list[dict]:
    with _lock: return _alive(_load(_folders_path(path)))

def upsert_folder(path: str, item: dict) -> dict:
    name = str(item.get("name") or "").strip()[:40]
    if not name: raise ValueError("Укажите название папки.")
    color = str(item.get("color") or "")
    with _lock:
        folders = _load(_folders_path(path))
        if any(f["name"].casefold() == name.casefold() and f["id"] != item.get("id") for f in _alive(folders)):
            raise ValueError("Папка с таким названием уже есть.")
        old = next((f for f in _alive(folders) if f["id"] == item.get("id")), None)
        if old is None:
            old = _folder(folders, name)
        old["name"] = name
        old["updated"] = _now()
        if item.get("recolor"):
            old["color"] = _color({f["color"] for f in _alive(folders)})
        elif re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            old["color"] = color
        _save(_folders_path(path), folders)
    return old

def remove_folder(path: str, folder_id: str) -> bool:
    """Удаляет папку; сами места остаются (без папки)."""
    with _lock:
        folders = _load(_folders_path(path)); found = [f for f in _alive(folders) if f["id"] == folder_id]
        if not found: return False
        for f in found: f.update(deleted=True, updated=_now())
        items = _load(path)
        for x in _alive(items):
            if x.get("folder") == folder_id: x.update(folder="", updated=_now())
        _save(path, items); _save(_folders_path(path), folders)
    return True

def import_points(path: str, rows: list) -> dict:
    """Точки из файла: слой становится папкой. Повторный импорт не дублирует и не затирает ваши правки."""
    added = skipped = bad = twins = 0
    with _lock:
        folders = _load(_folders_path(path)); items = _load(path); have = {x.get("id") for x in _alive(items)}
        for row in rows:
            try:
                layer = str(row.get("layer") or "Импорт").strip()[:40] or "Импорт"
                note = " ".join(re.sub(r"<[^>]*>", " ", str(row.get("description") or "")).split())
                key = "%s|%s|%.6f|%.6f" % (row.get("layer"), row.get("name"), float(row["lat"]), float(row["lon"]))
                value = clean({"id": "imp" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:20],
                               "name": row.get("name"), "lat": row.get("lat"), "lon": row.get("lon"),
                               "note": "" if note == re.sub(r"^\d+\s+", "", str(row.get("name")).strip()) else note})
            except (AttributeError, KeyError, TypeError, ValueError):
                bad += 1; continue
            if value["id"] in have:
                skipped += 1; continue
            if _twin(items, value):
                twins += 1; continue
            value["folder"] = _folder(folders, layer[:1].upper() + layer[1:])["id"]
            items = [x for x in items if x.get("id") != value["id"]]   # удалённую раньше возвращаем
            items.append(value); have.add(value["id"]); added += 1
        if added:
            _save(_folders_path(path), folders); _save(path, items)
    return {"added": added, "skipped": skipped, "bad": bad, "twins": twins}

# ---- обмен с телефоном ----
def _newer(stored: list[dict], incoming: list, check) -> list[dict]:
    """Объединяет по id: побеждает запись с более поздним updated; непригодные записи пропускаются."""
    merged = {x.get("id"): x for x in stored}
    for raw in incoming:
        try:
            value = check(raw)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        old = merged.get(value["id"])
        if old is None or value["updated"] > old.get("updated", 0):
            merged[value["id"]] = value
    return list(merged.values())

def _synced_place(raw: dict) -> dict:
    if not raw.get("id"): raise ValueError("id")
    value = clean(raw)
    value.update(updated=int(raw.get("updated") or 0), deleted=bool(raw.get("deleted")))
    return value

def _synced_folder(raw: dict) -> dict:
    fid = str(raw.get("id") or "")[:40]; name = str(raw.get("name") or "").strip()[:40]
    color = str(raw.get("color") or "")
    if not fid or not name or not re.fullmatch(r"#[0-9a-fA-F]{6}", color): raise ValueError("folder")
    return {"id": fid, "name": name, "color": color, "updated": int(raw.get("updated") or 0),
            "deleted": bool(raw.get("deleted"))}

def sync(path: str, places_in: list, folders_in: list) -> dict:
    with _lock:
        stored = _load(path)
        known = {x.get("id") for x in stored}
        items = _newer(stored, places_in, _synced_place)
        # новое с телефона в занятой точке: помечаем удалённым, чтобы телефон тоже убрал повтор
        kept = [x for x in items if x.get("id") in known]
        for x in items:
            if x.get("id") in known: continue
            if not x.get("deleted") and _twin(kept, x):
                x.update(deleted=True, updated=x["updated"] + 1)
            kept.append(x)
        items = kept
        folders = _newer(_load(_folders_path(path)), folders_in, _synced_folder)
        _save(path, items); _save(_folders_path(path), folders)
    return {"places": items, "folders": folders}
