import csv
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from core import Store, parse_reviews
from mobile_scoped_store import MobileScopedStore
import sight_review_replay


FIXTURES = Path(__file__).parent / 'fixtures'
SIGHT = ('长白山西景区', 'ctrip-comments.xml', '20261018T111713-2a6a4f')
RESTAURANT = ('琼州糟粕醋·海南酸汤火锅(清水湾东榕环球美食店)', 'restaurant-review-live-lingshui.xml',
              '20261126T020159-574b79')
SHOPPING = ('比斯特上海购物村', 'shopping-review-full-text-archived.xml', '20261125T055855-869f98')
HOTEL = ('长白山万达锦华度假酒店', 'hotel-comments2.xml', '20261019T041653-614150')


def archive_screen(folder, kind, fixture, screen='00000.xml'):
    place, filename, run_id = fixture
    xml = (FIXTURES / filename).read_text(encoding='utf-8')
    file = Path('raw') / run_id / screen
    (folder / file).parent.mkdir(parents=True, exist_ok=True)
    (folder / file).write_text(xml, encoding='utf-8')
    return place, file.as_posix(), parse_reviews(xml, kind)[0]


def save_legacy(folder, kind, place, source, row):
    store = Store(folder)
    try:
        store.save(kind, place, [row], source)
    finally:
        store.close()


def replay(folder, kinds):
    result = sight_review_replay.replay_app_reviews(folder, Event(), lambda _: None, kinds=kinds)
    with Path(result['csv']).open(encoding='utf-8-sig', newline='') as stream:
        return result, list(csv.DictReader(stream))


