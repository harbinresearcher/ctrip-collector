import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from workbench_jobs import make_job


FIXTURES = Path(__file__).parent / 'fixtures'
LIVE_ARCHIVE = FIXTURES / 'sight-native-media-panel.xml'
REQUEST = {'mode': 'sight_native_media', 'name': ' 东方明珠 '}


class SightNativeMediaWorkbenchTests(unittest.TestCase):
    def test_saved_app_media_panel_uses_its_own_inventory_entry(self):
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            device = adb.return_value.__enter__.return_value
            xml = LIVE_ARCHIVE.read_text('utf-8')
            device.snapshot.return_value = xml
            job = make_job(REQUEST, Path(folder), 'test-adb', adb_serial='emulator-test')
            result = job(Event(), lambda _: None)

            self.assertEqual(device.ensure_foreground.call_count, 2)
            device.snapshot.assert_called_once_with()
            device.run.assert_not_called()
            self.assertEqual(result['source_method'], 'android_sight_native_media_snapshot')
            self.assertEqual(result['name'], '东方明珠')
            self.assertEqual(result['raw_hash'], hashlib.sha256(xml.encode('utf-8')).hexdigest())
            self.assertIn('官方图片', result['primary_category_labels'])
            self.assertFalse(result['complete'])
            report = Path(result['file'])
            self.assertEqual(report.parent, Path(folder).resolve())
            self.assertEqual(json.loads(report.read_text('utf-8')), result)
            inventory = make_job({'mode': 'coverage'}, Path(folder))(Event(), lambda _: None)['android']
            self.assertEqual(len(inventory['sight_native_media']), 1)
            self.assertEqual(inventory['sight_native_media'][0]['visible_photo_tile_count'], 2)
            self.assertEqual(inventory['sight_ai_summaries'], [])

    def test_wrong_title_and_cancelled_snapshot_leave_no_report(self):
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            output = Path(folder)
            device = adb.return_value.__enter__.return_value
            xml = LIVE_ARCHIVE.read_text('utf-8')
            device.snapshot.return_value = xml
            job = make_job({**REQUEST, 'name': '另一景点'}, output, 'test-adb')
            with self.assertRaises(ValueError):
                job(Event(), lambda _: None)
            self.assertEqual(list(output.glob('sight-native-media-*')), [])

            stop = Event()

            def cancel_during_read():
                stop.set()
                return xml

            device.snapshot.side_effect = cancel_during_read
            self.assertEqual(make_job(REQUEST, output, 'test-adb')(stop, lambda _: None)['reason'], 'cancelled')
            self.assertEqual(list(output.glob('sight-native-media-*')), [])
