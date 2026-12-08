import csv
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image, ImageDraw

from core import parse_reviews
from mobile_review_research import open_mobile_review_research
from mobile_scoped_store import MobileScopedStore
from sight_review_replay import replay_app_reviews
from workbench_jobs import make_job


FIXTURES = Path(__file__).parent / 'fixtures'
BOXES = [(45, 1621, 613, 2384), (629, 1621, 1004, 1995), (629, 2011, 1004, 2384)]


class SightReviewMediaTests(unittest.TestCase):
    def test_historical_mosaic_keeps_complete_carousel_tiles_in_their_review(self):
        full = (FIXTURES / 'ctrip-comments3.xml').read_bytes()
        rows = parse_reviews(full, 'sight', locate_media=True)
        matched, = [row for row in rows if row.get('media_tile_bounds')]
        self.assertEqual(matched['media_tile_bounds'], BOXES)
        self.assertEqual(matched['card_fields']['media_tiles_visible'], 3)
        self.assertEqual(len(rows), 2)

        clipped = parse_reviews((FIXTURES / 'ctrip-comments2.xml').read_bytes(), 'sight', locate_media=True)
        review, = clipped
        self.assertEqual(review['media_tile_bounds'], [(629, 2392, 1004, 2765)])

    def test_research_zip_matches_sight_tiles_to_csv_and_excludes_center_only_placeholder(self):
        xml = (FIXTURES / 'ctrip-comments3.xml').read_text(encoding='utf-8')
        frame = Image.new('RGB', (1440, 3200), 'white')
        draw = ImageDraw.Draw(frame)
        for left, top, right, bottom in BOXES[:2]:
            draw.rectangle((left, top, right - 1, (top + bottom) // 2), fill='navy')
        draw.rectangle((741, 2123, 890, 2271), fill='orange')
        with io.BytesIO() as image:
            frame.save(image, format='PNG')
            png = image.getvalue()
        with (TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory,
              patch('hotel_review_thumbnails.read_gallery_screenshot', return_value=png) as screenshot):
            device = factory.return_value.__enter__.return_value
            device.snapshot.return_value = xml
            request = {'mode': 'app_reviews', 'kind': 'sight', 'name': '长白山西景区', 'resource_id': '123',
                       'limit': 2, 'max_swipes': 1, 'save_review_thumbnails': True}
            report = make_job(request, folder, 'adb.exe')(Event(), Mock())
            screenshot.assert_called_once_with(device)
            device.run.assert_not_called()
            self.assertEqual(report['identity_verification'], 'screen_title_name_only')
            self.assertEqual(report['review_thumbnails']['saved_count'], 2)
            with open_mobile_review_research(folder, report['run_id']) as stream, ZipFile(stream) as research:
                manifest = json.loads(research.read('manifest.json'))
                items = manifest['review_images']['items']
                self.assertEqual([tuple(item['crop_bounds']) for item in items], BOXES[:2])
                rows = {row['key']: row for row in csv.DictReader(
                    io.StringIO(research.read('reviews.csv').decode('utf-8-sig')))}
                for item, box in zip(items, BOXES[:2], strict=True):
                    row = rows[item['review_key']]
                    self.assertEqual((item['sample_order'], row['media_tiles_visible']), (int(row['run_order']), '3'))
                    with Image.open(io.BytesIO(research.read(item['file']))) as image:
                        self.assertEqual(image.tobytes(), frame.crop(box).tobytes())

    def test_replay_backfills_visible_media_count_from_the_old_review_frame(self):
        xml = (FIXTURES / 'ctrip-comments3.xml').read_text(encoding='utf-8')
        row, = [item for item in parse_reviews(xml, 'sight') if 'media_tiles_visible' in item['card_fields']]
        row['card_fields'].pop('media_tiles_visible')
        with TemporaryDirectory() as folder:
            source = 'raw/20261126T131913-e4ad81/00000.xml'
            path = Path(folder) / source
            path.parent.mkdir(parents=True)
            path.write_text(xml, encoding='utf-8')
            store = MobileScopedStore(folder, 'sight', '123')
            try:
                store.save('长白山西景区', [row], source)
            finally:
                store.close()
            report = replay_app_reviews(folder, Event(), lambda _: None, kinds=['sight'])
            with Path(report['csv']).open(encoding='utf-8-sig', newline='') as stream:
                recovered, = csv.DictReader(stream)
            self.assertEqual(recovered['media_tiles_visible'], '3')
            self.assertEqual(json.loads(recovered['field_evidence_sources'])['media_tiles_visible'], source)
