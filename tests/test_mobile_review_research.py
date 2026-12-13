import csv
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from core import parse_reviews
from mobile_review_research import open_mobile_review_research
from mobile_scoped_store import MobileScopedStore


FIXTURES = Path(__file__).parent / 'fixtures'
CASES = (
    ('hotel', '长白山万达锦华度假酒店', 'hotel-comments2.xml'),
    ('sight', '长白山西景区', 'ctrip-comments.xml'),
    ('restaurant', '琼州糟粕醋·海南酸汤火锅', 'restaurant-review-live-lingshui.xml'),
    ('shopping', '比斯特上海购物村', 'shopping-review-full-text-archived.xml'),
)
RUN = '20261204T084936-875c15'
RAW = f'raw/{RUN}/00000.xml'


def unpack(folder):
    with open_mobile_review_research(folder, RUN) as archive:
        data = archive.read()
    with ZipFile(io.BytesIO(data)) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        review = manifest['reviews']
        sample = archive.read(review['file']) if 'file' in review else b''
        return data, manifest, sample, set(archive.namelist())


def save_sample(folder, kind, place, fixture, *, final=True):
    review = parse_reviews((FIXTURES / fixture).read_bytes(), kind)[0]
    store = MobileScopedStore(folder, kind, '123')
    try:
        store.save(place, [{**review, 'content': '更早的独立点评'}], 'raw/earlier.xml')
        store.start_run(RUN, place)
        observed = {}
        store.save(place, [review], RAW, observed_keys=observed, run_id=RUN)
        if final:
            store.finish_run(RUN, 'target_reached')
            return store.export(run_id=RUN, observed_keys=observed), review
        return None, review
    finally:
        store.close()


def save_report(folder, kind, place, **overrides):
    report = {
        'run_id': RUN, 'kind': kind, 'object_id': '123', 'place': place, 'reason': 'target_reached',
        'identity_verification': 'screen_title_name_only', 'identity_id_verified': False,
        'target': 1, 'screens': 1,
        'csv': 'unrelated/accumulated.csv',
        'sampling_context': {'selected_filter': '全部', 'sort_order': '最新',
                             'observations': [{'selected_filter': '全部', 'visible_filters': [
                                 {'label': '全部', 'display_count': '2'}]}]},
        'review_count_check': {'scope': 'current_run_fingerprints_vs_app_filter_label',
                               'state': 'compared_display_only', 'filter': '全部', 'display_total': 2,
                               'display_count_labels': ['2'], 'current_run_unique': 1},
    }
    (folder / f'report-{RUN}.json').write_text(json.dumps({**report, **overrides}, ensure_ascii=False),
                                               encoding='utf-8')


