import csv
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from xml.etree import ElementTree as ET

from core import parse_reviews
from mobile_scoped_store import MobileScopedStore
from runner import collect
from workbench_preview import read_scoped_mobile_preview


FIXTURE = Path(__file__).parent / 'fixtures' / 'shopping-review-full-text-archived.xml'
NAME = '比斯特上海购物村'


class ShoppingReviewFullTextTests(unittest.TestCase):
    def test_archived_card_keeps_visible_body_with_full_text_flag(self):
        row, = parse_reviews(FIXTURE.read_text('utf-8'), 'shopping', locate_expansion=True)
        self.assertTrue(row['has_expand'])
        self.assertEqual(row['content'], '归档正文已脱敏，保留布局用于回归验证。')
        self.assertEqual(row['body_control'], ('全文', (42, 1310, 173, 1410)))
        self.assertNotIn('body_control', parse_reviews(FIXTURE.read_text('utf-8'), 'shopping')[0])

    def test_store_retains_equal_text_confirmed_after_expanding_the_same_review(self):
        row, = parse_reviews(FIXTURE.read_text('utf-8'), 'shopping')
        with TemporaryDirectory() as folder:
            store = MobileScopedStore(folder, 'shopping', '4444')
            try:
                store.save(NAME, [row], 'before.xml')
                self.assertTrue(store.save_expansion(row, {**row, 'has_expand': False}, 'after.xml'))
                self.assertTrue(store.save_expansion(row, {**row, 'has_expand': False}, 'repeated.xml'))
                record = store.db.execute('SELECT source FROM reviews_scoped_expansions').fetchone()
                self.assertEqual(record[0], 'after.xml')
                self.assertEqual(store.count(), 1)
                with store.export().open(encoding='utf-8-sig', newline='') as stream:
                    saved, = csv.DictReader(stream)
                self.assertEqual(saved['content'], saved['expanded_content'])
            finally:
                store.close()
            preview, = read_scoped_mobile_preview(folder)['items']
            self.assertTrue(preview['expanded_content_observed'])

    def test_replays_the_same_shopping_review_after_expand_without_duplicate(self):
        before = FIXTURE.with_name('shopping-review-before-expand.xml').read_text('utf-8')
        after = FIXTURE.with_name('shopping-review-after-expand.xml').read_text('utf-8')
        device = Mock()
        device.snapshot.side_effect = [before, before, after]
        stop = Mock(is_set=lambda: False, wait=lambda _: False)
        with TemporaryDirectory() as folder:
            report = collect(device, 'shopping', NAME, folder, limit=1, max_swipes=0, object_id='4444',
                             expand_reviews=True, refresh=True, stop=stop)
            self.assertEqual(report['review_expansion'], {'accepted': 1, 'attempted': 1, 'unverified': 0})
            self.assertEqual(report['identity_verification'], 'screen_title_name_only')
            self.assertEqual(report['count'], 1)
            device.run.assert_called_once_with('shell', 'input', 'tap', '107', '1192')
            raw = Path(folder) / 'raw' / report['run_id'] / '00000-expanded.xml'
            self.assertEqual(raw.read_text('utf-8'), after)
            with Path(report['sample_csv']).open(encoding='utf-8-sig', newline='') as stream:
                row, = csv.DictReader(stream)
            self.assertEqual(len(row['expanded_content']), 168)
            self.assertEqual(row['expanded_content'], row['content'])

    def test_expansion_stops_without_saving_text_if_the_shopping_title_changes(self):
        before = FIXTURE.with_name('shopping-review-before-expand.xml').read_text('utf-8')
        after = FIXTURE.with_name('shopping-review-after-expand.xml').read_text('utf-8')
        device = Mock()
        device.snapshot.side_effect = [before, before, after.replace(NAME, '另一家购物地点')]
        stop = Mock(is_set=lambda: False, wait=lambda _: False)
        with TemporaryDirectory() as folder:
            report = collect(device, 'shopping', NAME, folder, limit=1, max_swipes=0, object_id='4444',
                             expand_reviews=True, stop=stop)
            self.assertEqual(report['count'], 1)
            self.assertEqual(report['reason'], 'error')
            self.assertEqual(report['review_expansion']['accepted'], 0)
            with Path(report['sample_csv']).open(encoding='utf-8-sig', newline='') as stream:
                row, = csv.DictReader(stream)
            self.assertEqual(row['expanded_content'], '')

    def test_hidden_shopping_scroll_does_not_expose_a_tap_target(self):
        root = ET.parse(FIXTURE.with_name('shopping-review-before-expand.xml')).getroot()
        parents = {child: node for node in root.iter('node') for child in node}
        marker = next(node for node in root.iter('node') if node.get('text') == '全文')
        scroll = parents[parents[parents[parents[marker]]]]
        self.assertEqual(scroll.get('class'), 'android.widget.ScrollView')
        scroll.set('visible-to-user', 'false')
        row, = parse_reviews(ET.tostring(root, encoding='unicode'), 'shopping', locate_expansion=True)
        self.assertNotIn('body_control', row)

    def test_unrelated_or_unusable_controls_do_not_mark_a_card(self):
        xml = FIXTURE.read_text('utf-8')
        for attribute, value in (
            ('enabled', 'false'), ('visible-to-user', 'false'), ('clickable', 'false'),
            ('bounds', '[42,1330][173,1430]'), ('package', 'other.app'),
        ):
            with self.subTest(attribute=attribute, value=value):
                root = ET.fromstring(xml)
                parents = {child: node for node in root.iter() for child in node}
                marker = next(node for node in root.iter('node') if node.get('text') == '全文')
                parents[marker].set(attribute, value)
                row, = parse_reviews(ET.tostring(root, encoding='unicode'), 'shopping')
                self.assertFalse(row['has_expand'])

    def test_existing_app_collection_exports_flag_without_touching_the_control(self):
        device = Mock()
        device.snapshot.return_value = FIXTURE.read_text('utf-8')
        with TemporaryDirectory() as folder:
            report = collect(device, 'shopping', NAME, folder, limit=1, max_swipes=1, object_id='4444')
            self.assertEqual(report['reason'], 'target_reached')
            with Path(report['sample_csv']).open(encoding='utf-8-sig', newline='') as stream:
                row, = csv.DictReader(stream)
            self.assertEqual(row['has_expand'], '1')
            self.assertEqual(row['expanded_content'], '')
        device.run.assert_not_called()

    def test_reobserved_entry_is_visible_in_csv_and_preview_without_rewriting_the_initial_flag(self):
        row, = parse_reviews(FIXTURE.read_text('utf-8'), 'shopping')
        with TemporaryDirectory() as folder:
            store = MobileScopedStore(folder, 'shopping', '4444')
            try:
                store.save(NAME, [{**row, 'has_expand': False}], 'older.xml')
                store.save(NAME, [row], 'current.xml')
                with store.export().open(encoding='utf-8-sig', newline='') as stream:
                    saved, = csv.DictReader(stream)
                self.assertEqual(saved['has_expand'], '0')
                self.assertEqual(saved['full_text_entry_observed'], 'True')
            finally:
                store.close()
            preview, = read_scoped_mobile_preview(folder)['items']
            self.assertFalse(preview['has_expand'])
            self.assertTrue(preview['card_fields']['full_text_entry_observed'])
