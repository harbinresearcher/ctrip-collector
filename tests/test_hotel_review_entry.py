import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from workbench_jobs import make_job


FIXTURES = Path(__file__).parent / 'fixtures'
NAME = '长白山万达锦华度假酒店'
ADDRESS = '抚松长白山国际度假区白云路455号'
REQUEST = {'mode': 'app_reviews', 'kind': 'hotel', 'name': NAME, 'resource_id': '431826',
           'open_hotel_reviews': True, 'hotel_detail_address': ADDRESS, 'limit': 1, 'max_swipes': 1}


def sample(name):
    return (FIXTURES / name).read_text(encoding='utf-8')


class HotelReviewEntryTests(unittest.TestCase):
    def test_checked_detail_reuses_first_review_screen_and_records_scope(self):
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as adb:
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [sample('hotel-detail.xml'), sample('hotel-comments.xml')]
            job = make_job(REQUEST, folder, 'adb.exe')
            result = job(Event(), Mock())
            device.run.assert_called_once_with('shell', 'input', 'tap', '329', '1805')
            self.assertEqual(device.snapshot.call_count, 2)
            self.assertEqual(result['new_count'], 1)
            navigation = result['hotel_review_entry']
            self.assertEqual(navigation['matched_display_count'], 5722)
            self.assertEqual(navigation['detail_address'], ADDRESS)
            self.assertRegex(navigation['detail_ui_sha256'], r'^[a-f0-9]{64}$')
            self.assertFalse(result['identity_id_verified'])

    def test_wrong_address_and_wrong_name_never_tap_or_create_review_store(self):
        for changes in ({'hotel_detail_address': '北京市朝阳区白云路455号'}, {'name': '同名酒店的另一家'}):
            with self.subTest(changes=changes), TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as adb:
                device = adb.return_value.__enter__.return_value
                device.snapshot.return_value = sample('hotel-detail.xml')
                job = make_job({**REQUEST, **changes}, folder, 'adb.exe')
                with self.assertRaisesRegex(ValueError, '名称|地址'):
                    job(Event(), Mock())
                device.run.assert_not_called()
                self.assertEqual(list(Path(folder).iterdir()), [])

    def test_review_count_mismatch_never_creates_review_store(self):
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as adb:
            device = adb.return_value.__enter__.return_value
            wrong_count = sample('hotel-comments.xml').replace('5722', '5723')
            device.snapshot.side_effect = [sample('hotel-detail.xml'), wrong_count]
            job = make_job(REQUEST, folder, 'adb.exe')
            with self.assertRaisesRegex(ValueError, '点评.*条数'):
                job(Event(), Mock())
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_later_mismatched_screen_stops_without_saving_its_rows_or_xml(self):
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as adb:
            device = adb.return_value.__enter__.return_value
            changed = sample('hotel-comments2.xml').replace('5722', '5632')
            device.snapshot.side_effect = [sample('hotel-detail.xml'), sample('hotel-comments.xml'), changed]
            job = make_job({**REQUEST, 'limit': 3}, folder, 'adb.exe')
            result = job(Event(), Mock())
            self.assertEqual(result['reason'], 'hotel_review_entry_mismatch')
            self.assertEqual(result['new_count'], 1)
            raw = Path(folder) / 'raw' / result['run_id']
            self.assertEqual([path.name for path in raw.glob('*.xml')], ['00000.xml'])

    def test_manual_verification_stops_before_tapping_or_storing(self):
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as adb:
            device = adb.return_value.__enter__.return_value
            detail = sample('hotel-detail.xml')
            device.snapshot.return_value = detail.replace('5722条', '请完成验证')
            with self.assertRaisesRegex(ValueError, '登录或验证'):
                make_job(REQUEST, folder, 'adb.exe')(Event(), Mock())
            device.run.assert_not_called()
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_invalid_entry_options_are_rejected_before_connecting(self):
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as adb:
            for changes in ({'hotel_detail_address': '  '}, {'kind': 'sight'}, {'open_hotel_reviews': 'yes'}):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    make_job({**REQUEST, **changes}, folder, 'adb.exe')
            adb.assert_not_called()