class MobileReviewResearchTests(unittest.TestCase):
    def test_original_exact_run_sample_and_reproducible_archive_for_each_kind(self):
        for kind, place, fixture in CASES:
            with self.subTest(kind=kind), TemporaryDirectory() as tmp:
                folder = Path(tmp)
                original, expected = save_sample(folder, kind, place, fixture)
                save_report(folder, kind, place)
                originals = [original, folder / 'reviews.sqlite3', folder / f'report-{RUN}.json']
                hashes = [hashlib.sha256(path.read_bytes()).hexdigest() for path in originals]
                archive, manifest, sample, names = unpack(folder)
                self.assertEqual(archive, unpack(folder)[0])
                self.assertEqual(hashes, [hashlib.sha256(path.read_bytes()).hexdigest() for path in originals])
                self.assertEqual((manifest['kind'], manifest['run_id'], manifest['status']), (kind, RUN, 'finalized'))
                self.assertEqual(manifest['report_status'], 'matched')
                self.assertEqual(manifest['sampling_context'], {'selected_filter': '全部', 'sort_order': '最新'})
                self.assertEqual(manifest['coverage']['display_count_gap'], 1)
                self.assertFalse(manifest['complete'])
                self.assertEqual(manifest['reviews']['source'], 'original_sample_csv')
                self.assertEqual(manifest['reviews']['sha256'], hashlib.sha256(sample).hexdigest())
                self.assertEqual(sample, original.read_bytes())
                self.assertEqual(names, {'manifest.json', 'reviews.csv'})
                self.assertEqual([row['content'] for row in csv.DictReader(io.StringIO(sample.decode('utf-8-sig')))],
                                 [expected['content']])

    def test_bogus_membership_and_wrong_report_are_never_used_as_evidence(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            kind, place, fixture = CASES[3]
            original, expected = save_sample(folder, kind, place, fixture)
            original.write_bytes(original.read_bytes().replace(RAW.encode(), b'raw/earlier.xml'))
            save_report(folder, kind, place, reason='screen_budget_reached')
            _, manifest, sample, _ = unpack(folder)
            self.assertEqual(manifest['report_status'], 'mismatch')
            self.assertEqual(manifest['coverage']['state'], 'unknown')
            self.assertEqual(manifest['reviews']['original_sample_status'], 'mismatch')
            self.assertEqual(manifest['reviews']['source'], 'recovered_committed_rows')
            self.assertEqual([row['content'] for row in csv.DictReader(io.StringIO(sample.decode('utf-8-sig')))],
                             [expected['content']])

    def test_interrupted_run_recovers_committed_rows_and_never_claims_completion(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            save_sample(folder, *CASES[0], final=False)
            _, manifest, sample, _ = unpack(folder)
            self.assertEqual(manifest['status'], 'unfinalized')
            self.assertIsNone(manifest['stop_reason'])
            self.assertFalse(manifest['complete'])
            self.assertEqual(manifest['reviews']['source'], 'recovered_committed_rows')
            self.assertEqual(manifest['reviews']['rows_in_csv'], 1)
            self.assertTrue(sample)

    def test_image_order_tracks_the_recovered_csv_when_an_earlier_item_is_missing(self):
        kind, place, fixture = CASES[0]
        reviews = [parse_reviews((FIXTURES / name).read_bytes(), kind)[0]
                   for name in ('hotel-comments.xml', fixture)]
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            store = MobileScopedStore(folder, kind, '123')
            try:
                store.start_run(RUN, place)
                observed = {}
                store.save(place, reviews, RAW, observed_keys=observed, run_id=RUN)
                first, second = observed
                store.finish_run(RUN, 'target_reached')
                with store.db:
                    store.db.execute('DELETE FROM reviews_scoped WHERE key=?', (first,))
            finally:
                store.close()
            with io.BytesIO() as frame:
                Image.new('RGB', (8, 8), 'blue').save(frame, format='PNG')
                contents = frame.getvalue()
            filename = f'hotel-review-thumbnails-{RUN}.zip'
            item = {'file': 'thumbnails/00002-0001.png', 'sample_order': 2, 'review_key': second,
                    'screen': 2, 'crop_bounds': [10, 10, 18, 18], 'sha256': hashlib.sha256(contents).hexdigest()}
            evidence = {'run_id': RUN, 'source': 'hotel_review_display_crops', 'original_files': False,
                        'sample_csv': f'hotel-sample-{RUN}.csv', 'thumbnails': [item]}
            with ZipFile(folder / filename, 'w') as archive:
                archive.writestr('manifest.json', json.dumps(evidence))
                archive.writestr(item['file'], contents)
            save_report(folder, kind, place, review_thumbnails={'archive': filename, 'saved_count': 1})
            _, report, sample, _ = unpack(folder)
            self.assertEqual(report['reviews']['source'], 'recovered_committed_rows')
            review, = csv.DictReader(io.StringIO(sample.decode('utf-8-sig')))
            cropped, = report['review_images']['items']
            self.assertEqual((cropped['review_key'], cropped['sample_order']), (review['key'], int(review['run_order'])))
            self.assertEqual((review['key'], review['run_order']), (second, '1'))

    def test_oversize_sample_is_excluded_explicitly(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            save_sample(folder, *CASES[1])
            with patch('mobile_review_research.MAX_REVIEW_CSV_BYTES', 64):
                _, manifest, _, names = unpack(folder)
            self.assertEqual(names, {'manifest.json'})
            self.assertEqual(manifest['reviews']['status'], 'bundle_size_limit')
            self.assertEqual(manifest['reviews']['rows_in_csv'], 0)

    def test_overview_skips_out_of_range_observations_and_preserves_approximate_counts(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            kind, place, fixture = CASES[1]
            save_sample(folder, kind, place, fixture)
            observations = [{'screen': screen, 'visible_filters': [
                {'label': '全部', 'display_count_text': '4.3w', 'display_count': 43000}]}
                for screen in [1, 2, True, None]]
            save_report(folder, kind, place, screens=1, sampling_context={'observations': observations})
            data, manifest, _, _ = unpack(folder)
            with ZipFile(io.BytesIO(data)) as archive:
                table = archive.read('review-overview.csv')
            row, = csv.DictReader(io.StringIO(table.decode('utf-8-sig')))
            self.assertEqual((row['screen'], row['display_value']), ('1', '4.3w'))
            self.assertEqual(row['run_id'], RUN)
            self.assertEqual(manifest['overview_table']['rows'], 1)
            for limit in (16, 64, 100):
                with self.subTest(limit=limit), patch('mobile_review_research.MAX_REVIEW_CSV_BYTES', limit):
                    _, limited, _, names = unpack(folder)
                    self.assertNotIn('review-overview.csv', names)
                    self.assertEqual(limited['overview_table']['status'], 'size_limit')
                    self.assertEqual(limited['visible_all_count_labels'], ['4.3w'])

    def test_restaurant_filter_counts_keep_changes_without_asserting_selection(self):
        from xml.etree import ElementTree as ET
        from mobile_review_context import read_review_context
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            kind, place, fixture = CASES[2]
            save_sample(folder, kind, place, fixture)
            context = read_review_context(ET.parse(FIXTURES / fixture).getroot(), kind)
            extra = {'visible_filters': [{'label': '好评', 'display_count': '99'},
                                         {'label': '内部路径', 'display_count': 2},
                                         {'label': [], 'display_count': 12},
                                         {'label': '差评', 'display_count': True}]}
            save_report(folder, kind, place, screens=2, sampling_context={'observations': [
                dict(context, screen=1), dict(extra, screen=2)]})
            data, manifest, _, _ = unpack(folder)
            with ZipFile(io.BytesIO(data)) as archive:
                table = archive.read('review-overview.csv')
            self.assertEqual(manifest['overview_table']['sha256'], hashlib.sha256(table).hexdigest())
            rows = list(csv.DictReader(io.StringIO(table.decode('utf-8-sig'))))
            self.assertEqual(len(rows), 4)
            self.assertEqual([(r['screen'], r['display_value']) for r in rows if r['label'] == '好评'],
                             [('1', '98'), ('2', '99')])
            self.assertEqual(manifest['visible_filter_counts'],
                             {'全部': ['99'], '视频/图片': ['74'], '好评': ['98', '99']})
            self.assertIsNone(manifest['coverage']['app_display_total'])

    def test_visible_all_tab_labels_are_retained_when_selection_cannot_be_proven(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            kind, place, fixture = CASES[1]
            save_sample(folder, kind, place, fixture)
            save_report(folder, kind, place, sampling_context={
                'selected_filter': None, 'sort_order': None,
                'observations': [{'selected_filter': None, 'visible_filters': [
                    {'label': '全部', 'display_count': 43000, 'display_count_text': '4.3w'},
                    {'label': '好评', 'display_count': '12'},
                ]}],
            })
            _, manifest, _, _ = unpack(folder)
            self.assertEqual(manifest['visible_all_count_labels'], ['4.3w'])
            self.assertEqual(manifest['visible_filter_counts'], {'全部': ['4.3w'], '好评': ['12']})
            self.assertEqual(manifest['coverage']['reason'], 'all_filter_unverified')
            self.assertIsNone(manifest['coverage']['app_display_total'])

    def test_invalid_and_unknown_run_ids_fail_closed(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                open_mobile_review_research(tmp, '../report')
            with self.assertRaises(LookupError):
                open_mobile_review_research(tmp, RUN)
