import csv
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from xml.etree import ElementTree as ET

from workbench_jobs import make_job
from sight_review_navigation import SEARCH_READS


FIXTURES = Path(__file__).parent / 'fixtures'
NAME = '长白山大峡谷漂流'
ADDRESS = '白山市抚松县白桦路长白山讷殷古城森林部落木屋酒店南侧'
NEXT_NAME = '长白山雾凇漂流风景区'
NEXT_ADDRESS = '吉林省白山市抚松县松天线'
REFS = ['sight-42', 'sight-43']
DETAIL = (FIXTURES / 'sight-detail-no-reviews.xml').read_text('utf-8')
NEXT_DETAIL = (FIXTURES / 'sight-detail-review-notes-tab.xml').read_text('utf-8')
EDITOR = (FIXTURES / 'sight-review-nav-search.xml').read_text('utf-8')


def search(name, address):
    return ((FIXTURES / 'sight-review-nav-filled.xml').read_text('utf-8').replace('长白山西景区', name)
            .replace('白山市抚松县松江河镇松天线', address))


def restriction(xml):
    root = ET.fromstring(xml)
    ET.SubElement(root[0], 'node', package='ctrip.android.view', text='请求过于频繁，请稍后再试')
    return ET.tostring(root, encoding='unicode')


def seed(folder):
    for ref, name, address in zip(REFS, (NAME, NEXT_NAME), (ADDRESS, NEXT_ADDRESS)):
        (Path(folder) / f'{ref}-object.json').write_text(json.dumps({
            'kind': 'sight', 'name': name, 'resource_id': int(ref.split('-')[1]),
            'details': {'address': address},
        }), 'utf-8')


