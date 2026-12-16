import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient
from backend import audit, jobs, registry, validation
from backend.main import app


class StatisticsTests(unittest.TestCase):
    def test_exact_distribution(self):
        np.testing.assert_allclose(validation.null_tail(4,2,1), [1,5/6,1/6])
        np.testing.assert_allclose(validation.null_tail(2,1,2), [1,.75,.25])

    def test_holm_sorted_back_to_original(self):
        np.testing.assert_allclose(validation.holm([.04,.01,.011,.8]), [.08,.04,.04,.8])
        np.testing.assert_allclose(validation.holm([.5,.5,.5]), [1,1,1])

    def test_block_resampling(self):
        a = validation.bootstrap(200,np.random.default_rng(54))
        b = validation.bootstrap(200,np.random.default_rng(54))
        np.testing.assert_array_equal(a,b)
        self.assertEqual(a.shape,(5000,200))
        self.assertTrue(((np.diff(a.reshape(-1,10),axis=1)%200)==1).all())

    def test_calibration_edges(self):
        truth = np.array([[0,1,0,1]])
        result = validation.calibration(truth,np.array([[0.,.5,.5,1.]]))
        self.assertEqual(result['ece'],0)
        self.assertEqual(result['brier'],.125)
        self.assertEqual([row['lo'] for row in result['bins']],[0,50,99])
        with self.assertRaises(ValueError):
            validation.calibration(truth,truth+1)

    def test_fixed_hits(self):
        sample = validation.bootstrap(200,np.random.default_rng(1))
        stat = validation.summarize('model',np.ones(200,dtype=int),
                                    validation.null_tail(16,1,200),sample,1/16)
        self.assertEqual(stat['interval'],[1,1])
        self.assertEqual(stat['spread'],0)
        self.assertEqual(stat['quarters'],[1]*4)


class JointTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = patch.object(jobs,'CACHE',Path(temp.name))
        root.start()
        self.addCleanup(root.stop)
        def zone(picks):
            return dict(results=[dict(name=f'M{i:02}',picks=picks) for i in range(9,16)])
        registry.save(jobs.CACHE,dict(game='dlt',test=['24001','24150'],hash='h',created='2024-12-30',
                                     front=zone([1,2,3,4,5]),back=zone([1,2])))
        self.report = dict(hash='h',nextClassic=[dict(name=f'M{i:02}',front=[1,2,3,4,5],back=[1,2])
                                                  for i in range(1,9)])
        self.rows=[dict(issue='24150'),dict(issue='25001',date='2025-01-01',
                                           redBalls=[1,3,6,7,8],blueBall=1,blueBall2=2),
                   dict(issue='25002',date='2025-01-03',redBalls=[1,2,3,4,5],blueBall=3,blueBall2=4)]

    def test_joint_lock_and_recheck(self):
        with audit.database() as db:
            audit.register(db,'dlt','24150',self.report,'2024-12-31')
            self.report['nextClassic'][0]['back']=[3,4]
            audit.register(db,'dlt','24150',self.report,'2025-01-01')
            audit.settle(db,'dlt',self.rows)
            audit.settle(db,'dlt',self.rows)
            f=audit.prospective(db,'dlt')
            self.assertEqual(f['count'],1)
            self.assertEqual(f['records'][0]['target'],'25001')
            self.assertEqual(len(f['front']),15)
            self.assertTrue(all(x['mean']==2 for x in f['front']+f['back']))
            self.assertEqual(audit.prospective(db,'ssq')['count'],0)

    def test_excluded_day(self):
        with audit.database() as db:
            audit.register(db,'dlt','24150',self.report,'2025-01-01')
            audit.settle(db,'dlt',self.rows)
            f=audit.prospective(db,'dlt')
            self.assertEqual((f['count'],f['excluded'],f['pending']),(0,1,0))
            self.assertEqual(f['front'],[])

    def test_digest_mismatch(self):
        self.report['hash']='other'
        with audit.database() as db,self.assertRaises(ValueError):
            audit.register(db,'dlt','24150',self.report,'2024-12-31')

    def test_archive_lookup(self):
        with audit.database() as db:
            for key in ('24001','24002'):
                db.execute('INSERT INTO audits VALUES(?,?,?,?,?)',('dlt',key,audit.PROTOCOL,
                            'h',json.dumps({'id':key})))
        client=TestClient(app,base_url='http://127.0.0.1')
        url='/api/v1/dlt/validation'
        self.assertEqual(client.get(url).json()['report']['id'],'24002')
        self.assertEqual(client.get(url+'?cutoff=24001').json()['report']['id'],'24001')
        self.assertEqual(client.get(url+'?cutoff=24000').status_code,404)