class AppReviewReplayTests(unittest.TestCase):
    def test_recheck_old_fold_flags_without_changing_database(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            place, source, row = archive_screen(folder, 'sight', SIGHT)
            self.assertFalse(row['has_expand'])
            store = MobileScopedStore(folder, 'sight', '42')
            try:
                store.save(place, [dict(row, has_expand=True)], source)
                store.save(place, [dict(row, content='unmatched', has_expand=True)], source)
            finally:
                store.close()
            db = folder / 'reviews.sqlite3'
            before = db.read_bytes()
            result, rows = replay(folder, ('sight',))
            self.assertEqual([r['archive_fold'] for r in rows], ['not_seen', 'unknown'])
            self.assertEqual(result['archive_fold_counts'], {'not_seen': 1, 'unknown': 1})
            self.assertEqual(before, db.read_bytes())


    def test_selected_real_archives_use_separate_card_readers_and_leave_inputs_read_only(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sources = []
            for kind, fixture in (('sight', SIGHT), ('restaurant', RESTAURANT), ('shopping', SHOPPING)):
                place, source, row = archive_screen(folder, kind, fixture)
                save_legacy(folder, kind, place, source, row)
                sources.append(folder / source)
            database = folder / 'reviews.sqlite3'
            hashes = {file: hashlib.sha256(file.read_bytes()).digest() for file in [database, *sources]}
            result, rows = replay(folder, ('sight', 'restaurant', 'shopping'))
            self.assertEqual({file: hashlib.sha256(file.read_bytes()).digest() for file in hashes}, hashes)
            self.assertEqual(result['source_method'], 'android_review_evidence_replay')
            self.assertRegex(Path(result['csv']).name, r'^app-review-replay-[a-f0-9]{32}\.csv$')
            self.assertFalse(result['complete'])
            self.assertEqual(result['matched_reviews'], 3)
            self.assertEqual(result['rows_by_kind'], {'sight': 1, 'restaurant': 1, 'shopping': 1})
            by_kind = {row['kind']: row for row in rows}
            self.assertEqual(by_kind['sight']['photo_count_display'], '4')
            self.assertEqual(by_kind['restaurant']['full_text_entry_observed'], 'True')
            self.assertEqual(by_kind['shopping']['shopping_product_score'], '5')
            self.assertEqual(by_kind['shopping']['full_text_entry_observed'], 'True')
            self.assertEqual(by_kind['shopping']['archive_fold'], 'observed')
            shopping_fields = json.loads(by_kind['shopping']['field_evidence_sources'])
            self.assertEqual(shopping_fields['shopping_product_score'],
                             f'raw/{SHOPPING[2]}/00000.xml')
            self.assertNotIn('room_type', shopping_fields)
            self.assertEqual(by_kind['sight']['full_text_entry_observed'], '')
            self.assertNotIn('author', rows[0])
            self.assertNotIn('raw_texts', rows[0])
            result, rows = replay(folder, ('shopping',))
            self.assertEqual(result['kinds'], ['shopping'])
            self.assertEqual([row['kind'] for row in rows], ['shopping'])

    def test_sight_full_text_entry_backfills_from_real_archived_card(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            fixture = ('云冈石窟', 'sight-review-live-yungang.xml', '20261126T020159-574b79')
            place, source, row = archive_screen(folder, 'sight', fixture)
            row['has_expand'] = False  # older parsing did not recognize this label
            save_legacy(folder, 'sight', place, source, row)
            result, rows = replay(folder, ('sight',))
            self.assertEqual(result['matched_reviews'], 1)
            self.assertEqual(rows[0]['travel_type'], '其他出游')
            self.assertEqual(rows[0]['helpful_count_display'], '1')
            self.assertEqual(rows[0]['photo_count_display'], '')
            self.assertEqual(rows[0]['full_text_entry_observed'], 'True')
            self.assertEqual(json.loads(rows[0]['field_evidence_sources'])['full_text_entry_observed'], source)

    def test_identical_card_under_a_different_named_object_is_not_replayed(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _, source, row = archive_screen(folder, 'shopping', SHOPPING)
            save_legacy(folder, 'shopping', '另一个购物地点', source, row)
            result, rows = replay(folder, ('shopping',))
            self.assertEqual(result['matched_reviews'], 0)
            self.assertEqual(rows[0]['evidence_status'], 'title_mismatch')
            self.assertEqual(rows[0]['shopping_product_score'], '')
            self.assertEqual(rows[0]['field_evidence_sources'], '')

    def test_hotel_reply_recovered_only_from_adjacent_screen_inside_report(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            fixture = HOTEL[0], 'hotel-comments.xml', HOTEL[2]
            place, source, row = archive_screen(folder, 'hotel', fixture)
            save_legacy(folder, 'hotel', place, source, row)
            _, second, _ = archive_screen(folder, 'hotel', HOTEL, '00001.xml')
            report = folder / f'report-{HOTEL[2]}.json'
            for screens in (1, 2):
                report.write_text(json.dumps({'run_id': HOTEL[2], 'kind': 'hotel', 'place': place,
                                              'screens': screens}), encoding='utf8')
                result, rows = replay(folder, ('hotel',))
                self.assertEqual(len(rows), 1)
                self.assertEqual(result['evidence_screens_read'], screens)
                if screens == 1:
                    self.assertEqual(rows[0]['hotel_reply'], '')
            self.assertTrue(rows[0]['hotel_reply'].startswith('尊敬的宾客'))
            self.assertEqual(json.loads(rows[0]['field_evidence_sources'])['hotel_reply'], second)
            self.assertEqual(rows[0]['evidence_sources'], source + ' | ' + second)

    def test_scoped_tail_needs_next_page_link_in_same_run(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            place, _, run_id = HOTEL
            _, source, row = archive_screen(folder, 'hotel', (place, 'hotel-comments.xml', run_id))
            _, second, other = archive_screen(folder, 'hotel', HOTEL, '00001.xml')
            store = MobileScopedStore(folder, 'hotel', '123')
            try:
                store.start_run(run_id, place)
                store.save(place, [row], source, observed_keys={}, run_id=run_id)
                result, rows = replay(folder, ('hotel',))
                self.assertEqual(result['evidence_screens_read'], 1)
                self.assertEqual(rows[0]['hotel_reply'], '')
                store.save(place, [other], second, observed_keys={}, run_id=run_id)
                store.finish_run(run_id, 'target_reached')
            finally:
                store.close()
            result, rows = replay(folder, ('hotel',))
            self.assertEqual(result['matched_reviews'], 2)
            self.assertEqual(result['replayed_field_counts']['hotel_reply'], 1)
            by_content = {item['content']: item for item in rows}
            self.assertTrue(by_content[row['content']]['hotel_reply'].startswith('尊敬的宾客'))
            self.assertEqual(by_content[other['content']]['hotel_reply'], '')

    def test_hotel_legacy_card_requires_matching_archive_report_and_distinguishes_identity(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            place, source, row = archive_screen(folder, 'hotel', HOTEL)
            save_legacy(folder, 'hotel', place, source, row)
            run_id = HOTEL[2]
            report = folder / f'report-{run_id}.json'
            for metadata in ({}, {'place': '另一酒店'}, {'screens': 0}):
                with self.subTest(metadata=metadata):
                    if metadata:
                        report.write_text(json.dumps({'run_id': run_id, 'kind': 'hotel', 'place': place,
                                                      'screens': 1, **metadata}), encoding='utf-8')
                    result, rows = replay(folder, ('hotel',))
                    self.assertEqual(result['matched_reviews'], 0)
                    self.assertEqual(rows[0]['evidence_status'], 'archive_binding_missing')
                    self.assertEqual(rows[0]['room_type'], '')
            report.write_text(json.dumps({'run_id': run_id, 'kind': 'hotel', 'place': place, 'screens': 1}),
                              encoding='utf-8')
            result, rows = replay(folder, ('hotel',))
            self.assertEqual(result['matched_reviews'], 1)
            self.assertEqual(result['status_counts'], {'matched_archive_run': 1})
            self.assertEqual(rows[0]['room_type'], '锦华高级房-双床')
            self.assertEqual(rows[0]['media_tiles_visible'], '3')

    def test_hotel_scoped_card_uses_the_matching_committed_local_run(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            place, source, row = archive_screen(folder, 'hotel', HOTEL)
            run_id = HOTEL[2]
            store = MobileScopedStore(folder, 'hotel', '123')
            try:
                store.start_run(run_id, place)
                store.save(place, [row], source, observed_keys={}, run_id=run_id)
                store.finish_run(run_id, 'target_reached')
            finally:
                store.close()
            other = MobileScopedStore(folder, 'hotel', '456')
            try:
                other.save(place, [row], source)
            finally:
                other.close()
            result, rows = replay(folder, ('hotel',))
            by_id = {row['object_id']: row for row in rows}
            self.assertEqual(result['matched_reviews'], 1)
            self.assertEqual(by_id['123']['evidence_status'], 'matched_archive_run')
            self.assertEqual(by_id['456']['evidence_status'], 'archive_binding_missing')
            self.assertEqual(by_id['456']['travel_type'], '')

    def test_hotel_later_observation_accepts_a_six_digit_screen_number(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            place, source, row = archive_screen(folder, 'hotel', HOTEL, '100000.xml')
            run_id = HOTEL[2]
            store = MobileScopedStore(folder, 'hotel', '123')
            try:
                store.start_run(run_id, place)
                seen = {}
                store.save(place, [row], f'raw/{run_id}/99999.xml', observed_keys=seen, run_id=run_id)
                store.save(place, [{**row, 'raw_texts': row['raw_texts'][:-1]}], source,
                           observed_keys=seen, run_id=run_id)
            finally:
                store.close()
            result, rows = replay(folder, ('hotel',))
            self.assertEqual(result['status_counts'], {'matched_archive_run': 1})
            self.assertEqual(rows[0]['evidence_sources'], source)
            self.assertEqual(json.loads(rows[0]['field_evidence_sources'])['room_type'], source)

    def test_selecting_unsupported_or_empty_review_types_fails_before_opening_storage(self):
        with TemporaryDirectory() as tmp:
            for kinds in ((), ('flight',), ('sight', 'sight'), ('sight', []), 'sight'):
                with self.subTest(kinds=kinds):
                    with self.assertRaises(ValueError):
                        sight_review_replay.replay_app_reviews(tmp, Event(), lambda _: None, kinds=kinds)
