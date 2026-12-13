import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from mobile_sight_queue import save_sight_queue
from sight_queue_detail import valid_ticket
from sight_queue_ai_export import read_sight_queue_ai_report
from sight_queue_research import json_bytes
from test_sight_queue_gallery_export import FIRST, download, write_gallery
from test_workbench_sight_queue_ai_export import ai_queue, local_http, write_summary
from test_workbench_sight_queue_research import get_bundle, save_review


def set_detail(queue, item):
    snapshot = {
        **{key: item[key] for key in ('name', 'object_ref', 'object_id')},
        'kind': 'sight',
        'queue_id': queue['queue_id'],
        'source_channel': 'android_ui_snapshot',
        'identity_verification': 'screen_title_and_exact_address',
        'serialized_tree_sha256': 'a' * 64,
        'captured_at': '2026-12-02T01:00:00+00:00',
        'address_text': item['address'],
        'opening_texts': ['09:00 开放'],
        'price_texts': ['门票¥190起'],
        'ticket_categories': ['门票'],
        'booking_conditions_visible': ['需提前预约'],
        'policy_status': 'not_visible',
        'complete': False,
        'limitations': ['仅当前屏幕'],
        'ticket_cards': [],
        'review_display': {'score_text': '4.7', 'scale_text': '/5', 'count_text': '18万条点评'},
    }
    item['detail_snapshot'] = {'status': 'saved', 'snapshot': snapshot}
    return snapshot


class QueueDetailExportTests(unittest.TestCase):
    def test_download_includes_exact_snapshot_and_marks_unsaved_details(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = ai_queue(folder, 4, 9, 2, 8, 6)
            saved, pending, unverified, oversized, legacy = queue['items']
            snapshot = set_detail(queue, saved)
            snapshot['notice_display'] = '公告：闭馆公告'
            legacy_card = dict(title='成人票', display_price='¥98', booking_conditions=[], badges=[], sold_label=None)
            offered = dict(legacy_card, struck_price='¥180', discount_label='已优惠82')
            self.assertTrue(valid_ticket(legacy_card))
            self.assertFalse(valid_ticket(dict(offered, discount_label=82)))
            self.assertFalse(valid_ticket(dict(offered, unknown='x')))
            self.assertFalse(valid_ticket(dict(offered, category='游览'), categorized=True))
            snapshot['ticket_cards'] = [legacy_card, offered]
            pending['detail_snapshot'] = {'status': 'not_observed'}
            unverified['detail_snapshot'] = {'status': 'unverified'}
            oversized['detail_snapshot'] = {'status': 'snapshot_too_large'}
            save_sight_queue(folder, queue)

            with local_http(folder) as connection:
                response, raw = get_bundle(connection, queue)
                self.assertEqual(response.status, 200)
                _, repeated = get_bundle(connection, queue)
                self.assertEqual(repeated, raw)

            with ZipFile(io.BytesIO(raw)) as bundle:
                result = json.loads(bundle.read('manifest.json'))
                first, second, third, fourth, fifth = result['items']
                self.assertEqual(fifth['object_ref'], legacy['object_ref'])
                self.assertNotIn('detail', fifth)
                self.assertEqual(second['detail'], {'status': 'not_observed'})
                self.assertEqual(third['detail'], {'status': 'unverified'})
                self.assertEqual(fourth['detail'], {'status': 'snapshot_too_large'})
                detail = first['detail']
                self.assertEqual(detail['status'], 'included')
                self.assertEqual(detail['file'], 'details/sight-4.json')
                self.assertEqual(bundle.namelist(), [detail['file'], 'review-coverage.csv', 'manifest.json'])
                data = bundle.read(detail['file'])
                self.assertEqual(detail['captured_at'], snapshot['captured_at'])
                self.assertEqual(detail['bytes'], len(data))
                self.assertEqual(detail['sha256'], hashlib.sha256(data).hexdigest())
                self.assertEqual(json.loads(data), snapshot)

    def test_keeps_review_and_ai_before_details_and_details_before_gallery(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            queue = ai_queue(root, 4, 9, 2)
            detail_item, review_item, ai_item = queue['items']
            snapshot = set_detail(queue, detail_item)
            write_gallery(root, queue, detail_item, FIRST)
            detail_item['gallery_runs'] = [FIRST]
            review, _ = save_review(root, review_item, '20261202T011000-abcdef', '应保留的点评')
            summary = write_summary(root, queue, ai_item, 'b' * 32)
            ai = read_sight_queue_ai_report(root, queue['queue_id'], ai_item, summary.name)
            save_sight_queue(root, queue)
            primary_bytes = review.stat().st_size + len(json_bytes(ai))

            for extra, detail_status in ((0, 'bundle_size_limit'), (len(json_bytes(snapshot)), 'included')):
                with self.subTest(detail_status=detail_status):
                    with patch('sight_queue_research.MAX_BUNDLE_BYTES', primary_bytes + extra):
                        raw = download(root, queue)
                    with ZipFile(io.BytesIO(raw)) as bundle:
                        result = json.loads(bundle.read('manifest.json'))
                        detail_entry, review_entry, ai_entry = result['items']
                        self.assertEqual(bundle.read(review_entry['review']['file']), review.read_bytes())
                        self.assertEqual(bundle.read(ai_entry['ai_summary']['file']), json_bytes(ai))
                        self.assertEqual(detail_entry['detail']['status'], detail_status)
                        self.assertEqual(detail_entry['gallery']['runs'][0]['status'], 'bundle_size_limit')
                        self.assertEqual('details/sight-4.json' in bundle.namelist(), detail_status == 'included')
