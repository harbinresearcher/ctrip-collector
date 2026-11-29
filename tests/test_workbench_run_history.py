"""Exercise durable workbench state through the HTTP interface and process exits."""
import http.client
import json
import sqlite3
import subprocess
import sys
import time
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


REPO = Path(__file__).resolve().parents[1]
SIGHT_REF = 'sight-136039'
SIGHT_NAME = '长白山西景区'
CHILD_SERVER = r"""
import sys
from pathlib import Path

import workbench_server

output, ready, stop_file, child_mode = sys.argv[1:]
if child_mode in {'hold', 'resume'}:
    import app_sight_queue_jobs
    from runner import collect as collect_reviews

    class FixtureDevice:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def connect(self):
            if child_mode == 'resume':
                raise AssertionError('Recovery should use the completed attempt without reconnecting')
        def ensure_foreground(self): pass
        def snapshot(self):
            return Path('tests/fixtures/ctrip-comments2.xml').read_text(encoding='utf-8')

    def collect_then_hold(device, kind, place, folder, limit, max_swipes, stop, emit, **options):
        if child_mode == 'resume':
            raise AssertionError('Recovery must not collect the same completed attempt again')
        result = collect_reviews(device, kind, place, folder, limit, max_swipes, stop, emit, **options)
        if not (result['reason'] == 'target_reached' and result['count'] == 1):
            raise AssertionError(result)
        Path(ready).with_suffix('.saved').touch()
        stop.wait(60)
        return result

    app_sight_queue_jobs.Adb = FixtureDevice
    app_sight_queue_jobs.open_sight_reviews = lambda *args, **kwargs: 'already_open'
    app_sight_queue_jobs.collect = collect_then_hold

adb = None if child_mode == 'normal' else 'fixture-adb'
with workbench_server.create_server(output, adb, port=0) as server:
    server.timeout = 0.1
    signal = Path(ready)
    temp = signal.with_suffix('.pending')
    temp.write_text(str(server.server_port), encoding='ascii')
    temp.replace(signal)
    while not Path(stop_file).exists():
        server.handle_request()
    server.manager.close()
"""


def wait_until(probe):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        value = probe()
        if value is not None:
            return value
        time.sleep(0.025)
    raise AssertionError('Timed out waiting for the workbench')


