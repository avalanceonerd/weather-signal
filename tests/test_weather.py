import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

from adapters.bark.server import accept
from weather_signal.__main__ import config
from weather_signal.delivery import deliver
from weather_signal.engine import process, tick
from weather_signal.providers import normalize_hourly, qweather
from weather_signal.rules import consensus, fit, update_rule, validated_weights
from weather_signal.storage import connect, emit, feedback

NOW = int(datetime(2030,1,1,20,tzinfo=timezone.utc).timestamp())
DAY = "2030-01-02"


class Rules(unittest.TestCase):
    def test_warming_threshold_and_recovery(self):
        self.assertIsNone(update_rule("warming", 7.9, {}, NOW)[1])
        state, change = update_rule("warming", 8, {}, NOW)
        self.assertEqual(change, "new")
        self.assertEqual(update_rule("warming", None, state, NOW+3600), (state, None))
        state, _ = update_rule("warming", 4, state, NOW+3600)
        self.assertEqual(state["level"], 1)
        state, _ = update_rule("warming", 3.9, state, NOW+7200)
        self.assertIsNone(update_rule("warming", 10, state, NOW+10800)[1])
        self.assertEqual(update_rule("warming", 10, state, NOW+21600, warming_c=10)[1], "new")
    def test_quiet_disagreement(self):
        self.assertEqual(consensus([("a",1),("b",0),("c",0)])[0],"quiet")

    def test_shared_upstream_and_missing(self):
        self.assertEqual(consensus([("a",1),("a",1),("b",None)]),("insufficient",None))

    def test_boundary_and_learned_weights(self):
        votes = [("a",1),("b",1),("c",0)]
        self.assertEqual(consensus(votes)[0],"notify")
        self.assertEqual(consensus(votes,{"c":2})[0],"quiet")

    def test_cooling_rearm_and_cooldown(self):
        s, e = update_rule("cooling",6,{},NOW)
        self.assertEqual(e,"new")
        s,_ = update_rule("cooling",3.9,s,NOW+60)
        self.assertIsNone(update_rule("cooling",8,s,NOW+120)[1])
        self.assertEqual(update_rule("cooling",6,s,NOW+21600)[1],"new")

    def test_gust_upgrade_and_rearm(self):
        s,e = update_rule("gust",17,{},NOW)
        s,e = update_rule("gust",24,s,NOW+60)
        self.assertEqual(e,"upgrade")
        self.assertEqual(update_rule("gust",None,s,NOW), (s,None))
        for _ in range(2):
            s,_ = update_rule("gust",13,s,NOW)
        self.assertEqual(update_rule("gust",24,s,NOW)[1],"new")

    def test_learning_requires_both_classes(self):
        rows = [({"a":True,"b":False},True)]*40
        self.assertFalse(fit(rows,["a","b"]))
        rows += [({"a":False,"b":True},False)]*8
        weights = fit(rows,["a","b"])
        self.assertGreater(weights["a"], weights["b"])
        self.assertEqual(validated_weights(rows,["a","b"]), {})


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name)/"state.sqlite")
        self.db = connect(self.path)
        self.addCleanup(lambda: self.db.close())
        self.cfg = config("examples/core.toml")

    def test_tick_persists_decision_across_restart(self):
        adapter = Mock(return_value={"days":{DAY:{"rain":True}}, "gust":24})
        tick(self.db,self.cfg,NOW,{"open_meteo":adapter,"met_norway":adapter})
        self.db.close()
        self.db = connect(self.path)
        tick(self.db,self.cfg,NOW+20,{"open_meteo":adapter,"met_norway":adapter})
        self.assertEqual(adapter.call_count,3)
        records = self.db.execute("SELECT data FROM decisions").fetchall()
        self.assertEqual(len(records),1)
        self.assertEqual(json.loads(records[0][0])["results"]["rain"][0],"notify")
        self.assertEqual(self.db.execute("SELECT count(*) FROM events").fetchone()[0],2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM deliveries").fetchone()[0],0)

    def test_short_and_daily_warming(self):
        sample = {"rise": 8, "days": {"2030-01-01": {"high": 20}, DAY: {"high": 26}}}
        tick(self.db, self.cfg, NOW, dict.fromkeys(("open_meteo","met_norway"), Mock(return_value=sample)))
        events = [json.loads(row[0]) for row in self.db.execute("SELECT data FROM events")]
        self.assertEqual({e["event_type"] for e in events}, {"warming","forecast.tomorrow"})
        self.assertIn("最高温明显上升", next(e["body"] for e in events if e["event_type"]=="forecast.tomorrow"))

    def test_failed_source_quiet_and_auditable(self):
        def fetch(src,*_):
            if src["id"] != "gfs":
                raise TimeoutError()
            return {"days":{DAY:{"rain":True}}}
        tick(self.db,self.cfg,NOW,{"open_meteo":fetch,"met_norway":fetch})
        record = json.loads(self.db.execute("SELECT data FROM decisions").fetchone()[0])
        self.assertEqual(record["results"]["rain"][0],"insufficient")
        self.assertFalse(record["samples"]["icon"]["fresh"])

    def test_observation_correction(self):
        self.assertTrue(feedback(self.db,"demo",DAY,True,NOW))
        self.assertFalse(feedback(self.db,"demo",DAY,True,NOW))
        self.assertTrue(feedback(self.db,"demo",DAY,False,NOW+1))
        self.assertEqual(self.db.execute("SELECT count(*) FROM feedback_history").fetchone()[0],2)

    def output(self):
        self.cfg.update(dry_run=False,webhooks=[{"id":"a","url":"a"},{"id":"b","url":"b"}])
        return emit(self.db,self.cfg,"episode",1,"gust","new","notice","wind","wind",["demo"],NOW,NOW+3600)

    def test_independent_delivery_and_retry_after(self):
        self.output()
        def sender(url,*_):
            if url == "a":
                raise HTTPError(url,429,"retry",{"Retry-After":"120"},None)
        deliver(self.db,self.cfg,NOW,sender)
        got = self.db.execute("SELECT state,due FROM deliveries ORDER BY channel").fetchall()
        self.assertEqual(tuple(got[0]),("pending",NOW+120))
        self.assertEqual(got[1][0],"sent")
        send = Mock()
        deliver(self.db,self.cfg,NOW+120,send)
        self.assertEqual(send.call_count,1)
        self.assertEqual(send.call_args.args[0],"a")

    def test_expiry_suppresses_retries(self):
        self.output()
        send = Mock()
        deliver(self.db,self.cfg,NOW+3600,send)
        send.assert_not_called()

    def test_alert_cancel_supersedes_outbox(self):
        self.cfg.update(dry_run=False,webhooks=[{"id":"test"}])
        src = {"id":"official"}
        alert = dict(id="a",issuedTime="2030-01-01T20:00:00Z",senderName="Example",
                     eventType={"name":"wind"},messageType={"code":"alert"})
        process(self.db,self.cfg,src,{"alerts":[alert]},NOW)
        process(self.db,self.cfg,src,{"alerts":[]},NOW+30)
        updated = dict(alert,id="b",messageType={"code":"cancel","supersedes":["a"]})
        for _ in range(2):
            process(self.db,self.cfg,src,{"alerts":[updated]},NOW+60)
        states = sorted(x[0] for x in self.db.execute("SELECT state FROM deliveries"))
        self.assertEqual(states,["pending","superseded"])


class Providers(unittest.TestCase):
    def test_rise_uses_peak_within_six_hours(self):
        data = {"current":{"time":NOW,"temperature_2m":12}, "hourly":{
            "time":[NOW+i*3600 for i in range(8)], "temperature_2m":[12,13,16,20,18,16,15,30],
            "weather_code":[0]*8, "wind_gusts_10m":[2]*8}}
        self.assertEqual(normalize_hourly(data,NOW,ZoneInfo("UTC"))["rise"],8)
        data["hourly"]["temperature_2m"][3] = None
        self.assertIsNone(normalize_hourly(data,NOW,ZoneInfo("UTC"))["rise"])
    def test_missing_hour_is_unknown(self):
        data = {"current":{"time":NOW,"temperature_2m":21},"hourly":{
            "time":[NOW,NOW+3600],"temperature_2m":[21,15],"weather_code":[0,0],"wind_gusts_10m":[4,5]}}
        result = normalize_hourly(data,NOW,ZoneInfo("UTC"))
        self.assertIsNone(result["drop"])
        self.assertIsNone(result["days"][DAY]["rain"])

    def test_qweather_coordinates_and_normalization(self):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d)/"key"
            key.write_text("fixture")
            src = {"key_file":str(key),"host":"example.invalid","kind":"qweather_daily"}
            point = {"longitude":10,"latitude":20}
            response = {"code":"200","updateTime":"2030-01-01T19:00Z","daily":[
                dict(fxDate=DAY,iconDay="100",iconNight="305",tempMax="20",tempMin="10")]}
            with patch("weather_signal.providers.request",return_value=json.dumps(response)) as mock:
                self.assertTrue(qweather(src,point,NOW)["days"][DAY]["rain"])
                self.assertIn("10.00%2C20.00",mock.call_args.args[0])


class Bark(unittest.TestCase):
    def test_receiver_validates_downstream_and_deduplicates(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE sent(id TEXT PRIMARY KEY,expires INTEGER)")
        event = json.loads(Path("examples/event.v1.json").read_text(encoding="utf8"))
        event["severity"] = "critical"
        push = Mock(side_effect=[{"code":500},{"code":200}])
        now = datetime.fromtimestamp(NOW,timezone.utc)
        self.assertEqual(accept(db,event,now,push),503)
        self.assertEqual(accept(db,event,now,push),204)
        self.assertEqual(accept(db,event,now,push),204)
        self.assertEqual(push.call_count,2)
        self.assertEqual(push.call_args.args[0]["level"],"timeSensitive")
