"""Queue detail snapshots keep the actual checked App detail separate from reviews."""

import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from mobile_sight_queue import create_sight_queue, load_sight_queue, save_sight_queue
from workbench_jobs import make_job


FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-detail-ticket.xml'
NAME = '长白山西景区'
ADDRESS = '白山市抚松县松江河镇松天线'


def queue_setup(folder, address=ADDRESS, name=NAME):
    entry = {'object_ref': 'sight-136039', 'object_id': '136039', 'name': name,
             'address': address, 'identity_evidence': 'sight-136039-object.json'}
    return create_sight_queue(folder, [entry], limit=5, max_swipes=4)


def run_queue(folder, queue):
    request = {'mode': 'app_sight_queue', 'queue_id': queue['queue_id']}
    return make_job(request, folder, 'adb.exe')(Event(), Mock())


class SightQueueDetailCaptureTests(unittest.TestCase):
    def test_verified_modern_detail_preserves_visible_tours_and_filters_on_queue_reload(self):
        from sight_queue_detail import capture_queue_detail

        xml = FIXTURE.with_name('sight-detail-review-notes-tab.xml').read_text('utf-8')
        with TemporaryDirectory() as folder:
            queue = queue_setup(folder, '吉林省白山市抚松县松天线', '长白山雾凇漂流风景区')
            item = queue['items'][0]
            item['detail_snapshot'] = capture_queue_detail(xml, queue['queue_id'], item)
            self.assertEqual(item['detail_snapshot']['status'], 'saved')
            save_sight_queue(folder, queue)
            saved = load_sight_queue(folder, queue['queue_id'])['items'][0]['detail_snapshot']['snapshot']
            self.assertEqual(saved['admission_texts'], ['需购票', '门票¥228起'])
            self.assertIn('更多日期', saved['booking_filters'])
            self.assertEqual(saved['shelf_tour_cards'][0]['title'], '长白山冬季雾凇漂流')
            self.assertIsNone(saved['shelf_tour_cards'][0]['display_price'])
            item['detail_snapshot']['snapshot']['shelf_tour_cards'][0]['category'] = 6
            with self.assertRaises(ValueError):
                save_sight_queue(folder, queue)

    def test_real_detail_kept_when_reviews_fail_and_retry_preserves_first_observation(self):
        xml = FIXTURE.read_text(encoding='utf-8')
        with TemporaryDirectory() as folder, patch('app_sight_queue_jobs.Adb'), \
                patch('app_sight_queue_jobs.open_sight_reviews') as navigate, \
                patch('app_sight_queue_jobs.collect') as collect:
            queue = queue_setup(folder)

            def open_then_stop(*args, **kwargs):
                kwargs['on_detail'](xml)
                raise RuntimeError('测试点评页未加载')

            navigate.side_effect = open_then_stop
            first = run_queue(folder, queue)
            self.assertEqual(first['reason'], 'needs_attention')
            collect.assert_not_called()
            saved = load_sight_queue(folder, queue['queue_id'])['items'][0]['detail_snapshot']
            self.assertEqual(saved['status'], 'saved')
            detail = saved['snapshot']
            self.assertEqual((detail['queue_id'], detail['object_ref']), (queue['queue_id'], 'sight-136039'))
            self.assertEqual(detail['address_text'], ADDRESS)
            self.assertEqual(detail['identity_verification'], 'screen_title_and_exact_address')
            self.assertEqual(detail['serialized_tree_sha256'], hashlib.sha256(xml.encode('utf-8')).hexdigest())
            self.assertEqual(detail['review_display']['count_text'], '1097条点评')
            self.assertEqual(detail['ticket_cards'][0]['display_price'], '¥190起')
            self.assertTrue(detail['opening_texts'])
            self.assertFalse(detail['complete'])
            self.assertNotIn('raw_hash', detail)

            def open_for_retry(*args, **kwargs):
                self.assertIsNone(kwargs['on_detail'])
                return 'opened'

            navigate.side_effect = open_for_retry
            collect.return_value = {'reason': 'target_reached', 'count': 5}
            result = run_queue(folder, queue)
            self.assertEqual(result['reason'], 'queue_recorded')
            self.assertEqual(load_sight_queue(folder, queue['queue_id'])['items'][0]['detail_snapshot'], saved)

    def test_weaker_navigation_can_continue_reviews_without_binding_ambiguous_detail(self):
        xml = FIXTURE.read_text(encoding='utf-8')
        with TemporaryDirectory() as folder, patch('app_sight_queue_jobs.Adb'), \
                patch('app_sight_queue_jobs.open_sight_reviews') as navigate, \
                patch('app_sight_queue_jobs.collect', return_value={'reason': 'target_reached', 'count': 5}):
            queue = queue_setup(folder, address='抚松')
            navigate.side_effect = lambda *args, **kwargs: (kwargs['on_detail'](xml) or 'opened')
            self.assertEqual(run_queue(folder, queue)['reason'], 'queue_recorded')
            item = load_sight_queue(folder, queue['queue_id'])['items'][0]
            self.assertEqual(item['detail_snapshot'], {'status': 'unverified'})
            self.assertEqual(item['status'], 'recorded')

    def test_direct_review_entry_leaves_detail_unobserved(self):
        with TemporaryDirectory() as folder, patch('app_sight_queue_jobs.Adb'), \
                patch('app_sight_queue_jobs.open_sight_reviews', return_value='opened'), \
                patch('app_sight_queue_jobs.collect', return_value={'reason': 'target_reached', 'count': 5}):
            queue = queue_setup(folder)
            self.assertEqual(run_queue(folder, queue)['reason'], 'queue_recorded')
            item = load_sight_queue(folder, queue['queue_id'])['items'][0]
            self.assertEqual(item['detail_snapshot'], {'status': 'not_observed'})

    def test_hidden_exact_street_does_not_bind_to_queue(self):
        from sight_queue_detail import capture_queue_detail

        root = ET.parse(FIXTURE).getroot()
        street = next(node for node in root.iter('node') if node.get('text') == ADDRESS)
        street.set('visible-to-user', 'false')
        with TemporaryDirectory() as folder:
            queue = queue_setup(folder)
            record = capture_queue_detail(ET.tostring(root, encoding='unicode'), queue['queue_id'], queue['items'][0])
            self.assertEqual(record, {'status': 'unverified'})

    def test_cannot_persist_foreign_queue_snapshot_or_unbounded_fields(self):
        with TemporaryDirectory() as folder:
            queue = queue_setup(folder)
            item = queue['items'][0]
            item['detail_snapshot'] = {'status': 'saved', 'snapshot': {'queue_id': '0' * 32}}
            with self.assertRaises(ValueError):
                save_sight_queue(folder, queue)
            item['detail_snapshot'] = {'status': 'unverified', 'raw': '<hierarchy/>'}
            with self.assertRaises(ValueError):
                save_sight_queue(folder, queue)
