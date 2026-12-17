import unittest
import tempfile
from pathlib import Path
from threading import Event
from unittest.mock import patch
import subprocess
from fastapi.testclient import TestClient
from backend.main import app, lock, parse, sources


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        cache = patch('backend.jobs.CACHE', Path(temp.name))
        cache.start()
        self.addCleanup(cache.stop)
        app.state.stop = Event()
        self.client = TestClient(app, base_url='http://127.0.0.1:8000', client=('127.0.0.1', 12345))

    def test_replay_prefix(self):
        import json
        url = '/api/v1/ssq/replay/2016144'
        self.assertEqual(self.client.post(url).status_code, 403)
        with patch('backend.main.subprocess.run') as worker:
            worker.return_value.stdout = '[]'
            response = self.client.post(url, headers={'x-rising-action': 'models'})
            self.assertEqual(response.json()['cutoff'], '2016143')
            game, rows = json.loads(worker.call_args.kwargs['input'])
            self.assertEqual(game, 'ssq')
            self.assertEqual(rows[0]['issue'], '2003001')
            self.assertEqual(rows[-1]['issue'], '2016143')
            self.assertTrue(all(r['issue'] < '2016144' for r in rows))

    def test_archives(self):
        self.assertEqual(self.client.get('/api/health').json()['status'], 'ok')
        for game, first in [('ssq', '2003001'), ('dlt', '07001')]:
            url = '/api/v1/' + game
            result = self.client.get(url+'/draws?size=2').json()
            self.assertEqual(len(result['items']), 2)
            self.assertEqual(result['items'][0], self.client.get(url+'/draws/latest').json())
            self.assertEqual(self.client.get(url+'/draws?end='+first).json()['total'], 1)
            row = self.client.get(url+'/draws/'+first).json()
            self.assertEqual('blueBall2' in row, game == 'dlt')
            self.assertEqual(len(self.client.get(url+'/archive.csv').content.splitlines()), result['total']+1)

    def test_bad_queries(self):
        for path in ['xx/draws', 'ssq/draws?page=0', 'dlt/draws?start=2003001']:
            self.assertEqual(self.client.get('/api/v1/'+path).status_code, 422)
        self.assertEqual(self.client.get('/api/v1/ssq/draws/9999999').status_code, 404)

    def test_duplicate(self):
        lines = sources['ssq'].TARGET.read_bytes().splitlines()
        with self.assertRaises(ValueError):
            parse('ssq', b'\n'.join([lines[0],lines[1],lines[1]]))

    @patch('backend.main.Thread')
    @patch('backend.main.jobs.report', return_value={'existing': True})
    @patch('backend.main.subprocess.run')
    def test_refresh(self, run, report, thread):
        url = '/api/v1/ssq/refresh'
        h = {'X-Rising-Action':'refresh'}
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertEqual(self.client.post(url, headers={**h,'origin':'https://example.org'}).status_code, 403)
        with lock:
            self.assertEqual(self.client.post(url, headers=h).status_code, 409)
        run.assert_not_called()
        run.side_effect = subprocess.TimeoutExpired('test', 1)
        with self.assertLogs(level='ERROR'):
            self.assertEqual(self.client.post(url, headers=h).status_code, 504)
        run.side_effect = None
        self.assertEqual(self.client.post(url, headers=h).json()['added'], 0)

        thread.return_value.start.assert_called_once()
        history = self.client.get('/api/v1/ssq/tasks').json()
        self.assertEqual([r['state'] for r in history], ['完成','失败'])
        self.assertEqual(self.client.get('/api/v1/dlt/tasks').json(), [])
