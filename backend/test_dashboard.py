from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend import dashboard, jobs, operations
from backend.main import app, archive


class DashboardTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        cache = patch.object(jobs, 'CACHE', Path(root.name))
        cache.start()
        self.addCleanup(cache.stop)
        self.client = TestClient(app, base_url='http://127.0.0.1:8000')
        self.url = '/api/v1/ssq/'

    def test_empty_research(self):
        result = self.client.get(self.url+'dashboard').json()
        self.assertEqual(len(result['archives']),2)
        self.assertEqual(result['archives'][0]['game'],'ssq')
        self.assertIsNone(result['history'])
        self.assertEqual(result['forward']['count'],0)
        self.assertEqual(result['periods'],[])
        self.assertTrue(result['warnings'])
        self.assertEqual(self.client.get(self.url+'briefings/2026-01').status_code,404)

    def test_briefing_periods_and_isolation(self):
        for day in ('2026-12-15', '2026-12-16', '2026-12-16'):
            with patch.object(operations, 'stamp', return_value=day+'T10:00:00+08:00'):
                dashboard.publish('ssq',archive)
        self.assertEqual(len(dashboard.get_brief('ssq','2026-12-15')['draws']),1)
        self.assertEqual(len(dashboard.get_brief('ssq','2026-12-16')['draws']),0)
        self.assertIsNone(dashboard.get_brief('dlt','2026-12'))
        self.assertEqual(len(self.client.get(self.url+'dashboard').json()['periods']),3)
        report=self.client.get(self.url+'briefings/2026-12').json()
        self.assertTrue(all(row['date'].startswith('2026-12') for row in report['draws']))

    def test_group_by_target_and_ignore_excluded(self):
        records = [
            dict(created='2025-12-31',outcome=dict(date='2026-01-01',eligible=True,
                 front={'M01':2,'M02':3},back={'M01':0,'M02':1})),
            dict(created='2026-01-01',outcome=dict(date='2026-01-01',eligible=False)),
            dict(created='2026-01-02',outcome=None),
            dict(created='2026-01-31',outcome=dict(date='2026-02-01',eligible=True,
                 front={'M01':4,'M02':5},back={'M01':1,'M02':1}))]
        result=dashboard.brief('2026-01','2026-01-31',{},[],records,None,[])
        self.assertEqual((result['locked'],result['evaluated'],result['excluded']),(3,1,1))
        self.assertEqual(result['scores']['front'][0],dict(name='M02',mean=3))
        self.assertEqual(result['scores']['back'][1]['mean'],0)

    def test_latest_task_overrides_failure(self):
        with self.assertLogs(level='ERROR'), self.assertRaises(ValueError):
            with operations.task(jobs.CACHE,'ssq','官方同步'):
                raise ValueError('offline')
        self.assertEqual(dashboard.latest_tasks('ssq')[0]['state'],'失败')
        for game,name in [('dlt','官方同步'),('ssq','官方同步'),('all','自动备份')]:
            with operations.task(jobs.CACHE,game,name):
                pass
        tasks=dashboard.latest_tasks('ssq')
        self.assertEqual(len(tasks),2)
        self.assertTrue(all(t['state']=='完成' for t in tasks))

    def test_stale_hash(self):
        tasks=[dict(task='官方同步',state='完成')]
        self.assertEqual(dashboard.quality({'hash':'a'},{'hash':'a'},{'hash':'a'},tasks),[])
        self.assertEqual(len(dashboard.quality({'hash':'a'},{'hash':'b'},None,tasks)),2)

    def test_report_leaders(self):
        zone=dict(expected=1,models=[dict(name='M01',mean=.8,adjusted=.5),
                                     dict(name='M02',mean=1.25,adjusted=.01)])
        leaders=dashboard.leaders(dict(front=zone,back=zone))
        self.assertEqual(leaders['back']['name'],'M02')
        self.assertEqual(leaders['front']['significant'],1)
