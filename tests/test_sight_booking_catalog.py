import csv
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import call, patch
from xml.etree import ElementTree as ET

from sight_review_navigation import SEARCH_READS, SearchMissError
from workbench_jobs import make_job


FIXTURES = Path(__file__).parent / 'fixtures'
NAME = '长白山大峡谷漂流'
ADDRESS = '白山市抚松县白桦路长白山讷殷古城森林部落木屋酒店南侧'
REFERENCE = 'sight-42'
HOME, EDITOR = ((FIXTURES / f'sight-review-nav-{stage}.xml').read_text('utf-8') for stage in ('home', 'search'))
FILLED = ((FIXTURES / 'sight-review-nav-filled.xml').read_text('utf-8').replace('长白山西景区', NAME)
          .replace('白山市抚松县松江河镇松天线', ADDRESS))
DETAIL = (FIXTURES / 'sight-detail-no-reviews.xml').read_text('utf-8')


class SightBookingCatalogTests(unittest.TestCase):
    def prepare(self, output, *, address=ADDRESS):
        evidence = Path(output) / f'{REFERENCE}-object.json'
        evidence.write_text(json.dumps({'kind': 'sight', 'resource_id': 42, 'name': NAME,
                                        'details': {'address': address}}), 'utf-8')
        return make_job({'mode': 'sight_booking', 'kind': 'sight', 'object_ref': REFERENCE, 'max_pages': 1},
                        output, 'adb')

    def test_catalog_search_opens_booking_without_entering_reviews_or_payment(self):
        from sight_booking_scan import open_sight_booking_csv

        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            job = self.prepare(folder)
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [HOME, EDITOR, FILLED, DETAIL, DETAIL]
            report = job(Event(), lambda _: None)
            self.assertEqual(device.run.call_args_list,
                             [call('shell', 'input', 'tap', '453', '799'), call('shell', 'input', 'tap', '472', '317')])
            device.enter_text.assert_called_once_with(NAME)
            self.assertEqual(report['catalog_object_ref'], REFERENCE)
            self.assertEqual(report['catalog_evidence'], f'{REFERENCE}-object.json')
            self.assertEqual(report['sight_navigation'], 'opened_from_search')
            with open_sight_booking_csv(folder, Path(report['report_file']).name) as stream:
                rows = list(csv.DictReader(io.StringIO(stream.read().decode('utf-8-sig'))))
            self.assertEqual({row['catalog_object_ref'] for row in rows}, {REFERENCE})
            self.assertIn('¥98', {row['display_price'] for row in rows})

    def test_a_different_address_after_search_does_not_create_a_report(self):
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            job = self.prepare(folder)
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [HOME, EDITOR, FILLED, DETAIL.replace(ADDRESS, '白山市其他街道1号')]
            with self.assertRaisesRegex(ValueError, '地址'):
                job(Event(), lambda _: None)
            self.assertEqual(len(device.run.call_args_list), 2)
            self.assertEqual(list(Path(folder).glob('sight-booking-*.json')), [])

    def test_matching_name_with_different_search_address_is_never_clicked(self):
        search = FILLED.replace(ADDRESS, '白山市未匹配的其他街道88号')
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            job = self.prepare(folder)
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [HOME, EDITOR, *([search] * SEARCH_READS)]
            stop = Event()
            with patch.object(stop, 'wait', return_value=False), self.assertRaises(SearchMissError):
                job(stop, lambda _: None)
            device.run.assert_called_once_with('shell', 'input', 'tap', '453', '799')
            self.assertEqual(list(Path(folder).glob('sight-booking-*.json')), [])

    def test_same_address_with_only_a_prefix_match_is_never_clicked(self):
        search = FILLED.replace(f'text="{NAME} 可订明日 "',
                                f'text="{NAME}游客中心   6.6 | 吉林-抚松-{ADDRESS}"')
        self.assertNotEqual(search, FILLED)
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            job = self.prepare(folder)
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [HOME, EDITOR, *([search] * SEARCH_READS)]
            stop = Event()
            with patch.object(stop, 'wait', return_value=False), self.assertRaises(SearchMissError):
                job(stop, lambda _: None)
            device.run.assert_called_once_with('shell', 'input', 'tap', '453', '799')
            self.assertEqual(list(Path(folder).glob('sight-booking-*.json')), [])

    def test_matching_name_joined_to_rating_and_address_can_be_clicked(self):
        search = FILLED.replace(f'text="{NAME} 可订明日 "',
                                f'text="{NAME}   6.6 | 吉林-抚松-{ADDRESS}"')
        self.assertNotEqual(search, FILLED)
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            job = self.prepare(folder)
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [HOME, EDITOR, search, DETAIL, DETAIL]
            report = job(Event(), lambda _: None)
            self.assertEqual(report['sight_navigation'], 'opened_from_search')
            self.assertEqual(device.run.call_count, 2)

    def test_restriction_notice_prevents_a_search_result_tap(self):
        root = ET.fromstring(FILLED)
        ET.SubElement(root[0], 'node', package='ctrip.android.view', text='请求过于频繁，请稍后再试',
                      **{'visible-to-user': 'true'})
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            job = self.prepare(folder)
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [HOME, EDITOR, ET.tostring(root, encoding='unicode')]
            with self.assertRaisesRegex(ValueError, '限制访问'):
                job(Event(), lambda _: None)
            device.run.assert_called_once_with('shell', 'input', 'tap', '453', '799')

    def test_already_open_catalog_sight_uses_no_gesture_for_one_screen(self):
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            job = self.prepare(folder)
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [DETAIL, DETAIL]
            result = job(Event(), lambda _: None)
            self.assertEqual(result['sight_navigation'], 'already_open')
            device.run.assert_not_called()
            device.enter_text.assert_not_called()

    def test_catalog_task_requires_address_evidence_before_opening_device(self):
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            with self.assertRaisesRegex(ValueError, '地址'):
                self.prepare(folder, address='')
            adb.assert_not_called()
