import csv
import hashlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image, ImageDraw

from core import parse_reviews
from mobile_review_research import open_mobile_review_research
from mobile_scoped_store import MobileScopedStore
from runner import collect, shopping_review_screen
from sight_review_replay import replay_app_reviews
from workbench_jobs import make_job
from workbench_preview import read_scoped_mobile_preview
from workbench_result_files import open_review_thumbnails


FIXTURE = Path(__file__).parent / 'fixtures' / 'shopping-review-full-text-archived.xml'
NAME = '比斯特上海购物村'


def shopping_row(root):
    name, scroll, _ = shopping_review_screen(root)
    if name != NAME:
        raise AssertionError('购物点评页名称无法核对')
    row, = parse_reviews(ET.tostring(scroll, encoding='unicode'), 'shopping')
    return row


class ShoppingReviewVisibleMediaTests(unittest.TestCase):
    def test_counts_the_matched_card_square_tiles_excluding_neighboring_and_clipped_images(self):
        archived = ET.parse(FIXTURE).getroot()
        row = shopping_row(archived)
        self.assertEqual(row['card_fields']['media_tiles_visible'], 3)
        self.assertNotIn('photo_count_display', row['card_fields'])

        _, scroll, _ = shopping_review_screen(archived)
        _, matched = (node for node in scroll[0] if node.get('class') == 'android.widget.HorizontalScrollView')
        # The neighboring review has three complete images and a clipped fourth.
        # Its media must never affect the matched review's evidence.
        matched.set('visible-to-user', 'false')
        self.assertNotIn('media_tiles_visible', shopping_row(archived)['card_fields'])
        matched.set('visible-to-user', 'true')
        matched[0][0][0].set('bounds', '[42,1474][367,1670]')
        self.assertEqual(shopping_row(archived)['card_fields']['media_tiles_visible'], 2)

    def test_normal_collection_persists_count_and_keeps_it_after_an_observation_without_tiles(self):
        device = Mock()
        device.snapshot.return_value = FIXTURE.read_text(encoding='utf-8')
        with TemporaryDirectory() as folder:
            report = collect(device, 'shopping', NAME, folder, limit=1, max_swipes=1, object_id='4444')
            with Path(report['sample_csv']).open(encoding='utf-8-sig', newline='') as stream:
                first, = csv.DictReader(stream)
            self.assertEqual(first['media_tiles_visible'], '3')
            self.assertEqual(first['photo_count_display'], '')

            row = shopping_row(ET.parse(FIXTURE).getroot())
            row['card_fields'].pop('media_tiles_visible')
            store = MobileScopedStore(folder, 'shopping', '4444')
            try:
                self.assertEqual(store.save(NAME, [row], 'later.xml'), 0)
                with store.export().open(encoding='utf-8-sig', newline='') as stream:
                    saved, = csv.DictReader(stream)
                self.assertEqual(saved['media_tiles_visible'], '3')
            finally:
                store.close()
            preview, = read_scoped_mobile_preview(folder)['items']
            self.assertEqual(preview['card_fields']['media_tiles_visible'], 3)
        device.run.assert_not_called()

    def test_workbench_crops_only_media_from_the_matched_shopping_review(self):
        boxes = [(42, 1474, 367, 1799), (378, 1474, 703, 1799), (713, 1474, 1038, 1799)]
        frame = Image.new('RGB', (1080, 2400), 'white')
        draw = ImageDraw.Draw(frame)
        # A non-flat area from an adjacent review must never be attributed to this review.
        draw.rectangle((42, 369, 366, 500), fill='magenta')
        for (left, top, right, bottom), color in zip(boxes, ('navy', 'green', 'orange'), strict=True):
            draw.rectangle((left, top, right - 1, (top + bottom) // 2), fill=color)
        with io.BytesIO() as png:
            frame.save(png, format='PNG')
            payload = png.getvalue()
        request = {'mode': 'app_reviews', 'kind': 'shopping', 'name': NAME, 'resource_id': '4444',
                   'limit': 1, 'max_swipes': 1, 'save_review_thumbnails': True}
        with (TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory,
              patch('hotel_review_thumbnails.read_gallery_screenshot', return_value=payload) as screenshot):
            device = factory.return_value.__enter__.return_value
            device.snapshot.return_value = FIXTURE.read_text(encoding='utf-8')
            result = make_job(request, folder, 'adb.exe')(Event(), Mock())
            screenshot.assert_called_once_with(device)
            self.assertEqual(result['review_thumbnails']['saved_count'], 3)
            with Path(result['sample_csv']).open(encoding='utf-8-sig', newline='') as stream:
                row, = csv.DictReader(stream)
            stream, download = open_review_thumbnails(folder, {'status': 'finished', 'result': result},
                                                       result['run_id'])
            self.assertEqual(download, 'shopping-review-thumbnails.zip')
            with stream, ZipFile(stream) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['source'], 'shopping_review_display_crops')
                self.assertEqual(manifest['sample_csv'], Path(result['sample_csv']).name)
                self.assertFalse(manifest['original_files'])
                items = manifest['thumbnails']
                self.assertEqual([tuple(item['crop_bounds']) for item in items], boxes)
                for item, box in zip(items, boxes, strict=True):
                    self.assertEqual((item['review_key'], item['sample_order']), (row['key'], int(row['run_order'])))
                    crop = archive.read(item['file'])
                    self.assertEqual(hashlib.sha256(crop).hexdigest(), item['sha256'])
                    with Image.open(io.BytesIO(crop)) as picture:
                        self.assertEqual(picture.tobytes(), frame.crop(box).tobytes())
                source_files = {name: archive.read(name) for name in archive.namelist()}

            with open_mobile_review_research(folder, result['run_id']) as stream, ZipFile(stream) as research:
                metadata = json.loads(research.read('manifest.json'))
                self.assertEqual(research.read('reviews.csv'), Path(result['sample_csv']).read_bytes())
                media = metadata['review_images']
                self.assertEqual((media['status'], media['included_count']), ('included', 3))
                self.assertFalse(media['original_files'])
                for item, original in zip(media['items'], items, strict=True):
                    self.assertEqual((item['review_key'], item['sample_order']), (row['key'], int(row['run_order'])))
                    self.assertEqual(research.read(item['file']), source_files[original['file']])

            source_files[items[0]['file']] += b'changed'
            with ZipFile(Path(folder) / result['review_thumbnails']['archive'], 'w') as damaged:
                for name, data in source_files.items():
                    damaged.writestr(name, data)
            with open_mobile_review_research(folder, result['run_id']) as stream, ZipFile(stream) as research:
                metadata = json.loads(research.read('manifest.json'))
                self.assertEqual((metadata['review_images']['status'], metadata['review_images']['included_count']),
                                 ('partial', 2))
                self.assertEqual(research.read('reviews.csv'), Path(result['sample_csv']).read_bytes())
            device.run.assert_not_called()

    def test_offline_replay_recovers_media_count_from_the_historical_page(self):
        with TemporaryDirectory() as folder:
            source = 'raw/20261125T055855-869f98/00004.xml'
            raw = Path(folder) / source
            raw.parent.mkdir(parents=True)
            raw.write_bytes(FIXTURE.read_bytes())
            old_row = shopping_row(ET.parse(FIXTURE).getroot())
            old_row['card_fields'].pop('media_tiles_visible', None)
            store = MobileScopedStore(folder, 'shopping', '4444')
            try:
                store.save(NAME, [old_row], source)
            finally:
                store.close()
            result = replay_app_reviews(folder, Event(), lambda _: None, kinds=['shopping'])
            with Path(result['csv']).open(encoding='utf-8-sig', newline='') as stream:
                recovered, = csv.DictReader(stream)
            self.assertEqual(recovered['media_tiles_visible'], '3')
            self.assertEqual(recovered['photo_count_display'], '')
            self.assertEqual(json.loads(recovered['field_evidence_sources'])['media_tiles_visible'], source)

    def test_offline_replay_follows_saved_media_source_when_the_text_was_unchanged(self):
        with TemporaryDirectory() as folder:
            source = 'raw/20261125T055855-869f98/00004.xml'
            raw = Path(folder) / source
            raw.parent.mkdir(parents=True)
            raw.write_bytes(FIXTURE.read_bytes())
            first = raw.with_name('00003.xml')
            root = ET.parse(raw).getroot()
            _, scroll, _ = shopping_review_screen(root)
            _, carousel = (node for node in scroll[0] if node.get('class') == 'android.widget.HorizontalScrollView')
            carousel.set('visible-to-user', 'false')
            ET.ElementTree(root).write(first, encoding='utf-8')

            row = shopping_row(ET.parse(raw).getroot())
            first_row = shopping_row(root)
            self.assertEqual(first_row['raw_texts'], row['raw_texts'])
            self.assertNotIn('media_tiles_visible', first_row['card_fields'])
            store = MobileScopedStore(folder, 'shopping', '4444')
            try:
                store.save(NAME, [first_row], first.relative_to(folder).as_posix())
                store.save(NAME, [row], source)
                self.assertEqual(store.db.execute('SELECT COUNT(*) FROM reviews_scoped_observations').fetchone(), (1,))
            finally:
                store.close()

            result = replay_app_reviews(folder, Event(), lambda _: None, kinds=['shopping'])
            with Path(result['csv']).open(encoding='utf-8-sig', newline='') as stream:
                recovered, = csv.DictReader(stream)
            self.assertEqual(recovered['media_tiles_visible'], '3')
            self.assertEqual(json.loads(recovered['field_evidence_sources'])['media_tiles_visible'], source)
