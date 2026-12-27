import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def get_settings() -> dict:
    return {
        "valhalla_url": os.getenv("VALHALLA_URL", "http://localhost:8002").rstrip("/"),
        "toll_ways_path": os.getenv("TOLL_WAYS_PATH", "data/toll_ways.json"),
        "toll_overrides_path": os.getenv("TOLL_OVERRIDES_PATH", "data/toll_overrides.json"),
        "toll_extra_path": os.getenv("TOLL_EXTRA_PATH", "data/toll_network.json"),
        "etoll_net_path": os.getenv("ETOLL_NET_PATH", str(BASE_DIR / "etoll_net.json.gz")),
        "restricted_ways_path": os.getenv("RESTRICTED_WAYS_PATH", "data/restricted_ways.json"),
        "map_path": os.getenv("MAP_PATH", "map/poland.mbtiles"),
        "tariffs_path": os.getenv("TARIFFS_PATH", str(BASE_DIR / "tariffs.yaml")),
        "saved_routes_path": os.getenv("SAVED_ROUTES_PATH", "saved/routes.json"),
        "restricted_geo_path": os.getenv("RESTRICTED_GEO_PATH", "data/restricted_geo.json"),
        "weigh_path": os.getenv("WEIGH_PATH", "data/weigh.json"),
        "corrections_path": os.getenv("CORRECTIONS_PATH", "saved/corrections.json"),
        "timeout": float(os.getenv("VALHALLA_TIMEOUT", "60")),
    }
