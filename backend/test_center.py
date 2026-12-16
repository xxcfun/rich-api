import tempfile
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from backend import center, jobs, operations, registry, tuning
from backend.main import app


class CenterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        cache = patch.object(jobs, 'CACHE', Path(temp.name))
        cache.start()
        self.addCleanup(cache.stop)
        self.client = TestClient(app, base_url='http://127.0.0.1:8000', client=('127.0.0.1', 12345))
        self.url = '/api/v1/ssq/models'
        self.headers = {'X-Rising-Action':'models'}
        self.raw = b'header\nrow\n'

    def create(self, value):
        data = dict(game='ssq', test=['1','2'], output={'scores':value,'cutoff':'2'}, count=1,
                    hash=operations.checksum(self.raw), environment={'packages':{}}, featureHash='f')
        return center.store(data, b'local-model')

    def test_folds(self):
        self.assertEqual(tuning.splits(600), [(300,400),(400,500),(500,600)])
        with self.assertRaises(ValueError):
            tuning.splits(399)
        x = np.arange(600).reshape(-1,1,1)
        def fake_fit(model, block, labels):
            self.assertEqual(block[-1,0,0], len(labels)-1)
            return len(labels)
        def fake_predict(last, block):
            self.assertEqual(last, block[0,0,0])
            return block[:,:,0]
        with patch.object(tuning,'fit',fake_fit), patch.object(tuning,'predict',fake_predict):
            self.assertEqual(tuning.validate(None, x, x[:,:,0])['folds'], [0,0,0])

    def test_selection_excludes_holdout(self):
        rows = [dict(redBalls=[1], blueBall=1)]*800
        with patch.object(tuning,'select',side_effect=RuntimeError) as select:
            with self.assertRaises(RuntimeError):
                tuning.train_zone(rows,'back',2,1,'auto',lambda label: None)
            self.assertEqual(select.call_args.args[0].shape,(400,2,26))
            self.assertEqual(select.call_args.args[1].shape,(400,2))

    def test_grid(self):
        self.assertEqual(len(list(tuning.masks('auto'))), 9)
        self.assertEqual(list(tuning.masks('basic')), [('基础',list(range(6)))])
        with patch.object(tuning.train,'learners',return_value=[
              ('M','a','first'),('M','b','second')]), patch.object(tuning,'validate') as score:
            score.side_effect = [dict(mean=float(n)) for n in [9,8,7,6,5,4,3,2,1,7,2]]
            _, winner, _, best = tuning.select(np.zeros((600,2,26)),None,'auto',lambda label:None)
            self.assertEqual(winner['group'],'全部特征')
            self.assertEqual(best['M'][1],'second')

    def test_version_and_rollback(self):
        a, b = self.create(1), self.create(2)
        self.assertEqual(center.status('ssq')['active'],a)
        self.assertIsNone(center.detail('dlt',a))
        for key,value in [(b,2),(a,1)]:
            with patch.object(center,'worker',return_value={'scores':value,'cutoff':'2'}):
                center.activate('ssq',key,lambda g:(self.raw,[{'issue':'2'}]))
            self.assertEqual(center.status('ssq')['active'],key)
        self.assertEqual(registry.research(jobs.CACHE,'ssq')['total'],0)

    def test_tamper_rejected_before_loader(self):
        key = self.create(1)
        with center.library() as db:
            db.execute('UPDATE artifacts SET binary=? WHERE id=?',(b'changed',key))
        with self.assertRaises(center.Conflict):
            center.read_model('ssq',key)

    def test_failed_reload_preserves_active(self):
        a,b=self.create(1),self.create(2)
        with self.assertLogs(level='ERROR'), patch.object(center,'worker',return_value={}), \
                self.assertRaises(center.Conflict):
            center.activate('ssq',b,lambda g:(self.raw,[{'issue':'2'}]))
        self.assertEqual(center.status('ssq')['active'],a)
        self.assertFalse(jobs.training.locked())

    def test_guards(self):
        for action in ('/start','/cancel','/1/activate'):
            self.assertEqual(self.client.post(self.url+action).status_code,403)
            self.assertEqual(self.client.post(self.url+action,headers={
                **self.headers,'origin':'https://example.org'}).status_code,403)
        self.assertEqual(self.client.get(self.url+'/1000').status_code,404)
        self.assertEqual(self.client.post(self.url+'/start?strategy=x',headers=self.headers).status_code,422)
        self.assertEqual(self.client.post(self.url+'/cancel',headers=self.headers).status_code,409)
        with jobs.training:
            self.assertEqual(self.client.post(self.url+'/start',headers=self.headers).status_code,409)

    def test_cancel_before_save(self):
        with patch.dict(center.states,ssq={'status':'训练中'}), patch.dict(center.signals,ssq=Event()):
            jobs.training.acquire()
            def worker(*args):
                center.cancel('ssq')
                return None
            with patch.object(center,'worker',worker):
                center.build('ssq','auto',lambda g:(self.raw,[]),Event())
            self.assertEqual(center.status('ssq')['versions'],[])
            self.assertFalse(jobs.training.locked())
            self.assertEqual(operations.history(jobs.CACHE,'ssq',1)[0]['state'],'已取消')
