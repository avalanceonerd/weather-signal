import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript("""
      PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS decisions(point TEXT,day TEXT,data TEXT,PRIMARY KEY(point,day));
      CREATE TABLE IF NOT EXISTS feedback(point TEXT,day TEXT,wet INTEGER,PRIMARY KEY(point,day));
      CREATE TABLE IF NOT EXISTS feedback_history(point TEXT,day TEXT,wet INTEGER,changed INTEGER);
      CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,episode TEXT,expiry INTEGER,data TEXT);
      CREATE TABLE IF NOT EXISTS deliveries(event TEXT,channel TEXT,state TEXT,due INTEGER,
                                            PRIMARY KEY(event,channel));
    """)
    return db


def get(db, key, default=None):
    row = db.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db, key, value):
    db.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", (key, json.dumps(value)))


def stamp(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def emit(db, cfg, episode, version, kind, status, severity, title, body, sources, now, expiry):
    point = cfg["location"]["id"]
    episode = str(uuid5(NAMESPACE_URL, json.dumps([point, episode])))
    eid = str(uuid5(NAMESPACE_URL, json.dumps([episode, version])))
    data = dict(schema_version=1, event_id=eid, episode_id=episode, location_id=point,
                event_type=kind, status=status, severity=severity, title=title, body=body,
                valid_from=stamp(now), expires_at=stamp(expiry), sources=sources)
    inserted = db.execute("INSERT OR IGNORE INTO events VALUES(?,?,?,?)",
                          (eid, episode, expiry, json.dumps(data, ensure_ascii=False))).rowcount
    if inserted:
        db.execute("UPDATE deliveries SET state='superseded' WHERE state='pending' AND event IN "
                   "(SELECT id FROM events WHERE episode=? AND id!=?)", (episode, eid))
        if not cfg.get("dry_run", True):
            for channel in cfg.get("webhooks", []):
                db.execute("INSERT INTO deliveries VALUES(?,?,'pending',?)", (eid, channel["id"], now))
    return eid


def feedback(db, point, day, wet, now):
    old = db.execute("SELECT wet FROM feedback WHERE point=? AND day=?", (point, day)).fetchone()
    if old and old[0] == wet:
        return False
    with db:
        db.execute("INSERT OR REPLACE INTO feedback VALUES(?,?,?)", (point, day, wet))
        db.execute("INSERT INTO feedback_history VALUES(?,?,?,?)", (point, day, wet, now))
    return True
