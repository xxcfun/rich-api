import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend import diagnostics as diag, jobs, operations
from backend.main import app


class DiagnosticTests(unittest.TestCase):
    def test_exact_tail_and_multiplicity(self):
        self.assertEqual(diag.differences(2, 1, 1).tolist(), [1, .5])
        self.assertIsNone(diag.compare([0]*59, 30, 16, 1))
        entries = [diag.compare([1]*30+[0]*30, 30, 16, 1),
                   diag.compare([0]*60, 30, 16, 1), dict(p=.01)]
        diag.adjust(entries)
        self.assertEqual([e['alert'] for e in entries], [True, False, False])
        self.assertAlmostEqual(entries[2]['adjusted'], .08)
        self.assertEqual(entries[0]['change'], -1)

    def test_tied_matches_are_disjoint(self):
        rows = [dict(issue=i, blueBall=1, blueBall2=2) for i in range(43)]
        result = diag.similar(rows, 'back', 12, 2, 10)
        self.assertEqual(result['reference'], [33, 42])
        self.assertEqual([r['first'] for r in result['matches']], [0, 10, 20])
        self.assertTrue(all(r['similarity']==1 for r in result['matches']))

    def test_agreement(self):
        picks = [dict(back=[1])]*14+[dict(back=[2])]
        data = diag.agreement(picks, 'back', 1)
        self.assertEqual((data['identical'], data['disjoint']), (91, 14))
        with self.assertRaises(ValueError):
            diag.agreement(picks[:-1], 'back', 1)

    def test_tracking_excludes_incompatible_features(self):
        study = dict(featureSet=dict(fingerprint='a'), test=['1','3'],
                     front=dict(study=dict(importance=[dict(feature='x', delta=-1)],
                                           ablation=dict(changes=[]))))
        old = dict(featureHash='a', cutoff='1',
                   front=dict(tracking=dict(values=[dict(feature='x', delta=2)])))
        result = diag.track(study, [old, dict(featureHash='b')], 'front')
        self.assertEqual(result['cutoffs'], ['1','3'])
        self.assertEqual(result['values'][0]['series'], [2,-1])
        self.assertEqual(result['values'][0]['positive'], 1)

    def test_snapshots_and_eligible_forward_only(self):
        rows = [dict(issue=str(i), redBalls=list(range(1,7)), blueBall=1)
                for i in range(100,300)]
        raw = b'archive'
        digest = operations.checksum(raw)
        names = [f'M{i:02}' for i in range(1,16)]
        zone = dict(expected=1, models=[dict(name=n, mean=1, adjusted=1, spread=0,
                                             hits=[1]*200) for n in names])
        report = dict(hash=digest, issues=[r['issue'] for r in rows], front=zone, back=zone)
        feature = dict(study=dict(importance=[], ablation=dict(changes=[])))
        study = dict(hash=digest, run='test', featureSet=dict(fingerprint='a'),
                     test=['100','299'], front=feature, back=feature)
        hits = dict.fromkeys(names, 0)
        records = [dict(target=str(i), outcome=dict(eligible=i!=239, front=hits, back=hits))
                   for i in range(239,301)]
        records.append(dict(target=None, outcome=None))
        audit = dict(report=report, forward=dict(records=records),
                     locked=[dict(name=n, front=list(range(1,7)), back=[1]) for n in names])
        with tempfile.TemporaryDirectory() as root, patch.object(jobs,'CACHE',Path(root)), \
                patch.object(diag.audit,'read',return_value=audit) as read, \
                patch.object(jobs,'report',return_value=study):
            for _ in range(2):
                diag.generate('ssq', lambda game: (raw, rows))
            read.assert_called_once()
            with self.assertLogs(level="ERROR"), self.assertRaises(ValueError):
                diag.generate('ssq', lambda game: (b'changed', rows))
            client = TestClient(app, base_url='http://127.0.0.1:8000')
            url = '/api/v1/ssq/diagnostics?cutoff='
            self.assertEqual(client.get(url+'298').status_code, 404)
            data = client.get(url+'299').json()
            self.assertEqual(data['cutoffs'], ['299'])
            self.assertEqual(data['report']['liveRange'], ['240','269','270','299'])
            self.assertEqual(diag.summary(data['report'])['alerts'], 0)
