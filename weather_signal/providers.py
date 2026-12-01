"""Provider adapters return normalized samples or raise on incomplete responses."""
import gzip
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


def request(url, payload=None, headers=None):
    body = None if payload is None else json.dumps(payload).encode()
    req = Request(url, data=body, headers={"Content-Type": "application/json",
                  "Accept-Encoding": "gzip", **(headers or {})})
    with urlopen(req, timeout=12) as resp:
        data = resp.read(4_000_001)
        if len(data) > 4_000_000:
            raise ValueError("response too large")
        if resp.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
        return data


def open_meteo(source, point, now):
    params = {"latitude": point["latitude"], "longitude": point["longitude"],
              "hourly": "temperature_2m,wind_gusts_10m,weather_code",
              "current": "temperature_2m", "wind_speed_unit": "ms",
              "timeformat": "unixtime", "forecast_days": 4, "models": source["model"]}
    data = json.loads(request("https://api.open-meteo.com/v1/forecast?" + urlencode(params)))
    return normalize_hourly(data, now, ZoneInfo(point["timezone"]))


def normalize_hourly(data, now, zone):
    hourly = data["hourly"]
    rows = dict(zip(hourly["time"], zip(hourly["temperature_2m"], hourly["wind_gusts_10m"],
                                        hourly["weather_code"], strict=True), strict=True))
    if not rows:
        raise ValueError("empty forecast")
    base = now // 3600 * 3600
    def window(column, start, count):
        values = [rows.get(start + i * 3600, (None, None, None))[column] for i in range(count)]
        return values if all(v is not None for v in values) else []
    today = datetime.fromtimestamp(now, zone).replace(hour=0, minute=0, second=0, microsecond=0)
    days = {}
    for day in (today, today + timedelta(days=1)):
        start = int(day.timestamp())
        # UTC sampling can fall on half-hour local boundaries.
        first = ((start + 3599) // 3600) * 3600
        end = int((day + timedelta(days=1)).timestamp())
        count = len(range(first, end, 3600))
        codes, temps, gusts = (window(i, first, count) for i in (2, 0, 1))
        wet = {51, 53, 55, 61, 63, 65, 80, 81, 82}
        dry = {0, 1, 2, 3, 45, 48}
        rain = True if any(c in wet for c in codes) else False if codes and all(c in dry for c in codes) else None
        days[day.date().isoformat()] = {"rain": rain, "low": min(temps, default=None),
            "high": max(temps, default=None), "gust": max(gusts, default=None)}
    temps, gusts = window(0, base + 3600, 6), window(1, base + 3600, 3)
    current = data["current"]
    temp = current["temperature_2m"] if abs(now - current["time"]) <= 3600 else None
    return {"days": days, "drop": temp - min(temps) if temps and temp is not None else None,
            "rise": max(temps) - temp if temps and temp is not None else None,
            "gust": max(gusts, default=None)}


def qweather(source, point, now):
    key = Path(source["key_file"]).read_text().strip()
    host = source["host"]
    headers = {"X-QW-Api-Key": key}
    coords = f"{point['longitude']:.2f},{point['latitude']:.2f}"
    if source["kind"] == "qweather_minute":
        path = "/v7/minutely/5m?" + urlencode({"location": coords})
        data = json.loads(request("https://" + host + path, headers=headers))
        batch = int(datetime.fromisoformat(data["updateTime"]).timestamp())
        if data["code"] != "200" or not -300 <= now - batch <= 1200:
            raise ValueError("invalid minute forecast")
        grid = sorted((int(datetime.fromisoformat(r["fxTime"]).timestamp()),
                       float(r["precip"]), r["type"]) for r in data["minutely"])
        bins = [r for r in grid if now-299 <= r[0] <= now+1800]
        if len(bins) < 6 or not bins or abs(bins[0][0]-now) > 300 or any(
                b[0]-a[0] != 300 for a,b in zip(bins,bins[1:])):
            raise ValueError("incomplete rain window")
        if any(r[1] > 0 and r[2] != "rain" for r in bins):
            raise ValueError("non-liquid precipitation")
        return {"batch": batch, "dry": bins[0][1] == 0, "soon": any(r[1] > 0 for r in bins[1:])}
    if source["kind"] == "qweather_alert":
        path = f"/weatheralert/v1/current/{point['latitude']:.2f}/{point['longitude']:.2f}"
        data = json.loads(request("https://" + host + path, headers=headers))
        return {"alerts": data["alerts"], "attributions": data.get("metadata", {}).get("attributions", [])}
    data = json.loads(request("https://" + host + "/v7/weather/3d?" + urlencode({"location": coords}), headers=headers))
    if data["code"] != "200":
        raise ValueError("provider rejected request")
    if abs(now - datetime.fromisoformat(data["updateTime"]).timestamp()) > 86400:
        raise ValueError("stale daily forecast")
    days = {}
    for d in data["daily"]:
        codes = {int(d["iconDay"]), int(d["iconNight"])}
        wet = set(range(300, 313)) | set(range(314, 319)) | {350, 351, 399}
        dry = set(range(100, 105)) | set(range(150, 154))
        days[d["fxDate"]] = {"rain": True if codes & wet else False if codes <= dry else None,
                              "high": float(d["tempMax"]), "low": float(d["tempMin"]), "gust": None}
    return {"days": days}


def caiyun(source, point, now):
    # v2 uses provider-specific coordinates. Make the operator supply the verified pair.
    token = Path(source["key_file"]).read_text().strip()
    coords = f"{source['longitude']},{source['latitude']}"
    url = f"https://api.caiyunapp.com/v2.6/{token}/{coords}/daily?dailysteps=2"
    data = json.loads(request(url))
    if data["status"] != "ok" or abs(now-data["server_time"]) > 7200:
        raise ValueError("invalid daily forecast")
    forecast = data["result"]["daily"]
    days = {}
    for r in forecast["temperature"]:
        day = r["date"][:10]
        days[day] = {"rain": None, "low": r["min"], "high": r["max"], "gust": None}
    for r in forecast["skycon"]:
        day = r["date"][:10]
        if day not in days:
            continue
        code = r["value"]
        if code in {"LIGHT_RAIN","MODERATE_RAIN","HEAVY_RAIN","STORM_RAIN"}:
            days[day]["rain"] = True
        elif code in {"CLEAR_DAY","CLEAR_NIGHT","PARTLY_CLOUDY_DAY","PARTLY_CLOUDY_NIGHT","CLOUDY"}:
            days[day]["rain"] = False
    return {"days": days}


def met_norway(source, point, now):
    url = "https://api.met.no/weatherapi/locationforecast/2.0/compact?" + urlencode(
        {"lat": round(point["latitude"], 4), "lon": round(point["longitude"], 4)})
    props = json.loads(request(url, headers={
        "User-Agent": "Weather-Signal/0.1 (https://github.com/avalanceonerd/weather-signal)"
    }))["properties"]
    updated = datetime.fromisoformat(props["meta"]["updated_at"]).timestamp()
    if not -300 <= now - updated <= 86400:
        raise ValueError("stale MET forecast")
    hourly = {k: [] for k in ("time", "temperature_2m", "wind_gusts_10m", "weather_code")}
    base = now // 3600 * 3600
    temp = None
    for row in props["timeseries"]:
        ts = int(datetime.fromisoformat(row["time"]).timestamp())
        parts = row["data"]
        instant = parts["instant"]["details"]
        symbol = parts.get("next_1_hours", {}).get("summary", {}).get("symbol_code", "").split("_")[0]
        code = 61 if "rain" in symbol else 0 if symbol in (
            "clearsky", "fair", "partlycloudy", "cloudy", "fog") else None
        hourly["time"].append(ts)
        hourly["temperature_2m"].append(instant.get("air_temperature"))
        hourly["wind_gusts_10m"].append(instant.get("wind_speed_of_gust"))
        hourly["weather_code"].append(code)
        if ts == base:
            temp = instant.get("air_temperature")
    return normalize_hourly({"hourly": hourly, "current": {"temperature_2m": temp, "time": base}},
                            now, ZoneInfo(point["timezone"]))


PROVIDERS = {"met_norway": met_norway, "open_meteo": open_meteo, "qweather_daily": qweather, "qweather_alert": qweather,
             "qweather_minute": qweather, "caiyun_daily": caiyun}
