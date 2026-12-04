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
