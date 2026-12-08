import csv
import hashlib
import http.client
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image

from workbench_jobs import make_job


VIEWER = (Path(__file__).parent / 'fixtures' / 'hotel-ai-photo-viewer-page-5.xml').read_text(encoding='utf-8')
REQUEST = {'mode': 'app_gallery', 'kind': 'hotel', 'name': '长白山万达锦华度假酒店', 'resource_id': '123',
           'gallery_start_page': 5, 'gallery_display_only': True, 'max_pages': 1}


def screenshot(alternate=False):
    frame = Image.new('RGB', (1440, 3200), 'white')
    frame.paste('green' if alternate else 'blue', (0, 319, 720, 2443))
    frame.paste('yellow', (720, 319, 1440, 2443))
    with io.BytesIO() as buffer:
        frame.save(buffer, format='PNG')
        return buffer.getvalue()


class HotelGalleryDisplayTests(unittest.TestCase):
    def test_workbench_saves_viewer_pixels_without_cache_and_exports_checked_zip(self):
        from hotel_gallery_archive import open_hotel_gallery_display

        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as adb, \
                patch('gallery_entry.cache_snapshot', side_effect=AssertionError('viewer mode must not access cache')), \
                patch('gallery_batch.GalleryCandidateSession', side_effect=AssertionError('viewer mode must not read files')), \
                patch('gallery_batch.read_gallery_screenshot', side_effect=lambda _: screenshot()), \
                patch('gallery_capture.read_gallery_screenshot', side_effect=lambda _: screenshot()):
            device = adb.return_value.__enter__.return_value
            device.snapshot.return_value = VIEWER
            stop = Mock(is_set=lambda: False, wait=lambda _: False)
            result = make_job(REQUEST, folder, 'adb.exe')(stop, Mock())
            self.assertEqual(result['capture_mode'], 'display_only')
            self.assertEqual(result['status'], 'page_limit')
            device.run.assert_not_called()
            with open_hotel_gallery_display(folder, result['run_id']) as stream, ZipFile(stream) as archive:
                report = json.loads(archive.read('manifest.json'))
                page, = report['pages']
                side = archive.read(page['file'])
                self.assertEqual(report['object_key'], 'hotel-123')
                self.assertEqual(report['display_total'], 30)
                self.assertEqual(page['index'], 5)
                self.assertEqual(page['sha256'], hashlib.sha256(side).hexdigest())
                self.assertFalse(report['original_files'])
                footer = page['review_context']
                self.assertEqual((footer['display_author'], footer['stay_month'], footer['room_type']),
                                 ('旅客甲', '2023年12月入住', '锦华高级房-双床'))
                self.assertEqual(footer['text_state'], 'collapsed_preview')
                self.assertEqual(footer['ui_sha256'], hashlib.sha256(VIEWER.encode('utf-8')).hexdigest())
                self.assertTrue(footer['text'].startswith('房间很棒'))
                row, = csv.DictReader(io.StringIO(archive.read('review-context.csv').decode('utf-8-sig')))
                self.assertEqual((row['page'], row['text'], row['photo_sha256']),
                                 ('5', footer['text'], page['sha256']))
                with Image.open(io.BytesIO(side)) as crop:
                    self.assertEqual(crop.size, (1440, 2124))
                    self.assertEqual(crop.getpixel((1, 1)), (0, 0, 255))
            saved = result['pages'][0]['result']
            path = Path(folder) / saved['file']
            path.write_bytes(b'changed' + path.read_bytes()[7:])
            with self.assertRaisesRegex(ValueError, '图片'):
                open_hotel_gallery_display(folder, result['run_id'])

    def test_repeated_crop_is_not_counted_as_a_verified_second_page(self):
        from hotel_gallery_archive import list_hotel_gallery_checkpoints, open_hotel_gallery_display

        next_page = VIEWER.replace('5/30', '6/30')
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as adb, \
                patch('gallery_batch.read_gallery_screenshot', side_effect=lambda _: screenshot()), \
                patch('gallery_capture.read_gallery_screenshot', side_effect=lambda _: screenshot()):
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [VIEWER] * 5 + [next_page] * 4
            stop = Mock(is_set=lambda: False, wait=lambda _: False)
            result = make_job({**REQUEST, 'max_pages': 2}, folder, 'adb.exe')(stop, Mock())
            self.assertEqual([page['result']['status'] for page in result['pages']],
                             ['display_saved', 'display_unverified'])
            with open_hotel_gallery_display(folder, result['run_id']) as stream, ZipFile(stream) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual([page['index'] for page in manifest['pages']], [5, 6])
                self.assertEqual(manifest['unique_image_count'], 1)
                self.assertNotIn('file', manifest['pages'][1])
            checkpoint, = list_hotel_gallery_checkpoints(folder)
            self.assertEqual(checkpoint['confirmed_page'], 5)
            self.assertEqual(checkpoint['run_id'], result['run_id'])

    def test_unstable_footer_does_not_attach_review_text_and_preserves_crop(self):
        from hotel_gallery_archive import open_hotel_gallery_display

        changed = VIEWER.replace('旅客甲', '旅客乙')
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as adb, \
                patch('gallery_batch.read_gallery_screenshot', side_effect=lambda _: screenshot()), \
                patch('gallery_capture.read_gallery_screenshot', side_effect=lambda _: screenshot()):
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [VIEWER, VIEWER, changed, VIEWER, VIEWER]
            stop = Mock(is_set=lambda: False, wait=lambda _: False)
            result = make_job(REQUEST, folder, 'adb.exe')(stop, Mock())
            with open_hotel_gallery_display(folder, result['run_id']) as stream, ZipFile(stream) as archive:
                report = json.loads(archive.read('manifest.json'))
                page, = report['pages']
                self.assertIn(page['file'], archive.namelist())
                self.assertEqual(page['review_context_status'], 'changed')
                self.assertNotIn('review_context', page)

    def test_text_from_the_outer_window_is_excluded(self):
        from xml.etree import ElementTree as ET
        from hotel_gallery_review import visible_gallery_review
        from gallery_layout import viewer_region

        root = ET.fromstring(VIEWER)
        window = root.find('node')
        ET.SubElement(window, 'node', {'package': 'ctrip.android.view', 'text': '无关弹层',
                                      'class': 'android.widget.TextView', 'bounds': '[45,2727][1395,2780]'})
        amended = ET.tostring(root, encoding='unicode')
        result = visible_gallery_review(amended, (5, 30), viewer_region(amended, 'AI优选'))
        self.assertEqual(result['display_author'], '旅客甲')
        self.assertNotIn('无关弹层', result['text'])

    def test_resume_confirms_saved_crop_then_collects_next_page(self):
        from hotel_gallery_archive import open_hotel_gallery_display

        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory, \
                patch('gallery_batch.read_gallery_screenshot', side_effect=lambda _: screenshot()), \
                patch('gallery_capture.read_gallery_screenshot', side_effect=lambda _: screenshot()), \
                patch('gallery_entry.read_gallery_screenshot', create=True, side_effect=lambda _: screenshot()):
            device = factory.return_value.__enter__.return_value
            stop = Mock(is_set=lambda: False, wait=lambda _: False)
            device.snapshot.return_value = VIEWER
            first = make_job(REQUEST, folder, 'adb.exe')(stop, Mock())
            next_page = VIEWER.replace('5/30', '6/30')
            device.snapshot.side_effect = [VIEWER, VIEWER] + [next_page] * 4
            resume = {**REQUEST, 'gallery_start_page': None, 'gallery_resume_run': first['run_id'], 'name': ''}
            with patch('gallery_batch.read_gallery_screenshot', return_value=screenshot(alternate=True)), \
                    patch('gallery_capture.read_gallery_screenshot', return_value=screenshot(alternate=True)):
                resumed = make_job(resume, folder, 'adb.exe')(stop, Mock())
            self.assertEqual([row['index'] for row in resumed['pages']], [6])
            device.run.assert_called_once_with('shell', 'input', 'swipe', '1152', '1381', '288', '1381', '350')
            with open_hotel_gallery_display(folder, resumed['run_id']) as stream, ZipFile(stream) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['resume_from']['run_id'], first['run_id'])
                self.assertEqual(manifest['resume_from']['confirmed_page'], 5)

            from workbench_server import create_server

            with create_server(folder, port=0) as server:
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                url = f"/api/hotel-gallery-series?run={resumed['run_id']}"
                try:
                    conn.request('GET', url)
                    response = conn.getresponse()
                    self.assertEqual(response.status, 200)
                    with ZipFile(io.BytesIO(response.read())) as series:
                        combined = json.loads(series.read('manifest.json'))
                        self.assertEqual(combined['run_ids'], [first['run_id'], resumed['run_id']])
                        self.assertEqual(combined['missing_page_ranges'], [[1, 4], [7, 30]])
                        self.assertEqual(combined['display_verified_pages'], 2)
                        self.assertFalse(combined['display_complete'])
                        self.assertFalse(combined['original_files'])
                        self.assertEqual([(page['index'], page['run_id']) for page in combined['pages']],
                                         [(5, first['run_id']), (6, resumed['run_id'])])
                        self.assertEqual(combined['review_context_pages'], 2)
                        for page in combined['pages']:
                            self.assertEqual(hashlib.sha256(series.read(page['file'])).hexdigest(), page['sha256'])
                    report_file = Path(resumed['report_file'])
                    resumed['resume_from']['sha256'] = '0' * 64
                    report_file.write_text(json.dumps(resumed), encoding='utf-8')
                    conn.request('GET', url)
                    response = conn.getresponse()
                    self.assertEqual(response.status, 404)
                    response.read()
                finally:
                    conn.close()
                    server.shutdown()
                    worker.join(3)

    def test_resume_rejects_a_different_photo_on_the_same_page(self):
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory, \
                patch('gallery_batch.read_gallery_screenshot', side_effect=lambda _: screenshot()), \
                patch('gallery_capture.read_gallery_screenshot', side_effect=lambda _: screenshot()):
            device = factory.return_value.__enter__.return_value
            stop = Mock(is_set=lambda: False, wait=lambda _: False)
            device.snapshot.return_value = VIEWER
            first = make_job(REQUEST, folder, 'adb.exe')(stop, Mock())
            changed = Image.new('RGB', (1440, 3200), 'black')
            data = io.BytesIO()
            changed.save(data, format='PNG')
            resume = {**REQUEST, 'gallery_start_page': None, 'gallery_resume_run': first['run_id']}
            with patch('gallery_entry.read_gallery_screenshot', create=True, return_value=data.getvalue()):
                with self.assertRaisesRegex(ValueError, '图片.*不一致'):
                    make_job(resume, folder, 'adb.exe')(stop, Mock())
            device.run.assert_not_called()
            self.assertEqual(len(list(Path(folder).glob('gallery-run-*.json'))), 1)

    def test_continuous_gallery_links_batches_and_stops_at_end_or_unverified_page(self):
        from gallery_capture import gallery_position
        from hotel_gallery_archive import open_hotel_gallery_series

        for total, expected in ((6, 'end_reached'), (8, 'page_unverified')):
            with (self.subTest(total=total), TemporaryDirectory() as folder,
                  patch('workbench_app_jobs.Adb') as factory):
                device = factory.return_value.__enter__.return_value
                position = 5

                def snapshot():
                    xml = VIEWER.replace('5/30', f'{position}/{total}').replace('AI优选 30', f'AI优选 {total}')
                    self.assertEqual(gallery_position(xml, 'AI优选'), (position, total))
                    return xml

                def swipe(*args):
                    nonlocal position
                    self.assertEqual(args[:3], ('shell', 'input', 'swipe'))
                    position += 1

                first, next_photo = screenshot(), screenshot(alternate=True)

                def read_photo(_):
                    return next_photo if position == 6 and total == 6 else first

                device.snapshot.side_effect = snapshot
                device.run.side_effect = swipe
                stop = Mock(is_set=lambda: False, wait=lambda _: False)
                with (patch('gallery_batch.read_gallery_screenshot', side_effect=read_photo),
                      patch('gallery_capture.read_gallery_screenshot', side_effect=read_photo),
                      patch('gallery_entry.read_gallery_screenshot', side_effect=read_photo)):
                    result = make_job({**REQUEST, 'gallery_to_end': True}, folder, 'adb.exe')(stop, Mock())
                device.run.assert_called_once()
                self.assertEqual(result['continuous_stop'], expected)
                self.assertEqual(result['continuous_batches'], 2)
                self.assertEqual(result['continuous_saved_pages'], 2 if total == 6 else 1)
                self.assertEqual(len(list(Path(folder).glob('gallery-run-*.json'))), 2)
                with open_hotel_gallery_series(folder, result['run_id']) as stream, ZipFile(stream) as archive:
                    manifest = json.loads(archive.read('manifest.json'))
                    self.assertEqual([page['index'] for page in manifest['pages']], [5, 6])
                    self.assertEqual(manifest['missing_page_ranges'],
                                     [[1, 4]] if total == 6 else [[1, 4], [6, 8]])

    def test_continuous_gallery_keeps_last_batch_if_resume_check_fails(self):
        with (TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory,
              patch('gallery_batch.read_gallery_screenshot', return_value=screenshot()),
              patch('gallery_capture.read_gallery_screenshot', return_value=screenshot()),
              patch('gallery_entry.read_gallery_screenshot', return_value=screenshot(alternate=True))):
            device = factory.return_value.__enter__.return_value
            device.snapshot.return_value = VIEWER
            stop = Mock(is_set=lambda: False, wait=lambda _: False)
            result = make_job({**REQUEST, 'gallery_to_end': True}, folder, 'adb.exe')(stop, Mock())
            device.run.assert_not_called()
            self.assertEqual(result['continuous_stop'], 'resume_unverified')
            self.assertEqual(result['continuous_saved_pages'], 1)
            self.assertTrue(Path(result['report_file']).is_file())
            self.assertEqual(len(list(Path(folder).glob('gallery-run-*.json'))), 1)

    def test_continuous_gallery_can_stop_between_batches(self):
        frame = screenshot()
        with (TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory,
              patch('gallery_batch.read_gallery_screenshot', return_value=frame),
              patch('gallery_capture.read_gallery_screenshot', return_value=frame)):
            device = factory.return_value.__enter__.return_value
            device.snapshot.return_value = VIEWER
            stop = Event()

            def emit(message):
                if message.startswith('已读取第'):
                    stop.set()

            result = make_job({**REQUEST, 'gallery_to_end': True}, folder, 'adb.exe')(stop, emit)
            device.run.assert_not_called()
            self.assertEqual(result['continuous_stop'], 'cancelled')
            self.assertEqual(result['continuous_saved_pages'], 1)
            self.assertEqual(len(list(Path(folder).glob('gallery-run-*.json'))), 1)

    def test_display_option_rejects_incompatible_request(self):
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as adb:
            for change in ({'gallery_display_only': 'yes'}, {'gallery_display_fallback': True},
                           {'gallery_to_end': 'true'}, {'gallery_to_end': True, 'gallery_display_only': False}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    make_job({**REQUEST, **change}, folder, 'adb.exe')
            adb.assert_not_called()
