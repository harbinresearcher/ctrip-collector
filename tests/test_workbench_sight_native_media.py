import hashlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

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

    def test_crop_export_avoids_the_real_panels_footer_and_tile_overlay(self):
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            device = adb.return_value.__enter__.return_value
            device.snapshot.return_value = LIVE_ARCHIVE.read_text('utf-8')
            frame = Image.new('RGB', (1080, 2400), 'black')
            bands = ([32, 1948, 529, 2027], [550, 1948, 894, 2027])
            for left, top, right, bottom in bands:
                frame.paste('navy', (left, top, (left + right) // 2, bottom))
                frame.paste('yellow', ((left + right) // 2, top, right, bottom))
            frame.paste('red', (79, 2101, 1001, 2248))
            frame.paste('red', (902, 1909, 1049, 2056))
            png = io.BytesIO()
            frame.save(png, 'PNG')
            with patch('sight_gallery_thumbnails.read_gallery_screenshot', return_value=png.getvalue()):
                result = make_job({**REQUEST, 'save_native_media_crops': True}, Path(folder), 'test-adb')(
                    Event(), lambda _: None)

            device.run.assert_not_called()
            self.assertEqual(result['photo_crops']['saved_count'], 2)
            self.assertEqual(device.snapshot.call_count, 2)
            with ZipFile(Path(folder) / result['photo_crops']['archive']) as bundle:
                manifest = json.loads(bundle.read('manifest.json'))
                self.assertEqual(manifest['raw_hash'], result['raw_hash'])
                self.assertFalse(manifest['original_files'])
                self.assertEqual([entry['crop_bounds'] for entry in manifest['photos']], list(bands))
                for entry in manifest['photos']:
                    self.assertTrue(entry['partial_tile'])
                    data = bundle.read(entry['file'])
                    self.assertEqual(hashlib.sha256(data).hexdigest(), entry['sha256'])
                    with Image.open(io.BytesIO(data)) as photo:
                        left, top, right, bottom = entry['crop_bounds']
                        self.assertEqual(photo.size, (right - left, bottom - top))
                        self.assertNotIn((255, 0, 0), photo.get_flattened_data())

            coverage = make_job({'mode': 'coverage'}, Path(folder))(Event(), lambda _: None)['android']
            entry, = coverage['sight_native_media']
            self.assertEqual(entry['crop_run_id'], result['run_id'])
            self.assertEqual(entry['saved_crop_count'], 2)
            (Path(folder) / result['photo_crops']['archive']).unlink()
            coverage = make_job({'mode': 'coverage'}, Path(folder))(Event(), lambda _: None)['android']
            self.assertNotIn('crop_run_id', coverage['sight_native_media'][0])

    def test_changed_screen_keeps_catalog_but_never_publishes_crops(self):
        with TemporaryDirectory() as folder, patch('workbench_jobs.Adb') as adb:
            device = adb.return_value.__enter__.return_value
            xml = LIVE_ARCHIVE.read_text('utf-8')
            device.snapshot.side_effect = [xml, xml.replace('东方明珠', '另一景点')]
            png = io.BytesIO()
            Image.new('RGB', (1080, 2400), 'green').save(png, 'PNG')
            with patch('sight_gallery_thumbnails.read_gallery_screenshot', return_value=png.getvalue()):
                result = make_job({**REQUEST, 'save_native_media_crops': True}, Path(folder), 'test-adb')(
                    Event(), lambda _: None)
            self.assertEqual(result['photo_crops'], {'status': 'screen_changed', 'saved_count': 0})
            self.assertEqual(result['visible_photo_tile_count'], 2)
            self.assertFalse(list(Path(folder).glob('*.zip*')))
            self.assertTrue(Path(result['file']).is_file())

    def test_crop_option_must_be_boolean(self):
        with TemporaryDirectory() as folder, self.assertRaisesRegex(ValueError, '裁图'):
            make_job({**REQUEST, 'save_native_media_crops': 'true'}, Path(folder), 'test-adb')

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
