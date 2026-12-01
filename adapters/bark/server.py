"""Standalone HTTP receiver; no weather-provider dependencies."""
import hmac
import json
import os
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def accept(db, event, now, push, critical=False):
    eid = event["event_id"]
    if event["schema_version"] != 1 or not isinstance(eid, str) or not eid:
        raise ValueError("invalid event")
    expiry = datetime.fromisoformat(event["expires_at"])
    levels = {"info": "passive", "notice": "active", "urgent": "timeSensitive",
              "critical": "critical" if critical else "timeSensitive"}
    payload = dict(id=eid, group="weather-"+event["location_id"], level=levels[event["severity"]],
                   title=event["title"], body=event["body"])
    if expiry <= now or db.execute("SELECT 1 FROM sent WHERE id=?", (eid,)).fetchone():
        return 204
    response = push(payload)
    if response.get("code") != 200:
        return 503 if response.get("code") in (429,500,502,503,504) else 422
    with db:
        db.execute("INSERT INTO sent VALUES(?,?)", (eid, int(expiry.timestamp())))
        db.execute("DELETE FROM sent WHERE expires<?", (int(now.timestamp()),))
    return 204


def main():
    db = sqlite3.connect("/data/bark.sqlite")
    db.execute("CREATE TABLE IF NOT EXISTS sent(id TEXT PRIMARY KEY, expires INTEGER)")
    token = Path("/run/secrets/webhook_token").read_text().strip()
    key = Path("/run/secrets/bark_device_key").read_text().strip()
    if not token or not key:
        raise ValueError("missing Bark credentials")

    def push(payload):
        req = Request(os.getenv("BARK_PUSH_URL", "https://api.day.app/push"),
                      data=json.dumps(dict(device_key=key, **payload)).encode(),
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=10) as r:
            return json.load(r)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != "/events":
                return self.send_error(404)
            if not hmac.compare_digest(self.headers.get("Authorization",""), "Bearer "+token):
                return self.send_error(401)
            try:
                length = int(self.headers.get("Content-Length","0"))
                if not 0 < length <= 65536:
                    return self.send_error(413)
                event = json.loads(self.rfile.read(length))
                code = accept(db, event, datetime.now(timezone.utc), push,
                              os.getenv("BARK_ALLOW_CRITICAL") == "1")
            except HTTPError as e:
                code = 503 if e.code == 429 or e.code >= 500 else 422
            except (KeyError, TypeError, ValueError):
                code = 400
            except OSError:
                code = 503
            self.send_response(code)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    HTTPServer(("0.0.0.0",8080), Handler).serve_forever()


if __name__ == "__main__":
    main()
