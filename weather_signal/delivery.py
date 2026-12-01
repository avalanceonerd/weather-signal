import json
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError

from .providers import request


def retry_delay(value, now):
    try:
        return max(60, int(value))
    except (TypeError, ValueError):
        try:
            return max(60, int(parsedate_to_datetime(value).timestamp()) - now)
        except (TypeError, ValueError, OverflowError):
            return 900


def deliver(db, cfg, now, send=request):
    if cfg.get("dry_run", True):
        return
    endpoints = {c["id"]: c for c in cfg.get("webhooks", [])}
    rows = db.execute("SELECT d.event,d.channel,e.expiry,e.data FROM deliveries d JOIN events e "
                      "ON e.id=d.event WHERE state='pending' AND due<=? ORDER BY due LIMIT 100", (now,)).fetchall()
    for row in rows:
        channel = endpoints.get(row["channel"])
        delay = 900
        if row["expiry"] <= now:
            state = "expired"
        elif channel is None:
            state = "disabled"
        else:
            try:
                headers = {}
                if channel.get("token_file"):
                    headers["Authorization"] = "Bearer " + Path(channel["token_file"]).read_text().strip()
                send(channel["url"], json.loads(row["data"]), headers)
                state = "sent"
            except HTTPError as e:
                state = "pending" if e.code in (408,429) or e.code >= 500 else "failed"
                delay = retry_delay(e.headers.get("Retry-After"), now)
            except OSError:
                state = "pending"
        with db:
            db.execute("UPDATE deliveries SET state=?,due=? WHERE event=? AND channel=?",
                       (state, now+delay, row["event"], row["channel"]))
