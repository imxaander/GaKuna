import csv
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import baseline


class BaselineTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.keys = {'node_'+str(n): n == 23 for n in [11,12,21,22,23]}
        self.node = SimpleNamespace(id='node_23',lock=threading.Lock(),connected=True,
            temperature=31.5,temperature_last_epoch=time.time(),humidity=50,
            humidity_last_epoch=time.time()-10,route_thermal=38,route_thermal_last_epoch=time.time())
        self.r = baseline.Recorder(directory.name, lambda:[self.node],self.keys,lambda:True)
        self.addCleanup(self.r.stop)
        app = Flask(__name__)
        baseline.register(app,self.r)
        self.client = app.test_client()

    def post(self,action,**values):
        return self.client.post('/api/baseline',json=dict(action=action,**values),
                                headers={'X-GaKuna-Baseline':'1'})

    def test_session(self):
        self.assertEqual(self.post('start', label='morning').status_code,200)
        for _ in range(100):
            if self.r.count: break
            time.sleep(.01)
        self.assertEqual(self.r.count,1)
        self.assertEqual(self.post('start', label='duplicate').status_code,400)
        self.assertEqual(self.post('pair',node='node_23',value=31).json['error_c'],.5)
        self.assertEqual(self.post('pair',node='node_11',value=31).status_code,400)
        name = self.post('stop').json['files'][0]
        with self.client.get('/api/baseline/'+name) as response:
            rows=list(csv.DictReader(response.data.decode().splitlines()))
        self.assertEqual(len(rows),6)
        self.assertEqual(rows[0]['connection'],'offline')
        self.assertEqual(rows[0]['surface_status'],'not_installed')
        self.assertEqual(rows[4]['humidity_status'],'stale')
        self.assertEqual(rows[4]['humidity_pct'],'')
        self.assertEqual(rows[4]['surface_max_c'],'38')
        self.assertEqual(rows[5]['kind'],'reference')
        self.assertEqual(rows[5]['slot'],'')

    def test_local_only(self):
        for path in ('/api/baseline','/api/baseline/example.csv'):
            self.assertEqual(self.client.get(path,environ_base={'REMOTE_ADDR':'192.168.1.5'}).status_code,403)
        self.assertEqual(self.client.post('/api/baseline',json={'action':'stop'}).status_code,400)
        self.assertEqual(self.post('start',label='../other').status_code,400)

    def test_optional_humidity_pair(self):
        self.r.start('humidity')
        self.assertEqual(self.post('pair',node='node_23',value=31,rh=55).status_code,400)
        self.node.humidity_last_epoch = time.time()
        self.assertEqual(self.post('pair',node='node_23',value=31,rh=101).status_code,400)
        self.assertEqual(self.post('pair',node='node_23',value=31,rh=53).json,
                         dict(error_c=.5,humidity_error_pp=-3))

    def test_full_clock_without_sleep(self):
        now = [0]
        def advance(seconds):
            now[0] += seconds
        with patch.object(threading.Thread,'start'), patch.object(baseline.time,'monotonic',lambda:now[0]):
            self.r.start('full')
            path = self.r.active
            with patch.object(self.r.cancel,'wait',advance):
                self.r._run(self.r.cancel)
        self.assertIsNone(self.r.active)
        with path.open() as stream:
            rows=list(csv.DictReader(stream))
        self.assertEqual(len(rows),1800)
        self.assertEqual(rows[-1]['slot'],'359')
