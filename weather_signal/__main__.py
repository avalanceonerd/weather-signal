import argparse
import json
import logging
import math
import os
import time
import tomllib
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from .delivery import deliver
from .engine import tick
from .providers import PROVIDERS
from .storage import connect, feedback


def config(path):
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    point = cfg["location"]
    for name, minimum, default in (("warming_c", 4, 8), ("daily_warming_c", 0, 6)):
        threshold = cfg.get(name, default)
        if type(threshold) not in (int, float) or not math.isfinite(threshold) or threshold <= minimum:
            raise ValueError(f"{name} must be a finite number above {minimum}")
    ZoneInfo(point["timezone"])
    if not point["id"] or not (-90 <= point["latitude"] <= 90 and -180 <= point["longitude"] <= 180):
        raise ValueError("invalid location")
    if not 0 <= cfg.get("assessment_hour", 20) <= 23:
        raise ValueError("invalid assessment_hour")
    ids = set()
    for src in cfg["providers"]:
        if src["kind"] not in PROVIDERS or src["id"] in ids or not src["group"]:
            raise ValueError("invalid or duplicate provider")
        if src.get("interval_seconds", 3600) < 60:
            raise ValueError("interval_seconds must be at least 60")
        if src["kind"] == "open_meteo" and not src.get("model"):
            raise ValueError("Open-Meteo requires model")
        if src["kind"].startswith("qweather") and not (src.get("host") and src.get("key_file")):
            raise ValueError("QWeather requires host and key_file")
        ids.add(src["id"])
    if cfg.get("trend_provider") and cfg["trend_provider"] not in ids:
        raise ValueError("unknown trend provider")
    hooks = cfg.get("webhooks", [])
    if len({h["id"] for h in hooks}) != len(hooks):
        raise ValueError("duplicate webhook id")
    return cfg


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="/config/core.toml")
    parser.add_argument("--db", default="/data/weather.sqlite")
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("run", "once", "check"):
        sub.add_parser(cmd)
    sub.add_parser("inspect").add_argument("day", type=date.fromisoformat)
    obs = sub.add_parser("feedback")
    obs.add_argument("day", type=date.fromisoformat)
    obs.add_argument("observation", choices=["rain", "dry-all-day"])
    args = parser.parse_args()
    cfg = config(args.config)
    if args.command == "check":
        print("configuration valid")
        return
    db = connect(args.db)
    point = cfg["location"]["id"]
    if args.command == "feedback":
        changed = feedback(db, point, str(args.day), args.observation == "rain", int(time.time()))
        print(json.dumps(dict(location_id=point, day=str(args.day), changed=changed)))
    elif args.command == "inspect":
        row = db.execute("SELECT data FROM decisions WHERE point=? AND day=?", (point,str(args.day))).fetchone()
        print(row[0] if row else "null")
    else:
        from contextlib import ExitStack
        with ExitStack() as stack:
            lock = stack.enter_context(open(args.db+".lock", "a+b"))
            if os.name == "posix":
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            while True:
                now = int(time.time())
                tick(db, cfg, now)
                deliver(db, cfg, int(time.time()))
                if args.command == "once":
                    break
                Path(args.db+".heartbeat").touch()
                time.sleep(30)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
