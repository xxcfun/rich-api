from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient
from backend import jobs, registry, train
from backend.main import app


def sample(cutoff='26150', day='2026-12-30'):
    model = dict(name='M09', picks=[1, 2], scores=[1., .5, 0.])
    return dict(game='dlt', test=['26001', cutoff], created=day+'T23:00:00+08:00',
                front=dict(results=[model]), back=dict(results=[model]))


rows = [dict(issue='26150'),
        dict(issue='27001', date='2027-01-02', redBalls=[1, 3], blueBall=1, blueBall2=2),
        dict(issue='27002', date='2027-01-04', redBalls=[2, 3], blueBall=2, blueBall2=3)]


class RegistryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)

    def test_rolling_cutoff(self):
        pred = np.zeros((5, 400, 2))
        actual = np.zeros((400, 2))
        pred[0, 200] = 1
        weights = train.rolling_weights(pred, actual)
        self.assertEqual(weights.shape, (5, 201))
        np.testing.assert_allclose(weights.sum(axis=0), 1)
        self.assertAlmostEqual(weights[0, 0], .2)
        self.assertLess(weights[0, 1], .2)
        self.assertAlmostEqual(weights[0, 61], .2)

    def test_first_run_is_locked(self):
        first = registry.save(self.path, sample())
        other = sample()
        other['front']['results'][0]['picks'] = [2, 3]
        registry.save(self.path, other)
        registry.settle(self.path, 'dlt', rows)
        registry.settle(self.path, 'dlt', rows)
        data = registry.research(self.path, 'dlt')
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['total'], 2)
        self.assertFalse(data['runs'][0]['locked'])
        self.assertEqual(data['runs'][1]['target'], '27001')
        self.assertEqual(data['back'][0]['hits'], 2)
        self.assertAlmostEqual(data['back'][0]['brier'], .25/3)
        self.assertEqual(registry.get(self.path, 'dlt', first['run']), first)

    def test_exclude_late_never_reassign(self):
        registry.save(self.path, sample(day='2027-01-02'))
        registry.settle(self.path, 'dlt', rows)
        registry.settle(self.path, 'dlt', rows)
        data = registry.research(self.path, 'dlt')
        self.assertEqual(data['count'], 0)
        self.assertEqual(data['excluded'], 1)
        self.assertEqual(data['front'], [])
        self.assertEqual(data['runs'][0]['target'], '27001')

    def test_recent_window(self):
        for n in range(31):
            registry.save(self.path, sample(str(n)))
        draws = [dict(rows[2 if n>1 else 1], issue=str(n)) for n in range(32)]
        registry.settle(self.path,'dlt',draws)
        data = registry.research(self.path,'dlt',10,30)
        self.assertEqual(data['count'],31)
        self.assertEqual(len(data['runs']),1)
        self.assertGreater(data['back'][0]['recent'],data['back'][0]['brier'])

    def test_api_isolation(self):
        with patch.object(jobs, 'CACHE', self.path):
            registry.save(self.path, sample())
            client = TestClient(app, base_url='http://127.0.0.1')
            base = '/api/v1/'
            self.assertEqual(client.get(base+'dlt/research/1').json()['game'], 'dlt')
            self.assertEqual(client.get(base+'ssq/research/1').status_code,404)
            self.assertEqual(client.get(base+'dlt/research?limit=0').status_code,422)
            self.assertEqual(client.post(base+'dlt/train').status_code,403)
