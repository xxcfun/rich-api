import unittest
from unittest.mock import patch

import numpy as np

from backend import features as lab, train
from backend.main import archive


class FeatureTests(unittest.TestCase):
    def test_schema_and_baseline_alignment(self):
        y = np.random.default_rng(17).integers(0, 2, size=(309, 4)).astype(np.float32)
        result = lab.matrix(y)
        self.assertEqual(result.shape, (110, 4, 26))
        self.assertEqual(len(set(lab.NAMES)), 26)
        legacy = train.features(np.vstack([y, np.zeros_like(y[:1])]))
        np.testing.assert_array_equal(result[:, :, :6], legacy[170:])
        np.testing.assert_allclose(result[-1, :, 10], y[-200:].mean(0))

    def test_future_and_expired_data(self):
        y = np.random.default_rng(5).integers(0, 2, (402, 3)).astype(np.float32)
        original = lab.matrix(y)
        changed = y.copy()
        changed[296:] = 1-changed[296:]
        np.testing.assert_array_equal(original[:97], lab.matrix(changed)[:97])
        y[:100] = 0
        np.testing.assert_array_equal(original[100:], lab.matrix(y)[100:])

    def test_completed_gaps(self):
        y = np.zeros((200, 1))
        y[[3, 4, 9]] = 1
        values = lab.matrix(y)[0, 0]
        np.testing.assert_allclose(values[11:15] * 199, [2, 4, 2, 2], rtol=1e-6)
        self.assertEqual(values[4], 1)

    def test_alternating_transitions(self):
        y = np.eye(2)[np.arange(200) % 2]
        values = lab.matrix(y)[0]
        np.testing.assert_allclose(values[:, 18:20], -1)
        np.testing.assert_array_equal(values[:, 20:22], [[1, 1], [0, 0]])
        np.testing.assert_allclose(values[:, 22:24], 1, atol=.0001)
        np.testing.assert_allclose(values[:, 24:], 0)

    def test_constants(self):
        for value in (0, 1):
            x = lab.matrix(np.full((205, 2), value, dtype=float))
            self.assertTrue(np.isfinite(x).all())
            np.testing.assert_array_equal(x[:, :, 18:20], 0)
            np.testing.assert_array_equal(x[:, :, 22:24], 0)
        self.assertEqual(lab.correlations(np.zeros((16, 26))), [])

    def test_ablation_refits(self):
        seen = []

        class Dummy:
            def __init__(self, **kwargs):
                pass

            def fit(self, x, labels):
                seen.append(x.shape)
                self_check.assertEqual(len(labels), 200)

            def predict_proba(self, x):
                self_check.assertEqual(len(x), 400)
                return np.full((len(x), 2), .5)

        self_check = self
        with patch('sklearn.linear_model.LogisticRegression', Dummy):
            result = lab.ablate(np.zeros((300, 2, 26)), np.zeros((300, 2)))
        self.assertEqual(seen, [(200, 26)] + [(200, 26-len(group)) for group in lab.GROUPS.values()]
                         + [(200, 6)])
        self.assertTrue(all(c['delta'] == 0 for c in result['changes']))

    def test_holdout_exclusion(self):
        rows = archive('ssq')[1][:700]
        calls = []

        def evaluate(windows, labels, k, names, production=False):
            calls.append((len(labels), len(names), production))
            return dict(results=[], importance=[])

        with patch.object(train, 'evaluate', evaluate), patch.object(lab, 'ablate') as ablation, \
                patch.object(lab, 'correlations', return_value=[]) as correlations:
            train.zone(rows, 16, 1, False, study=True)
        self.assertEqual(calls, [(670, 6, True), (500, 6, False), (500, 26, False)])
        self.assertEqual(correlations.call_args.args[0].shape, (100*16, 26))
        x, labels = ablation.call_args.args
        self.assertEqual(x.shape, (300, 16, 26))
        self.assertEqual(labels.shape, (300, 16))
        self.assertEqual(labels[-1].argmax()+1, rows[-201]['blueBall'])
