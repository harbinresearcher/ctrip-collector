import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from app_search_products import capture_search_products, parse_search_products
from workbench_jobs import make_job


FIXTURES = Path(__file__).parent / 'fixtures'
FIRST = (FIXTURES / 'app-search-products-yungang.xml').read_text('utf-8')
SECOND = (FIXTURES / 'app-search-products-yungang-second.xml').read_text('utf-8')
CHANGBAI = (FIXTURES / 'app-search-products-changbai.xml').read_text('utf-8')
QUERY = '云冈石窟'


class SearchProductTests(unittest.TestCase):
    def test_workbench_bounds_and_forwards_requested_search_pages(self):
        request = {'mode': 'app_search_products', 'name': QUERY}
        for invalid in (0, 21, True, '3'):
            with self.subTest(pages=invalid), self.assertRaises(ValueError):
                make_job({**request, 'search_max_pages': invalid}, '.', 'adb')
        with TemporaryDirectory() as directory, patch('workbench_jobs.Adb') as adb, \
                patch('workbench_jobs.capture_search_products', return_value={'pages_read': 2}) as capture:
            stop = Event()
            job = make_job({**request, 'search_max_pages': 3}, directory, 'adb')
            self.assertEqual(job(stop, lambda _message: None), {'pages_read': 2})
            capture.assert_called_once_with(adb.return_value.__enter__.return_value,
                                            Path(directory).resolve(), QUERY, stop, max_pages=3)

    def test_real_search_suggestions_capture_four_unobstructed_priced_cards(self):
        result = parse_search_products(FIRST, QUERY)
        self.assertFalse(result['complete'])
        self.assertEqual(result['query'], QUERY)
        self.assertEqual(result['raw_hash'], hashlib.sha256(FIRST.encode()).hexdigest())
        products = result['products']
        self.assertEqual([(row['kind'], row['display_price']) for row in products],
                         [('ticket', '门票￥100 起'), ('tour', '￥154 起'),
                          ('charter', '￥150 起'), ('guide', '￥39 起')])
        self.assertEqual([row['visible_order'] for row in products], [1, 5, 7, 8])
        self.assertEqual(products[0]['title'], QUERY)
        self.assertEqual(products[0]['booking_label'], '可订明日')
        self.assertTrue(all(row['starting_from'] and row['unit'] is None for row in products))

    def test_real_clear_lodging_has_same_card_price_and_secondary_line(self):
        result = parse_search_products(CHANGBAI, '长白山西景区')
        lodging = next(row for row in result['products'] if row['kind'] == 'lodging' and row['price_amount'] == '121')
        self.assertIn('有涧·轻奢民宿', lodging['title'])
        self.assertEqual(lodging['display_price'], '￥121 起')
        self.assertIn('5.0分', lodging['details'][0])

    def test_second_real_layout_reorders_products_and_omits_clipped_lodging(self):
        result = parse_search_products(SECOND, QUERY)
        self.assertEqual([(row['kind'], row['price_amount']) for row in result['products']],
                         [('ticket', '100'), ('charter', '150'), ('tour', '154'), ('guide', '39')])

    def test_price_must_come_from_the_visible_price_column_of_the_same_card(self):
        root = ET.fromstring(FIRST)
        price = next(node for node in root.iter('node') if node.get('text') == '￥154 起')
        price.set('package', 'another.app')
        result = parse_search_products(ET.tostring(root, encoding='unicode'), QUERY)
        self.assertEqual([row['kind'] for row in result['products']], ['ticket', 'charter', 'guide'])
        self.assertNotIn('154', [row['price_amount'] for row in result['products']])

    def test_mismatch_or_suggestions_without_prices_dont_produce_a_snapshot(self):
        for xml, query in ((FIRST, '东方明珠'), (FIRST.replace('focused="true"', 'focused="false"'), QUERY)):
            with self.subTest(query=query), self.assertRaises(ValueError):
                parse_search_products(xml, query)
        tree = ET.fromstring(FIRST)
        for node in tree.iter('node'):
            if '￥' in node.get('text', ''):
                node.set('text', '')
        with self.assertRaises(ValueError):
            parse_search_products(ET.tostring(tree, encoding='unicode'), QUERY)

    def test_workbench_and_capture_preserve_json_and_refuse_wrong_device_state(self):
        device = Mock()
        device.snapshot.return_value = FIRST
        device.__enter__ = Mock(return_value=device)
        device.__exit__ = Mock(return_value=False)
        with TemporaryDirectory() as directory, patch('workbench_jobs.Adb', return_value=device):
            job = make_job({'mode': 'app_search_products', 'name': QUERY}, directory, 'adb')
            result = job(Event(), lambda _message: None)
            self.assertEqual(result, json.loads(Path(result['file']).read_text('utf-8')))
            self.assertEqual(result['source_method'], 'android_search_product_snapshot')
            self.assertEqual(len(result['products']), 4)
            self.assertEqual(device.ensure_foreground.call_count, 2)
            with self.assertRaises(ValueError):
                make_job({'mode': 'app_search_products', 'name': QUERY}, directory)
            device.ensure_foreground.side_effect = [None, RuntimeError('changed')]
            with self.assertRaisesRegex(RuntimeError, 'changed'):
                capture_search_products(device, directory, QUERY, Event())
            self.assertEqual(len(list(Path(directory).iterdir())), 1)