@contextmanager
def workbench(root, label, *, child_mode='normal'):
    ready = root / f'{label}.port'
    stop_file = root / f'{label}.stop'
    args = [sys.executable, '-c', CHILD_SERVER, str(root / 'data'), str(ready), str(stop_file), child_mode]
    with (root / f'{label}.log').open('wb') as log:
        process = subprocess.Popen(args, cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
        try:
            def port():
                if process.poll() is not None:
                    raise AssertionError(log.name + '\n' + Path(log.name).read_text(encoding='utf-8', errors='replace'))
                return int(ready.read_text(encoding='ascii')) if ready.is_file() else None

            yield wait_until(port), process
        finally:
            if process.poll() is None:
                stop_file.touch()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


class WorkbenchRunHistoryTests(unittest.TestCase):
    def request(self, port, path, payload=None, *, expected=200):
        origin = f'http://127.0.0.1:{port}'
        headers = {'Content-Type': 'application/json', 'Origin': origin}
        with closing(http.client.HTTPConnection('127.0.0.1', port, timeout=5)) as client:
            client.request('GET' if payload is None else 'POST', path,
                           None if payload is None else json.dumps(payload), headers)
            response = client.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, expected, data)
            return data

    def wait_finished(self, port):
        def finished():
            state = self.request(port, '/api/state')
            if state['status'] not in {'running', 'stopping'}:
                self.assertEqual(state['status'], 'finished', state)
                return state

        return wait_until(finished)

    def test_completed_task_and_history_survive_a_clean_reopen(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / 'data'
            output.mkdir()
            with closing(sqlite3.connect(output / 'network.sqlite3')) as db:
                db.execute('CREATE TABLE network_reviews (object_key TEXT, data TEXT)')
                db.execute('INSERT INTO network_reviews VALUES (?, ?)',
                           ('sight-123', '{"content": "local test review"}'))
                db.commit()

            with workbench(root, 'initial') as (port, initial_process):
                self.request(port, '/api/start', {'mode': 'coverage'})
                first = self.wait_finished(port)
                self.request(port, '/api/start', {'mode': 'coverage'})
                latest = self.wait_finished(port)
                self.assertEqual(latest['result']['objects'][0]['review_count'], 1)
                self.assertTrue(Path(latest['result']['report_file']).is_file())
            self.assertEqual(initial_process.returncode, 0)

            with workbench(root, 'reopened') as (port, _):
                restored = self.request(port, '/api/state')
                self.assertEqual(restored['status'], 'finished')
                self.assertEqual(restored['result'], latest['result'])
                self.assertEqual(restored['run_id'], latest['run_id'])
                self.assertNotEqual(restored['run_id'], first['run_id'])
                history = self.request(port, '/api/task-history')['runs']
                self.assertEqual([(item['run_id'], item['mode'], item['status']) for item in history],
                                 [(latest['run_id'], 'coverage', 'finished'),
                                  (first['run_id'], 'coverage', 'finished')])
                detail = self.request(port, f"/api/task-history?run={first['run_id']}")
                self.assertEqual(detail['result'], first['result'])
                self.assertEqual(detail['mode'], 'coverage')

    def test_live_worker_is_not_interrupted_and_killed_worker_preserves_checkpoint(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / 'data'
            output.mkdir()
            source = {'kind': 'sight', 'resource_id': '136039', 'name': SIGHT_NAME,
                      'details': {'address': '吉林省长白山保护开发区池西区'}}
            (output / f'{SIGHT_REF}-object.json').write_text(
                json.dumps(source, ensure_ascii=False), encoding='utf-8')

            with workbench(root, 'worker', child_mode='hold') as (port, process):
                active = self.request(port, '/api/start', {'mode': 'app_sight_queue',
                                                          'object_refs': [SIGHT_REF], 'limit': 1})
                self.assertEqual(active['status'], 'running')
                wait_until(lambda: True if (root / 'worker.saved').is_file() else None)
                checkpoint, = output.glob('sight-review-queue-*.json')
                before = checkpoint.read_bytes()
                queue = json.loads(before)
                self.assertEqual(queue['items'][0]['status'], 'running')
                attempt = queue['items'][0]['attempt_run_id']
                with workbench(root, 'observer') as (observer_port, _):
                    live = self.request(observer_port, '/api/task-history')['runs']
                    self.assertEqual(len(live), 1)
                    self.assertEqual((live[0]['run_id'], live[0]['mode'], live[0]['status']),
                                     (active['run_id'], 'app_sight_queue', 'running'))
                    self.request(observer_port, '/api/start', {'mode': 'coverage'}, expected=409)
                process.kill()
                process.wait(timeout=5)

            with workbench(root, 'recovered', child_mode='resume') as (port, _):
                recovered = self.request(port, '/api/state')
                self.assertEqual(recovered['status'], 'interrupted', recovered)
                self.assertEqual(recovered['run_id'], active['run_id'])
                self.assertIsNone(recovered['result'])
                self.assertEqual(checkpoint.read_bytes(), before)
                history = self.request(port, '/api/task-history')['runs']
                self.assertEqual([(item['run_id'], item['status']) for item in history],
                                 [(active['run_id'], 'interrupted')])
                self.request(port, '/api/start', {'mode': 'app_sight_queue', 'queue_id': queue['queue_id']})
                resumed = self.wait_finished(port)
                self.assertNotEqual(resumed['run_id'], active['run_id'])
                result = resumed['result']
                self.assertEqual(result['reason'], 'queue_recorded')
                item, = result['items']
                self.assertEqual((item['status'], item['result']['run_id'], item['result']['sample_csv_count']),
                                 ('recorded', attempt, 1))
                with closing(sqlite3.connect(output / 'reviews.sqlite3')) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM reviews_scoped').fetchone()[0], 1)

    def test_opening_empty_output_is_read_only(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / 'data'
            output.mkdir()
            with workbench(root, 'observer') as (port, _):
                self.assertEqual(self.request(port, '/api/state')['status'], 'idle')
                self.assertEqual(self.request(port, '/api/task-history')['runs'], [])
                self.request(port, '/api/task-history?run=1', expected=404)
                self.request(port, '/api/task-history?run=invalid', expected=400)
                self.assertEqual(list(output.iterdir()), [])
