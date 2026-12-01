import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from weather_signal.engine import process, tick
from weather_signal.providers import caiyun, qweather
from weather_signal.storage import connect
from test_weather import NOW, DAY


class Inputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.key = Path(tmp.name)/"fixture"
        self.key.write_text("fixture")
        self.db = connect(Path(tmp.name)/"db")
        self.addCleanup(self.db.close)
        self.cfg = {"location":{"id":"demo","timezone":"UTC"},"providers":[]}

    def test_caiyun_date_join(self):
        src = dict(key_file=str(self.key),latitude=0,longitude=0)
        data = {"status":"ok","server_time":NOW,"result":{"daily":{
            "temperature":[{"date":DAY,"min":4,"max":20}],
            "skycon":[{"date":DAY,"value":"LIGHT_RAIN"}]}}}
        with patch("weather_signal.providers.request",return_value=json.dumps(data)):
            self.assertEqual(caiyun(src,{},NOW)["days"][DAY],dict(rain=True,high=20,low=4,gust=None))

    def test_minute_batch_dedup(self):
        src = {"id":"short"}
        def add(batch):
            process(self.db,self.cfg,src,dict(batch=batch,soon=True,dry=True),batch)
        add(NOW)
        add(NOW)
        self.assertEqual(self.db.execute("SELECT count(*) FROM events").fetchone()[0],0)
        add(NOW+900)
        add(NOW+1800)
        self.assertEqual(self.db.execute("SELECT count(*) FROM events").fetchone()[0],1)

    def test_secondary_daily_retry_and_budget(self):
        src = {"kind":"fake","id":"x","group":"x","daily_only":True,"monthly_limit":2}
        self.cfg["providers"] = [src]
        fetch = Mock(side_effect=[TimeoutError(), {"days":{DAY:{"rain":True}}}])
        for dt in (0,60,900,930):
            tick(self.db,self.cfg,NOW+dt,{"fake":fetch})
        self.assertEqual(fetch.call_count,2)
        log = json.loads(self.db.execute("SELECT data FROM decisions").fetchone()[0])
        self.assertEqual(log["samples"]["x"]["received"],NOW+900)
        tick(self.db,self.cfg,NOW+86400,{"fake":fetch})
        self.assertEqual(fetch.call_count,2)

    def test_expired_official_alert(self):
        alert = dict(id="expired",issuedTime="2030-01-01T15:00Z",expireTime="2030-01-01T19:00Z",
                     messageType={"code":"alert"})
        process(self.db,self.cfg,{"id":"official"},{"alerts":[alert]},NOW)
        self.assertEqual(self.db.execute("SELECT count(*) FROM events").fetchone()[0],0)
