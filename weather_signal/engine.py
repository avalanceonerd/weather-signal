import json
import logging
from math import ceil
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from statistics import mean
from zoneinfo import ZoneInfo

from .providers import PROVIDERS
from .rules import consensus, update_rule, validated_weights
from .storage import emit, get, put


def daily(db, cfg, now, local):
    point = cfg["location"]["id"]
    today = local.date()
    target = today + timedelta(days=1)
    day = target.isoformat()
    if db.execute("SELECT 1 FROM decisions WHERE point=? AND day=?", (point, day)).fetchone():
        return
    samples, rain, wind, highs, lows = {}, [], [], [], []
    grouped = defaultdict(list)
    warming = []
    daily_rise = cfg.get("daily_warming_c", 6)
    for src in cfg["providers"]:
        if src["kind"] in ("qweather_alert", "qweather_minute"):
            continue
        ident, group = src["id"], src["group"]
        cached = get(db, f"cache/{point}/{ident}", {})
        fresh = 0 <= now - cached.get("received", -86400) <= src.get("max_age_seconds", 7200)
        days = cached.get("days", {}) if fresh else {}
        nxt, prev = days.get(day, {}), days.get(today.isoformat(), {})
        samples[ident] = {"group": group, "received": cached.get("received"), "values": nxt,
                          "baseline": prev, "fresh": fresh}
        vote = nxt.get("rain")
        rain.append((group, vote))
        if vote is not None:
            grouped[group].append(vote)
        gust = nxt.get("gust")
        wind.append((group, gust >= 17 if gust is not None else None))
        for key, votes in (("high", highs), ("low", lows)):
            a, b = prev.get(key), nxt.get(key)
            votes.append((group, a-b >= 6 if None not in (a, b) else None))
        current_high, next_high = prev.get("high"), nxt.get("high")
        warming.append((group, next_high-current_high >= daily_rise
                        if None not in (current_high, next_high) else None))
    history = db.execute("SELECT d.data,f.wet FROM decisions d JOIN feedback f USING(point,day) "
                         "WHERE point=? AND day>=? AND day<? ORDER BY day",
                         (point, (today-timedelta(days=90)).isoformat(), today.isoformat()))
    groups = sorted({g for g, _ in rain})
    weights = validated_weights([(json.loads(r[0])["group_votes"], bool(r[1])) for r in history], groups) if groups else {}
    results = {"rain": consensus(rain, weights), "gust": consensus(wind),
               "cool_high": consensus(highs), "cool_low": consensus(lows), "warm_high": consensus(warming)}
    record = dict(rule_version=2, daily_warming_c=daily_rise, at=now, samples=samples, results=results, weights=weights,
                  group_votes={g: mean(v) for g, v in grouped.items()})
    db.execute("INSERT INTO decisions VALUES(?,?,?)", (point, day, json.dumps(record)))
    labels = {"rain": "降雨", "gust": "强阵风", "cool_high": "最高温下降", "cool_low": "最低温下降"}
    labels["warm_high"] = "最高温明显上升"
    hits = [labels[k] for k, v in results.items() if v[0] == "notify"]
    if hits:
        emit(db, cfg, "tomorrow/"+day, day, "forecast.tomorrow", "new", "notice",
             f"{day} 天气变化", "多源预报：" + "、".join(hits),
             [s for s,v in samples.items() if v["values"]], now,
             int((local+timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()))


def process(db, cfg, source, sample, now):
    point, ident = cfg["location"]["id"], source["id"]
    if "batch" in sample:
        key = f"minute/{point}/{ident}"
        state = get(db, key, {})
        if sample["batch"] <= state.get("batch", 0):
            return
        consecutive = sample["batch"] - state.get("batch", 0) <= 1800
        signal = "soon" if sample["dry"] and sample["soon"] else "clear" if sample["dry"] else "wet"
        count = state["count"] + 1 if consecutive and state.get("signal") == signal else 1
        active = state.get("active", False)
        if signal == "soon" and count >= 2 and not active:
            emit(db, cfg, key+str(now), 1, "rain.soon", "new", "notice", "即将降雨",
                 "连续两批预报预计未来 30 分钟内起雨", [ident], now, now+1800)
            active = True
        if signal == "clear" and count >= 2:
            active = False
        put(db, key, dict(batch=sample["batch"], signal=signal, count=count, active=active))
        return
    if "alerts" in sample:
        prefix = f"alert/{point}/{ident}/"
        for a in sorted(sample["alerts"], key=lambda v: v["issuedTime"]):
            aid = a["id"]
            if get(db, prefix+aid):
                continue
            msg = a["messageType"]
            previous = msg.get("supersedes") or []
            episode = next((get(db, prefix+p) for p in previous if get(db, prefix+p)), aid)
            for p in previous:
                put(db, prefix+p, episode)
            put(db, prefix+aid, episode)
            expiry = int(datetime.fromisoformat(a["expireTime"]).timestamp()) if a.get("expireTime") else now+3600
            cancel = msg["code"] == "cancel"
            # A cancellation can refer to an end time already in the past.
            if cancel:
                expiry = int(datetime.fromisoformat(a["issuedTime"]).timestamp()) + 3600
            if expiry <= now:
                continue
            level = "info" if cancel else "urgent" if a.get("severity") in ("severe","extreme") else "notice"
            emit(db, cfg, prefix+episode, aid, "official.alert", msg["code"], level,
                 a.get("headline") or a["eventType"]["name"],
                 "\n".join(filter(None, [a.get("senderName"), a.get("severity"),
                             a.get("description") or a.get("headline") or aid, *sample.get("attributions", [])])),
                 [ident], now, expiry)
        return
    put(db, f"cache/{point}/{ident}", dict(received=now, **sample))
    if ident != cfg.get("trend_provider"):
        return
    apply_trends(db, cfg, sample, now, {k: [ident] for k in ("drop", "rise", "gust")})


def apply_trends(db, cfg, sample, now, sources):
    point = cfg["location"]["id"]
    for kind, field, units in (("cooling", "drop", "°C"), ("warming", "rise", "°C"), ("gust", "gust", "m/s")):
        key = f"rule/{point}/{kind}"
        old = get(db, key, {})
        state, change = update_rule(kind, sample.get(field), old, now, warming_c=cfg.get("warming_c", 8))
        if change:
            if change == "new":
                state["start"] = now
            urgent = kind == "gust" and state["level"] == 2
            title = {"gust": "阵风提醒", "cooling": "降温提醒", "warming": "快速升温提醒"}[kind]
            emit(db, cfg, key+str(state["start"]), state["level"], kind, change,
                 "urgent" if urgent else "notice", title, f"{title}：{sample[field]:.1f} {units}",
                 sources[field], now, now+(10800 if kind == "gust" else 21600))
        put(db, key, state)


def tick(db, cfg, now, registry=None):
    point = cfg["location"]
    local = datetime.fromtimestamp(now, ZoneInfo(point["timezone"]))
    registry = PROVIDERS if registry is None else registry
    assessment = local.hour == cfg.get("assessment_hour", 20)
    retry_waiting = False
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {}
        for src in cfg["providers"]:
            if src.get("daily_only") and not assessment:
                continue
            key = f"slot/{point['id']}/{src['id']}"
            slot = local.date().isoformat() if src.get("daily_only") else now//src.get("interval_seconds", 3600)
            if get(db, key) != slot:
                retry_key = key + "/retry"
                retry = get(db, retry_key, {})
                if retry.get("slot") == slot and now < retry["due"]:
                    retry_waiting = True
                    continue
                budget_key = f"usage/{src['id']}/{local:%Y-%m}"
                used = get(db, budget_key, 0)
                if used >= src.get("monthly_limit", 10**9):
                    continue
                with db:
                    put(db, budget_key, used+1)
                jobs[pool.submit(registry[src["kind"]], src, point, now)] = (src,key,slot)
        for future in as_completed(jobs):
            src,key,slot = jobs[future]
            try:
                sample = future.result()
                with db:
                    process(db, cfg, src, sample, now)
                    put(db, key, slot)
            except Exception as exc:
                logging.warning("provider=%s error=%s", src["id"], type(exc).__name__)
                with db:
                    retry = get(db, key+"/retry", {})
                    if src.get("daily_only") and retry.get("slot") != slot and local.minute < 45:
                        put(db, key+"/retry", {"due": now+900, "slot": slot})
                        retry_waiting = True
                    else:
                        put(db, key, slot)
    with db:
        if not cfg.get("trend_provider") and get(db, "trend-hour/"+point["id"]) != now//3600:
            fields, sources = {}, {}
            for field in ("rise", "drop", "gust"):
                by_group = defaultdict(list)
                sources[field] = []
                for src in cfg["providers"]:
                    cached = get(db, f"cache/{point['id']}/{src['id']}", {})
                    if cached.get(field) is not None and cached["received"]//3600 == now//3600:
                        by_group[src["group"]].append(cached[field])
                        sources[field].append(src["id"])
                values = sorted((mean(v) for v in by_group.values()), reverse=True)
                if len(values) >= 2:
                    fields[field] = values[ceil(2*len(values)/3)-1]
            apply_trends(db, cfg, fields, now, sources)
            put(db, "trend-hour/"+point["id"], now//3600)
        if assessment and not retry_waiting:
            daily(db, cfg, now, local)
        if get(db, "cleanup") != local.date().isoformat():
            cutoff = (local.date()-timedelta(days=365)).isoformat()
            for table in ("feedback_history", "feedback", "decisions"):
                db.execute(f"DELETE FROM {table} WHERE day < ?", (cutoff,))
            db.execute("DELETE FROM deliveries WHERE event IN (SELECT id FROM events WHERE expiry<?)", (now-30*86400,))
            db.execute("DELETE FROM events WHERE expiry<?", (now-30*86400,))
            put(db, "cleanup", local.date().isoformat())
