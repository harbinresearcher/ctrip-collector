import csv
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import call, patch
from xml.etree import ElementTree as ET

from workbench_jobs import make_job


FIXTURES = Path(__file__).parent / 'fixtures'
LIST = (FIXTURES / 'hotel-search.xml').read_text('utf-8')
FIRST = (FIXTURES / 'hotel-detail.xml').read_text('utf-8')
FIRST_NAME = '长白山万达锦华度假酒店'
SECOND_NAME = '长白山绿发雅高瑞士酒店度假村'
# Only the first detail is archived. Keep the layout and change the second destination's evidence for workflow tests.
SECOND = (FIRST.replace(FIRST_NAME, SECOND_NAME).replace('21.2公里', '43.2公里')
          .replace('5722条', '5250条').replace('抚松长白山国际度假区白云路455号', '抚松长白山华美胜地测试路100号'))
BACK = call('shell', 'input', 'keyevent', 'KEYCODE_BACK')
FIRST_TAP = call('shell', 'input', 'tap', '936', '1738')
SECOND_TAP = call('shell', 'input', 'tap', '936', '2518')


class AppHotelBatchTests(unittest.TestCase):
    def saved_list(self, folder):
        with patch('workbench_jobs.Adb') as factory:
            factory.return_value.__enter__.return_value.snapshot.return_value = LIST
            result = make_job({'mode': 'app_hotel_list', 'name': '抚松(白山)'}, folder, 'adb')(Event(), lambda _: None)
        return Path(result['report_file']).name

    def run_batch(self, folder, request, frames):
        with patch('app_hotel_batch.Adb') as factory:
            device = factory.return_value.__enter__.return_value
            device.snapshot.side_effect = frames
            run = make_job({'mode': 'app_hotel_batch', **request}, folder, 'adb')
            stop = Event()
            with patch.object(stop, 'wait', return_value=False):
                result = run(stop, lambda _: None)
            return result, device.run.call_args_list

    def test_batch_saves_one_report_per_hotel_and_only_returns_between_hotels(self):
        with TemporaryDirectory() as folder:
            source = self.saved_list(folder)
            result, actions = self.run_batch(folder, {'source_report': source, 'rows': [0, 1]},
                                             [LIST, FIRST, FIRST, LIST, SECOND])
            self.assertEqual(actions, [FIRST_TAP, BACK, SECOND_TAP])
            self.assertEqual(result['reason'], 'batch_recorded')
            self.assertEqual([item['name'] for item in result['items']], [FIRST_NAME, SECOND_NAME])
            self.assertTrue(all(item['status'] == 'recorded' for item in result['items']))
            self.assertFalse(result['complete'])
            for index, item in enumerate(result['items'], 1):
                detail = json.loads((Path(folder) / item['report_file']).read_text('utf-8'))
                self.assertEqual(detail['list_navigation']['hotel_row'], index)
                self.assertEqual(detail['list_navigation']['batch_id'], result['batch_id'])
                self.assertTrue(detail['room_cards'])

    def test_changed_query_pauses_and_resume_does_not_recapture_first_hotel(self):
        with TemporaryDirectory() as folder:
            source = self.saved_list(folder)
            changed = LIST.replace('text="10-19"', 'text="10-20"', 1)
            paused, first_actions = self.run_batch(folder, {'source_report': source, 'rows': [0, 1]},
                                                   [LIST, FIRST, FIRST, changed])
            self.assertEqual(first_actions, [FIRST_TAP, BACK])
            self.assertEqual(paused['reason'], 'needs_attention')
            self.assertEqual(paused['items'][0]['status'], 'recorded')
            self.assertIn('搜索条件', paused['items'][1]['error'])
            manifest = Path(folder) / f"hotel-detail-batch-{paused['batch_id']}.json"
            saved_items = json.loads(manifest.read_text('utf-8'))['items']
            self.assertEqual([item['status'] for item in saved_items], ['recorded', 'retry'])
            self.assertEqual(saved_items[0]['report_file'], paused['items'][0]['report_file'])
            self.assertEqual(saved_items[1]['error'], paused['items'][1]['error'])
            coverage = make_job({'mode': 'coverage'}, folder)(Event(), lambda _: None)
            self.assertEqual(coverage['android']['hotel_detail_batches'][0]['batch_id'], paused['batch_id'])

            resumed, next_actions = self.run_batch(folder, {'batch_id': paused['batch_id']}, [LIST, SECOND])
            self.assertEqual(next_actions, [SECOND_TAP])
            self.assertEqual(resumed['reason'], 'batch_recorded')
            self.assertEqual(resumed['items'][0]['report_file'], paused['items'][0]['report_file'])

    def test_browser_resume_recovers_report_if_process_stopped_before_batch_checkpoint(self):
        with TemporaryDirectory() as folder:
            source = self.saved_list(folder)
            initial, _ = self.run_batch(folder, {'source_report': source, 'rows': [0]}, [LIST, FIRST])
            manifest = Path(folder) / f"hotel-detail-batch-{initial['batch_id']}.json"
            saved = json.loads(manifest.read_text('utf-8'))
            saved['items'][0].update(status='running')
            saved['reason'] = 'running'
            manifest.write_text(json.dumps(saved), 'utf-8')
            resumed, actions = self.run_batch(folder, {'batch_id': initial['batch_id']}, [])
            self.assertFalse(actions)
            self.assertEqual(resumed['reason'], 'batch_recorded')
            self.assertEqual(resumed['items'][0]['report_file'], initial['items'][0]['report_file'])

    def test_verified_last_screen_can_return_when_header_address_scrolled_away(self):
        root = ET.fromstring(FIRST)
        address = next(node for node in root.iter('node')
                       if node.get('resource-id', '').startswith('htl_hoteldetail_hotelInfoCard_AddressWrapper_'))
        address.set('visible-to-user', 'false')
        scrolled = ET.tostring(root, encoding='unicode')
        with TemporaryDirectory() as folder:
            source = self.saved_list(folder)
            result, actions = self.run_batch(folder, {'source_report': source, 'rows': [0, 1], 'hotel_max_pages': 2},
                                             [LIST, FIRST, scrolled, scrolled, LIST, SECOND, SECOND])
            self.assertEqual(result['reason'], 'batch_recorded')
            self.assertEqual(result['items'][0]['page_count'], 2)
            self.assertEqual(actions[2:4], [BACK, SECOND_TAP])

    def test_interrupted_screen_remains_exportable_after_retry_fails(self):
        from app_hotel_batch import open_hotel_batch_csv

        with TemporaryDirectory() as folder:
            source = self.saved_list(folder)
            initial, _ = self.run_batch(folder, {'source_report': source, 'rows': [0]}, [LIST, FIRST])
            manifest = Path(folder) / f"hotel-detail-batch-{initial['batch_id']}.json"
            batch = json.loads(manifest.read_text('utf-8'))
            report = Path(folder) / batch['items'][0]['report_file']
            detail = json.loads(report.read_text('utf-8'))
            detail.update(status='running', reason='reading_screens')
            report.write_text(json.dumps(detail), 'utf-8')
            batch['items'][0].update(status='running')
            batch['items'][0].pop('report_sha256')
            manifest.write_text(json.dumps(batch), 'utf-8')
            changed = LIST.replace('text="10-19"', 'text="10-20"', 1)
            paused, actions = self.run_batch(folder, {'batch_id': initial['batch_id']}, [changed])
            self.assertFalse(actions)
            self.assertEqual(paused['recorded_count'], 0)
            self.assertEqual(paused['items'][0]['partial_report_file'], report.name)
            with open_hotel_batch_csv(folder, manifest.name) as stream:
                exported = list(csv.DictReader(io.StringIO(stream.read().decode('utf-8-sig'))))
            self.assertEqual({row['source_report'] for row in exported}, {report.name})

    def test_manual_prompt_mid_capture_preserves_only_earlier_verified_screen(self):
        root = ET.fromstring(FIRST)
        ET.SubElement(root[0], 'node', {'package': 'ctrip.android.view', 'text': '请先登录',
                                       'bounds': '[200,400][1000,700]'})
        challenge = ET.tostring(root, encoding='unicode')
        with TemporaryDirectory() as folder:
            source = self.saved_list(folder)
            result, actions = self.run_batch(folder, {'source_report': source, 'rows': [0, 1], 'hotel_max_pages': 2},
                                             [LIST, FIRST, challenge])
            self.assertEqual(result['reason'], 'needs_attention')
            self.assertEqual([item['status'] for item in result['items']], ['retry', 'pending'])
            self.assertEqual(result['items'][0]['partial_page_count'], 1)
            self.assertIn('登录或验证', result['items'][0]['error'])
            self.assertEqual(len(actions), 2)
            self.assertEqual(actions[0], FIRST_TAP)
            self.assertEqual(actions[1].args[2], 'swipe')

    def test_start_reports_when_the_source_list_was_removed(self):
        with TemporaryDirectory() as folder:
            source = self.saved_list(folder)
            (Path(folder) / source).unlink()
            with self.assertRaisesRegex(ValueError, '重新读取'):
                make_job({'mode': 'app_hotel_batch', 'source_report': source, 'rows': [0]}, folder, 'adb')

    def test_duplicate_selection_is_rejected_before_opening_device(self):
        with TemporaryDirectory() as folder:
            source = self.saved_list(folder)
            with self.assertRaisesRegex(ValueError, '一次'):
                make_job({'mode': 'app_hotel_batch', 'source_report': source, 'rows': [0, 0]}, folder, 'adb')

    def test_batch_csv_exports_only_available_reports_in_batch_order(self):
        from app_hotel_batch import open_hotel_batch_csv

        with TemporaryDirectory() as folder:
            source = self.saved_list(folder)
            result, _ = self.run_batch(folder, {'source_report': source, 'rows': [0, 1]}, [LIST, FIRST, FIRST, LIST, SECOND])
            filename = f"hotel-detail-batch-{result['batch_id']}.json"
            with open_hotel_batch_csv(folder, filename) as stream:
                payload = stream.read()
            rows = list(csv.DictReader(io.StringIO(payload.decode('utf-8-sig'))))
            self.assertEqual(list(dict.fromkeys(row['hotel_name'] for row in rows)), [FIRST_NAME, SECOND_NAME])
            self.assertEqual(set(row['batch_id'] for row in rows), {result['batch_id']})
            (Path(folder) / result['items'][1]['report_file']).unlink()
            with open_hotel_batch_csv(folder, filename) as stream:
                recovered = list(csv.DictReader(io.StringIO(stream.read().decode('utf-8-sig'))))
            self.assertEqual(recovered, [row for row in rows if row['hotel_name'] == FIRST_NAME])

    def test_batch_csv_resolves_the_output_directory_before_opening_the_manifest(self):
        from app_hotel_batch import open_hotel_batch_csv

        with TemporaryDirectory() as folder:
            source = self.saved_list(folder)
            result, _ = self.run_batch(folder, {'source_report': source, 'rows': [0]}, [LIST, FIRST])
            filename = f"hotel-detail-batch-{result['batch_id']}.json"
            output = Path(folder).resolve()
            child = output / 'subdirectory'
            child.mkdir()
            with open_hotel_batch_csv(output, filename) as stream:
                expected = stream.read()
            with open_hotel_batch_csv(child / '..', filename) as stream:
                self.assertEqual(stream.read(), expected)
