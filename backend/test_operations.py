import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
from zipfile import ZipFile

import numpy as np
from backend import jobs, operations, registry, train
from backend.main import archive


class OperationsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_recover_interrupted(self):
        with operations.log_db(self.folder) as db:
            db.execute("INSERT INTO events(game,task,state) VALUES('ssq','官方同步','运行中')")
        operations.recover(self.folder)
        event = operations.history(self.folder, 'ssq', 1)[0]
        self.assertEqual(event['state'], '中断')
        self.assertIsNotNone(event['finished'])

    def test_backup_restore(self):
        run = registry.save(self.folder, dict(game='ssq', test=['1','2'], created='2026-12-16'))
        name = operations.snapshot(self.folder, jobs.ROOT)
        path = self.folder / 'backups' / name
        with ZipFile(path) as bundle:
            dest = self.folder / 'restore'
            bundle.extract('research.sqlite3', dest)
            self.assertEqual(registry.get(dest, 'ssq'), run)
            self.assertEqual(bundle.read('dlt.csv'), archive('dlt')[0])
        original = path.read_bytes()
        with patch('backend.operations.verify', side_effect=ValueError):
            with self.assertRaises(ValueError):
                operations.snapshot(self.folder, jobs.ROOT)
        self.assertEqual(original, path.read_bytes())

    def test_retry(self):
        action = Mock(side_effect=[ValueError(), ValueError(), 'ok'])
        stop = Mock()
        stop.wait.return_value = False
        with self.assertLogs(level='ERROR'):
            self.assertEqual(jobs.retry(stop, action, (15, 60)), 'ok')
        self.assertEqual([args[0][0] for args in stop.wait.call_args_list], [15, 60])

    def test_independent_steps(self):
        with patch.object(jobs,'train',side_effect=ValueError), patch.object(jobs,'audit_game') as audit, \
                patch.object(jobs,'diagnose') as diagnose, patch.object(jobs,'publish') as publish, patch.object(jobs,'backup') as backup, \
                patch.object(jobs,'forward') as forward, self.assertLogs(level='ERROR'):
            stop = Mock()
            stop.wait.return_value = stop.is_set.return_value = False
            jobs.process('dlt', archive, stop)
            diagnose.assert_called_once_with('dlt', archive)
            publish.assert_called_once_with('dlt', archive)
            audit.assert_called_once_with('dlt', archive)
            backup.assert_called_once()
            forward.assert_called_once_with('dlt')

    def test_tie_order(self):
        values = np.array([.1, .3, .3, .3])
        np.testing.assert_array_equal(train.top(values, 2), [1, 2])
        np.testing.assert_array_equal(train.top(values[None], 2)[0], [1, 2])

    def test_dual_fit_isolation(self):
        sizes = []
        class Model:
            def fit(self, x, y):
                sizes.append(len(y))
                self.p = len(y) / 10000
                return self

            def predict_proba(self, x):
                return np.tile([1-self.p, self.p], (len(x), 1))

        rows = archive('ssq')[1][:530]
        with patch.object(train, 'learners', return_value=[('test','param',Model())]), \
                patch('sklearn.base.clone', side_effect=lambda m: Model()):
            result = train.zone(rows, 16, 1, False)
        self.assertEqual(sizes, [100*16, 500*16])
        for model in result['results']:
            self.assertAlmostEqual(model['brier'], ((1-.16)**2+15*.16**2)/16)
            self.assertAlmostEqual(model['scores'][0], .8)
