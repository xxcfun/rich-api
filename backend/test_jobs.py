import datetime as dt
import unittest
import tempfile
from pathlib import Path
from threading import Event
from unittest.mock import patch

import numpy as np
from backend import jobs, train
from backend.main import archive


class JobTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        cache = patch.object(jobs, 'CACHE', Path(temp.name))
        cache.start()
        self.addCleanup(cache.stop)

    def test_dates(self):
        t = dt.datetime(2026,12,16,22,0,tzinfo=jobs.ZONE)
        self.assertEqual(jobs.next_check(t), t+dt.timedelta(minutes=30))
        self.assertEqual(jobs.next_check(t.replace(hour=23,minute=30)), t+dt.timedelta(hours=10))

    def test_feature_cutoff(self):
        a = np.zeros((50, 4))
        b = a.copy()
        b[40,0] = 1
        np.testing.assert_array_equal(train.features(a)[:11], train.features(b)[:11])
        self.assertEqual(train.features(b)[11,0,0], 1)

    @patch('backend.jobs.process')
    def test_startup(self, fit):
        stop = Event()
        seen = []
        def sync(game):
            seen.append(game)
        def process(game, archive, stop):
            if game == 'dlt':
                stop.set()
        fit.side_effect = process
        jobs.schedule(stop, sync, archive)
        self.assertEqual(seen, ['ssq','dlt'])
        self.assertEqual(fit.call_count, 2)

    @patch('backend.jobs.registry.settle', lambda *args: None)
    @patch('backend.jobs.subprocess.run')
    def test_skip_unchanged(self, run):
        with patch('backend.jobs.report',return_value=dict(hash=jobs.hashlib.sha256(b'old').hexdigest(),version=jobs.registry.VERSION)):
            jobs.train('ssq', lambda game: (b'old', []))
        run.assert_not_called()
