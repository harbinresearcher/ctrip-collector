import hashlib
import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock
from xml.etree import ElementTree as ET

from app_search_products import capture_search_products


FIXTURES = Path(__file__).parent / 'fixtures'
FIRST = (FIXTURES / 'app-search-products-yungang.xml').read_text('utf-8')
SECOND = (FIXTURES / 'app-search-products-yungang-second.xml').read_text('utf-8')
QUERY = '云冈石窟'


def set_scroller(xml, scrollable, *, blocked=False):
    root = ET.fromstring(xml)
    listing = next(node for node in root.iter('node') if node.get('class') == 'android.widget.ListView')
    listing.set('scrollable', str(scrollable).lower())
    if blocked:
        feedback = next(node for node in root.iter('node') if node.get('text') == '反馈')
        button = next(node for node in root.iter() if feedback in node)
        button.set('bounds', listing.get('bounds'))
    return ET.tostring(root, encoding='unicode')


def ready_stop():
    stop = Mock(wraps=Event())
    stop.wait.return_value = False
    return stop


class SearchPagingTests(unittest.TestCase):
    def read_output(self, folder):
        reports = list(Path(folder).glob('app-search-products-*.json'))
        self.assertEqual(len(reports), 1)
        self.assertEqual(list(Path(folder).glob('*.part')), [])
        return json.loads(reports[0].read_text('utf-8'))

    def test_default_single_read_keeps_separate_rows_already_visible_in_one_screen(self):
        root = ET.fromstring(FIRST)
        listing = next(node for node in root.iter('node') if node.get('class') == 'android.widget.ListView')
        listing.insert(1, deepcopy(listing[0]))
        device = Mock()
        device.snapshot.return_value = ET.tostring(root, encoding='unicode')
        with TemporaryDirectory() as folder:
            result = capture_search_products(device, folder, QUERY, ready_stop())
            self.assertEqual(result, self.read_output(folder))
        self.assertEqual([row['visible_order'] for row in result['products'] if row['kind'] == 'ticket'], [1, 2])
        self.assertEqual(result['scope'], 'current_search_suggestion_screen')
        device.run.assert_not_called()

    def test_reordered_real_frames_keep_same_quote_and_are_saved_before_swipe(self):
        first = set_scroller(FIRST, True)
        second = set_scroller(SECOND, True)
        with TemporaryDirectory() as folder:
            device = Mock()
            device.snapshot.side_effect = [first, second]

            def verify_checkpoint(*args):
                self.assertEqual(args[:3], ('shell', 'input', 'swipe'))
                self.assertEqual(self.read_output(folder)['pages_read'], 1)

            device.run.side_effect = verify_checkpoint
            result = capture_search_products(device, folder, QUERY, ready_stop(), max_pages=2)
            self.assertEqual(result, self.read_output(folder))
            self.assertFalse(result['complete'])
            self.assertEqual((result['reason'], result['pages_read']), ('page_budget_reached', 2))
            self.assertEqual([page['raw_hash'] for page in result['pages']],
                             [hashlib.sha256(xml.encode()).hexdigest() for xml in (first, second)])
            self.assertEqual(len(result['products']), 4)
            charter = next(row for row in result['products'] if row['kind'] == 'charter')
            self.assertEqual(charter['observations'], [{'screen': 1, 'visible_order': 7},
                                                       {'screen': 2, 'visible_order': 5}])
            device.run.assert_called_once()

    def test_same_product_at_a_different_displayed_price_remains_a_distinct_quote(self):
        device = Mock()
        first = set_scroller(FIRST, True)
        device.snapshot.side_effect = [first, first.replace('￥154 起', '￥155 起')]
        with TemporaryDirectory() as folder:
            result = capture_search_products(device, folder, QUERY, ready_stop(), max_pages=2)
        self.assertEqual([row['price_amount'] for row in result['products'] if row['kind'] == 'tour'],
                         ['154', '155'])

    def test_semantically_repeated_frame_stops_without_claiming_completion(self):
        device = Mock()
        first = set_scroller(FIRST, True)
        device.snapshot.side_effect = [first, first + '\n']
        with TemporaryDirectory() as folder:
            result = capture_search_products(device, folder, QUERY, ready_stop(), max_pages=5)
            self.assertEqual(result, self.read_output(folder))
        self.assertEqual((result['reason'], result['pages_read'], result['complete']), ('repeated_screen', 1, False))
        device.run.assert_called_once()

    def test_search_query_change_and_bad_device_keep_only_the_verified_screen(self):
        first = set_scroller(FIRST, True)
        for next_screen in (first.replace(f'text="{QUERY}"', 'text="东方明珠"', 1), OSError('disconnected')):
            with self.subTest(next_screen=type(next_screen).__name__), TemporaryDirectory() as folder:
                device = Mock()
                device.snapshot.side_effect = [first, next_screen]
                result = capture_search_products(device, folder, QUERY, ready_stop(), max_pages=4)
                self.assertEqual((result['reason'], result['pages_read']), ('partial_read_error', 1))
                self.assertTrue(result['error'])
                self.assertEqual(result, self.read_output(folder))
                device.run.assert_called_once()

    def test_no_swipe_if_list_declines_scrolling_or_overlay_blocks_every_path(self):
        for xml in (set_scroller(FIRST, False), set_scroller(FIRST, True, blocked=True)):
            with TemporaryDirectory() as folder:
                device = Mock()
                device.snapshot.return_value = xml
                result = capture_search_products(device, folder, QUERY, ready_stop(), max_pages=2)
                self.assertEqual((result['reason'], result['pages_read']), ('unscrollable', 1))
                self.assertEqual(result, self.read_output(folder))
                device.run.assert_not_called()

    def test_cancelled_after_swipe_keeps_checkpoint(self):
        device, stop = Mock(), ready_stop()
        device.snapshot.return_value = set_scroller(FIRST, True)
        device.run.side_effect = lambda *_: stop.set()
        stop.wait.side_effect = lambda _: stop.is_set()
        with TemporaryDirectory() as folder:
            result = capture_search_products(device, folder, QUERY, stop, max_pages=4)
            self.assertEqual(result, self.read_output(folder))
        self.assertEqual((result['reason'], result['pages_read']), ('cancelled', 1))
        self.assertNotIn('error', result)
        device.snapshot.assert_called_once()

    def test_screen_budget_validation_runs_before_device_read(self):
        with TemporaryDirectory() as folder:
            for pages in (True, 0, 21, 2.0):
                with self.subTest(pages=pages):
                    device = Mock()
                    with self.assertRaises(ValueError):
                        capture_search_products(device, folder, QUERY, ready_stop(), max_pages=pages)
                    self.assertEqual(device.mock_calls, [])
