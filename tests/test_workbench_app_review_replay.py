import csv
import io
import json
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest

from core import Store, parse_reviews
from workbench_server import create_server


class WorkbenchAppReviewReplayTests(unittest.TestCase):
    def request(self, server, path, payload=None):
        connection = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
        try:
            if payload is None:
                connection.request('GET', path)
            else:
                connection.request('POST', path, json.dumps(payload), {
                    'Content-Type': 'application/json',
                    'Origin': f'http://127.0.0.1:{server.server_port}',
                })
            with connection.getresponse() as response:
                return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_selected_archive_runs_and_downloads_without_an_android_device(self):
        xml = (Path(__file__).parent / 'fixtures' / 'ctrip-comments.xml').read_bytes()
        raw = Path('raw/20261018T111713-2a6a4f/00000.xml')
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / raw).parent.mkdir(parents=True)
            (root / raw).write_bytes(xml)
            store = Store(root)
            try:
                store.save('sight', '长白山西景区', parse_reviews(xml, 'sight')[:1], str(raw))
                store.save('hotel', '未选中的酒店', parse_reviews(xml, 'sight')[:1], str(raw))
            finally:
                store.close()
            with create_server(root, port=0) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    for kinds in ([], ['other'], ['sight', 'sight'], [4], 'sight'):
                        status, _, _ = self.request(server, '/api/start', {
                            'mode': 'app_review_replay', 'review_kinds': kinds,
                        })
                        self.assertEqual(status, 400)
                    status, _, response = self.request(server, '/api/start', {
                        'mode': 'app_review_replay', 'review_kinds': ['sight'],
                    })
                    self.assertEqual(status, 200, response)
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        _, _, data = self.request(server, '/api/state')
                        state = json.loads(data)
                        if state['status'] in {'finished', 'cancelled', 'error'}:
                            break
                        sleep(.02)
                    self.assertEqual(state['status'], 'finished', state)
                    self.assertEqual(state['settings']['review_kinds'], ['sight'])
                    result = state['result']
                    self.assertEqual(result['rows_written'], 1)
                    self.assertEqual(result['matched_reviews'], 1)
                    self.assertEqual(result['kinds'], ['sight'])
                    key = result['replay_id']
                    status, headers, data = self.request(server, '/api/app-review-replay?run=' + key)
                    self.assertEqual(status, 200, data)
                    self.assertEqual(headers['Content-Disposition'], f'attachment; filename="app-review-replay-{key}.csv"')
                    rows = list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))
                    self.assertEqual([(row['kind'], row['evidence_status']) for row in rows], [('sight', 'matched')])
                    for path in ('/api/sight-review-replay?run=' + key,
                                 '/api/app-review-replay?run=' + key + '&run=' + key,
                                 '/api/app-review-replay?run=' + '0' * 32):
                        self.assertEqual(self.request(server, path)[0], 404)
                finally:
                    server.shutdown()
                    thread.join(timeout=3)