class SightBookingBatchTests(unittest.TestCase):
    def run_batch(self, folder, frames, *, pages=1, batch_id=None):
        request = {'mode': 'sight_booking_batch'}
        request.update({'batch_id': batch_id} if batch_id else {'object_refs': REFS, 'max_pages': pages})
        job = make_job(request, Path(folder), 'adb')
        with patch('sight_booking_batch.Adb') as factory:
            device = factory.return_value.__enter__.return_value
            device.snapshot.side_effect = frames
            stop = Event()
            with patch.object(stop, 'wait', return_value=False):
                return job(stop, lambda _: None), device

    def csv_rows(self, folder, batch):
        from sight_booking_batch import open_sight_booking_batch_csv

        with open_sight_booking_batch_csv(folder, f"sight-booking-batch-{batch['batch_id']}.json") as stream:
            return list(csv.DictReader(io.StringIO(stream.read().decode('utf-8-sig'))))

    def test_reads_two_catalog_sights_using_the_verified_return_to_search(self):
        with TemporaryDirectory() as folder:
            seed(folder)
            report, device = self.run_batch(folder, [
                DETAIL, DETAIL, DETAIL, DETAIL, DETAIL, EDITOR, EDITOR, search(NEXT_NAME, NEXT_ADDRESS),
                NEXT_DETAIL, NEXT_DETAIL,
            ])
            self.assertEqual(report['recorded_count'], 2)
            self.assertFalse(report['complete'])
            self.assertEqual([item['object_ref'] for item in report['items']], REFS)
            device.enter_text.assert_called_once_with(NEXT_NAME)
            self.assertEqual([call.args[2] for call in device.run.call_args_list], ['keyevent', 'tap'])
            rows = self.csv_rows(folder, report)
            self.assertEqual(list(dict.fromkeys(row['catalog_object_ref'] for row in rows)), REFS)
            self.assertEqual({row['batch_item_state'] for row in rows}, {'recorded'})

    def test_restriction_pauses_batch_retaining_export_and_resume_skips_first_sight(self):
        with TemporaryDirectory() as folder:
            seed(folder)
            first, device = self.run_batch(folder, [DETAIL, DETAIL, DETAIL, restriction(EDITOR)])
            self.assertEqual(first['reason'], 'requires_manual_action')
            self.assertEqual(first['recorded_count'], 1)
            self.assertEqual({row['catalog_object_ref'] for row in self.csv_rows(folder, first)}, {REFS[0]})
            device.enter_text.assert_not_called()
            original = first['items'][0]['report_file']
            final, resumed = self.run_batch(folder, [NEXT_DETAIL, NEXT_DETAIL], batch_id=first['batch_id'])
            self.assertEqual(final['recorded_count'], 2)
            self.assertEqual(final['items'][0]['report_file'], original)
            self.assertEqual({row['catalog_object_ref'] for row in self.csv_rows(folder, final)}, set(REFS))
            resumed.run.assert_not_called()
            coverage = make_job({'mode': 'coverage'}, Path(folder))(Event(), lambda _: None)
            self.assertEqual(coverage['android']['sight_booking_batches'][0]['batch_id'], first['batch_id'])

    def test_missing_catalog_address_is_reported_before_opening_android(self):
        with TemporaryDirectory() as folder:
            seed(folder)
            filename = Path(folder) / f'{REFS[1]}-object.json'
            data = json.loads(filename.read_text('utf-8'))
            data['details'] = {}
            filename.write_text(json.dumps(data), 'utf-8')
            request = {'mode': 'sight_booking_batch', 'object_refs': REFS, 'max_pages': 1}
            with self.assertRaisesRegex(ValueError, NEXT_NAME + '.*地址'):
                make_job(request, Path(folder), 'adb')

    def test_missing_search_match_leaves_only_that_item_pending(self):
        no_match = search(NAME, '白山市抚松县另一街道')
        with TemporaryDirectory() as folder:
            seed(folder)
            report, device = self.run_batch(folder, [
                EDITOR, *([no_match] * SEARCH_READS), no_match, search(NEXT_NAME, NEXT_ADDRESS),
                NEXT_DETAIL, NEXT_DETAIL,
            ])
            self.assertEqual(report['reason'], 'items_need_retry')
            self.assertEqual(report['items'][0]['stop_reason'], 'search_not_found')
            self.assertEqual(report['items'][1]['status'], 'recorded')
            self.assertEqual(device.run.call_count, 1)
            self.assertEqual({row['catalog_object_ref'] for row in self.csv_rows(folder, report)}, {REFS[1]})

    def test_empty_retry_does_not_hide_an_earlier_partial_csv(self):
        from sight_booking_batch import load_batch, save_batch

        with TemporaryDirectory() as folder:
            seed(folder)
            first, _ = self.run_batch(folder, [DETAIL, DETAIL, restriction(DETAIL)], pages=3)
            self.assertEqual(first['reason'], 'requires_manual_action')
            rows = self.csv_rows(folder, first)
            self.assertTrue(rows)
            self.assertEqual({row['batch_item_state'] for row in rows}, {'partial_observation'})
            root = Path(folder)
            batch = load_batch(root, first['batch_id'])
            item = batch['items'][0]
            original = root / item['attempt']
            newer = json.loads(original.read_text('utf-8'))
            newer['screens'] = [dict(newer['screens'][0], index=index, items=[]) for index in (1, 2)]
            filename = 'sight-booking-' + 'b' * 32 + '.json'
            (root / filename).write_text(json.dumps(newer), 'utf-8')
            item.update(fallback=original.name, attempt=filename)
            save_batch(root, batch)
            self.assertEqual(self.csv_rows(folder, first), rows)

    def test_recovers_a_saved_report_when_stopped_before_updating_checkpoint(self):
        from sight_booking_batch import load_batch, save_batch

        with TemporaryDirectory() as folder:
            seed(folder)
            before, _ = self.run_batch(folder, [DETAIL, DETAIL, DETAIL, EDITOR, EDITOR,
                                               search(NEXT_NAME, NEXT_ADDRESS), NEXT_DETAIL, NEXT_DETAIL])
            original_rows = self.csv_rows(folder, before)
            offers = [(row['struck_price'], row['discount_label']) for row in original_rows
                      if row['struck_price'] or row['discount_label']]
            self.assertEqual(offers, [('¥180', '已优惠82')])
            batch = load_batch(Path(folder) / 'nested' / '..', before['batch_id'])
            batch['items'][1]['status'] = 'running'
            batch['reason'] = 'running'
            save_batch(Path(folder), batch)
            after, device = self.run_batch(folder, [], batch_id=before['batch_id'])
            self.assertEqual(after['recorded_count'], 2)
            self.assertEqual(original_rows, self.csv_rows(folder, after))
            device.connect.assert_not_called()

    def test_two_ids_for_the_same_name_and_address_are_rejected(self):
        with TemporaryDirectory() as folder:
            seed(folder)
            filename = Path(folder) / f'{REFS[1]}-object.json'
            data = json.loads(filename.read_text('utf-8'))
            data.update(name=NAME, details={'address': ADDRESS})
            filename.write_text(json.dumps(data), 'utf-8')
            request = {'mode': 'sight_booking_batch', 'object_refs': REFS, 'max_pages': 1}
            with self.assertRaisesRegex(ValueError, '同名同址'):
                make_job(request, Path(folder), 'adb')

    def test_coverage_marks_a_missing_child_report_as_needing_retry(self):
        with TemporaryDirectory() as folder:
            seed(folder)
            before, _ = self.run_batch(folder, [DETAIL, DETAIL, DETAIL, EDITOR, EDITOR,
                                               search(NEXT_NAME, NEXT_ADDRESS), NEXT_DETAIL, NEXT_DETAIL])
            (Path(folder) / before['items'][1]['report_file']).unlink()
            coverage = make_job({'mode': 'coverage'}, Path(folder))(Event(), lambda _: None)
            batch = coverage['android']['sight_booking_batches'][0]
            self.assertEqual(batch['reason'], 'items_need_retry')
            self.assertEqual(batch['recorded_count'], 1)
            self.assertEqual(batch['items'][1]['status'], 'retry')
