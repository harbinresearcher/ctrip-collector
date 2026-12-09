import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from xml.etree import ElementTree as ET

from app_hotel_snapshot import ROOM_PREFIX
from workbench_jobs import make_job


FIXTURES = Path(__file__).parent / 'fixtures'
SEARCH = (FIXTURES / 'hotel-search.xml').read_text('utf-8')
DETAIL = (FIXTURES / 'hotel-detail.xml').read_text('utf-8')
NAME = '长白山万达锦华度假酒店'
LOCATION = '抚松(白山)'


class AppHotelListNavigationTests(unittest.TestCase):
    def open_job(self, folder, select=None):
        with patch('workbench_jobs.Adb') as factory:
            factory.return_value.__enter__.return_value.snapshot.return_value = SEARCH
            result = make_job({'mode': 'app_hotel_list', 'name': LOCATION}, folder, 'adb')(Event(), lambda _: None)
        ref = {'file': Path(result['report_file']).name, 'row': 0}
        return make_job({'mode': 'app_hotel', 'name': NAME, 'hotel_list_target': select or ref}, folder, 'adb')

    def test_selected_card_opens_verified_detail_and_saves_its_first_frame(self):
        with TemporaryDirectory() as folder:
            job = self.open_job(folder)
            with patch('workbench_jobs.Adb') as factory:
                device = factory.return_value.__enter__.return_value
                device.snapshot.side_effect = [SEARCH, DETAIL]
                result = job(Event(), lambda _: None)
                device.run.assert_called_once_with('shell', 'input', 'tap', '936', '1738')
            self.assertEqual(result['name'], NAME)
            self.assertEqual(result['address_text'], '抚松长白山国际度假区白云路455号')
            self.assertEqual(result['pages'][0]['raw_hash'], hashlib.sha256(DETAIL.encode()).hexdigest())
            self.assertEqual(result.get('list_navigation', {}).get('list_ui_sha256'),
                             hashlib.sha256(SEARCH.encode()).hexdigest())
            self.assertEqual(result['list_navigation']['current_review_count_display'], '5722点评')
            self.assertEqual(json.loads(Path(result['report_file']).read_text('utf-8')), result)

    def test_verified_title_before_rooms_load_does_not_end_capture(self):
        root = ET.fromstring(DETAIL)
        for parent in root.iter('node'):
            for child in tuple(parent):
                if child.get('resource-id', '').startswith(ROOM_PREFIX):
                    parent.remove(child)
        loading = ET.tostring(root, encoding='unicode')
        with TemporaryDirectory() as folder:
            job = self.open_job(folder)
            with patch('workbench_jobs.Adb') as factory:
                device = factory.return_value.__enter__.return_value
                device.snapshot.side_effect = [SEARCH, loading, DETAIL]
                result = job(Event(), lambda _: None)
                self.assertEqual(device.snapshot.call_count, 3)
                self.assertEqual(device.run.call_count, 1)
            self.assertTrue(result['list_navigation']['rooms_visible'])
            self.assertEqual(result['pages'][0]['raw_hash'], hashlib.sha256(DETAIL.encode()).hexdigest())
            self.assertTrue(result['room_cards'])

    def test_query_change_duplicate_or_manual_prompt_never_taps(self):
        root = ET.fromstring(SEARCH)
        groups = [node for node in root.iter('node')
                  if node.get('resource-id', '').startswith('htl_hotelCard_card_hotel_list_normal_card_')]
        second = next(node for node in groups[-1].iter('node') if '长白山绿发雅高瑞士酒店度假村' in node.get('text', ''))
        second.set('text', NAME)
        for frame in (SEARCH.replace('text="10-19"', 'text="10-20"', 1),
                      ET.tostring(root, encoding='unicode'),
                      SEARCH.replace('text="地图"', 'text="请先登录"', 1)):
            with self.subTest(frame=hashlib.sha256(frame.encode()).hexdigest()[:8]), TemporaryDirectory() as folder:
                job = self.open_job(folder)
                with patch('workbench_jobs.Adb') as factory:
                    device = factory.return_value.__enter__.return_value
                    device.snapshot.return_value = frame
                    with self.assertRaises(ValueError):
                        job(Event(), lambda _: None)
                    device.run.assert_not_called()
                self.assertEqual(list(Path(folder).glob('app-hotel-*.json')), list(Path(folder).glob('app-hotel-list-*.json')))

    def test_another_clickable_control_over_the_title_prevents_tap(self):
        root = ET.fromstring(SEARCH)
        ET.SubElement(root[0], 'node', {
            'package': 'ctrip.android.view', 'class': 'android.widget.Button', 'bounds': '[900,1700][1000,1780]',
            'text': '关闭', 'clickable': 'true', 'enabled': 'true',
        })
        with TemporaryDirectory() as folder:
            job = self.open_job(folder)
            with patch('workbench_jobs.Adb') as factory:
                device = factory.return_value.__enter__.return_value
                device.snapshot.return_value = ET.tostring(root, encoding='unicode')
                with self.assertRaisesRegex(ValueError, '遮挡'):
                    job(Event(), lambda _: None)
                device.run.assert_not_called()

    def test_foreign_window_over_the_title_prevents_tap(self):
        root = ET.fromstring(SEARCH)
        ET.SubElement(root, 'window-overlay', bounds='[600,1650][1400,2400]')
        with TemporaryDirectory() as folder:
            job = self.open_job(folder)
            with patch('workbench_jobs.Adb') as factory:
                device = factory.return_value.__enter__.return_value
                device.snapshot.return_value = ET.tostring(root, encoding='unicode')
                with self.assertRaisesRegex(ValueError, '遮挡'):
                    job(Event(), lambda _: None)
                device.snapshot.assert_called_once_with(include_window_bounds=True)
                device.run.assert_not_called()

    def test_same_name_without_matching_location_is_not_saved_even_when_count_is_approximate(self):
        mismatched = (DETAIL.replace('text="5722条"', 'text="5000+条"', 1)
                      .replace('抚松长白山国际度假区白云路455号', '白山市某街道100号')
                      .replace('距县中心驾车21.2公里', '距县中心驾车30.2公里'))
        self.assertNotEqual(mismatched, DETAIL)
        with TemporaryDirectory() as folder:
            job = self.open_job(folder)
            with patch('workbench_jobs.Adb') as factory:
                device = factory.return_value.__enter__.return_value
                device.snapshot.side_effect = [SEARCH, mismatched]
                with self.assertRaisesRegex(ValueError, '位置'):
                    job(Event(), lambda _: None)
            self.assertEqual(len(list(Path(folder).glob('app-hotel-*.json'))), 1)

    def test_wrong_destination_is_not_saved(self):
        mismatched = DETAIL.replace('text="5722条"', 'text="5922条"', 1)
        self.assertNotEqual(mismatched, DETAIL)
        with TemporaryDirectory() as folder:
            job = self.open_job(folder)
            with patch('workbench_jobs.Adb') as factory:
                device = factory.return_value.__enter__.return_value
                device.snapshot.side_effect = [SEARCH, mismatched]
                with self.assertRaisesRegex(ValueError, '点评数'):
                    job(Event(), lambda _: None)
                self.assertEqual(device.run.call_count, 1)
            self.assertEqual(list(Path(folder).glob('app-hotel-*.json')), list(Path(folder).glob('app-hotel-list-*.json')))

    def test_request_cannot_select_a_different_saved_hotel_or_escape_the_output(self):
        with TemporaryDirectory() as folder:
            for select in ({'file': '../app-hotel-list-' + '0' * 32 + '.json', 'row': 0},
                           {'file': 'unsaved.json', 'row': 0}):
                with self.assertRaises(ValueError):
                    self.open_job(folder, select)
            with patch('workbench_jobs.Adb') as factory:
                factory.return_value.__enter__.return_value.snapshot.return_value = SEARCH
                report = make_job({'mode': 'app_hotel_list', 'name': LOCATION}, folder, 'adb')(Event(), lambda _: None)
                with self.assertRaisesRegex(ValueError, '名称'):
                    make_job({'mode': 'app_hotel', 'name': NAME,
                              'hotel_list_target': {'file': Path(report['report_file']).name, 'row': 1}}, folder, 'adb')
