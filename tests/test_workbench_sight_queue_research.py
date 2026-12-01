import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from mobile_scoped_store import MobileScopedStore
from mobile_sight_queue import save_sight_queue
from test_workbench_sight_queue_ai_export import ai_queue, local_http, write_summary


def save_review(folder, item, run_id, content, *, finish=True):
    store = MobileScopedStore(folder, 'sight', item['object_id'])
    observed = {}
    row = {'author': '样本用户', 'date': '2025-06-08', 'date_kind': 'review_date', 'rating': '5.0',
           'content': content, 'has_expand': False, 'raw_texts': [content]}
    try:
        store.start_run(run_id, item['name'])
        store.save(item['name'], [row], 'device-trace/sample.xml', observed_keys=observed, run_id=run_id)
        if finish:
            path = store.export(run_id=run_id, observed_keys=observed)
            store.finish_run(run_id, 'target_reached')
            item.update(status='recorded', attempt_run_id=run_id,
                        result={'run_id': run_id, 'sample_csv_count': 1, 'reason': 'target_reached',
                                'count': store.count()})
            return path, row
    finally:
        store.close()
    item.update(status='running', attempt_run_id=run_id)


def get_bundle(connection, queue):
    connection.request('GET', f"/api/sight-queue-research?queue={queue['queue_id']}")
    response = connection.getresponse()
    raw = response.read()
    return response, raw


class SightQueueResearchTests(unittest.TestCase):
    def test_frozen_review_ai_and_pending_objects_are_accounted_for(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = ai_queue(folder, 4, 9, 2)
            saved, interrupted, pending = queue['items']
            run_id = '20261201T011000-abcdef'
            path, row = save_review(folder, saved, run_id, '本次评价')
            original = path.read_bytes()
            write_summary(folder, queue, saved, 'a' * 32)
            report = {'run_id': run_id, 'kind': 'sight', 'object_id': '4', 'place': saved['name'],
                      'identity_verification': 'screen_title_name_only', 'identity_id_verified': False,
                      'sampling_context': {'selected_filter': '全部', 'sort_order': '最新',
                                           'observations': ['C:/private/sampling.xml']},
                      'review_count_check': {'current_run_unique': 1, 'state': 'compared_display_only',
                                             'display_total': 12, 'display_count_labels': ['12条点评']}}
            (Path(folder) / f'report-{run_id}.json').write_text(
                json.dumps(report, ensure_ascii=False), encoding='utf-8')
            save_review(folder, interrupted, '20261201T012000-abcdef', '已入库但未导出', finish=False)
            queue['reason'] = 'needs_attention'
            save_sight_queue(folder, queue)

            with local_http(folder) as connection:
                response, first = get_bundle(connection, queue)
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader('Content-Type'), 'application/zip')
                self.assertEqual(response.getheader('Content-Disposition'),
                                 f'attachment; filename="sight-queue-research-{queue["queue_id"]}.zip"')
                self.assertEqual(int(response.getheader('Content-Length')), len(first))

                # A newer observation enriches the shared review record, leaving the historical CSV alone.
                store = MobileScopedStore(folder, 'sight', saved['object_id'])
                try:
                    self.assertTrue(store.save_expansion(row, dict(row, content='本次评价，后续展开'), 'new.xml'))
                finally:
                    store.close()
                _, after_update = get_bundle(connection, queue)
                self.assertEqual(after_update, first)

            with ZipFile(io.BytesIO(first)) as archive:
                self.assertIsNone(archive.testzip())
                manifest = json.loads(archive.read('manifest.json'))
                self.assertFalse(manifest['complete'])
                self.assertEqual(manifest['queue_id'], queue['queue_id'])
                self.assertEqual(manifest['queue_reason'], 'needs_attention')
                self.assertEqual([item['object_ref'] for item in manifest['items']], ['sight-4', 'sight-9', 'sight-2'])
                review = manifest['items'][0]['review']
                self.assertEqual(review['source'], 'original_sample_csv')
                self.assertEqual((review['run_id'], review['rows']), (run_id, 1))
                self.assertEqual(review['sampling_context'], {'selected_filter': '全部', 'sort_order': '最新'})
                self.assertEqual(review['review_count_check']['display_total'], 12)
                self.assertEqual(archive.read(review['file']), original)
                self.assertEqual(hashlib.sha256(original).hexdigest(), review['sha256'])
                ai = manifest['items'][0]['ai_summary']
                ai_raw = archive.read(ai['file'])
                self.assertEqual(hashlib.sha256(ai_raw).hexdigest(), ai['sha256'])
                self.assertEqual(ai['bytes'], len(ai_raw))
                self.assertEqual(review['bytes'], len(original))
                self.assertEqual(json.loads(ai_raw)['sections'][0]['body'], 'AI 总结正文')
                self.assertNotIn(b'C:/private', ai_raw + archive.read('manifest.json'))
                self.assertEqual(manifest['items'][1]['review']['status'], 'saved_without_original_csv')
                self.assertEqual(manifest['items'][1]['review']['rows_in_storage'], 1)
                self.assertEqual(manifest['items'][2]['review']['status'], 'not_attempted')

    def test_rejects_substituted_sample_even_for_same_object(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = ai_queue(folder, 4)
            item = queue['items'][0]
            first, _ = save_review(folder, item, '20261201T011000-abcdef', '第一份样本')
            second, _ = save_review(folder, dict(item), '20261201T013000-abcdef', '第二份样本')
            first.write_bytes(second.read_bytes())
            save_sight_queue(folder, queue)
            with local_http(folder) as connection:
                response, raw = get_bundle(connection, queue)
                self.assertEqual(response.status, 200)
            with ZipFile(io.BytesIO(raw)) as archive:
                self.assertEqual(archive.namelist(), ['manifest.json'])
                review = json.loads(archive.read('manifest.json'))['items'][0]['review']
                self.assertEqual(review['status'], 'original_csv_mismatch')

    def test_tracks_new_attempt_before_checkpoint_replaces_previous_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = ai_queue(folder, 4)
            item = queue['items'][0]
            previous_id = '20261201T011000-abcdef'
            next_id = '20261201T012000-abcdef'
            old, _ = save_review(folder, item, previous_id, '上次样本')
            save_review(folder, dict(item), next_id, '本次待对账样本')
            item.update(status='running', attempt_run_id=next_id)
            item['result']['sample_run_id'] = previous_id
            queue['reason'] = 'running'
            save_sight_queue(folder, queue)
            with local_http(folder) as connection:
                response, raw = get_bundle(connection, queue)
                self.assertEqual(response.status, 200)
            with ZipFile(io.BytesIO(raw)) as archive:
                entry = json.loads(archive.read('manifest.json'))['items'][0]
                self.assertEqual(entry['review']['run_id'], previous_id)
                self.assertEqual(archive.read(entry['review']['file']), old.read_bytes())
                newer = entry['latest_attempt']
                self.assertEqual(newer['run_id'], next_id)
                self.assertEqual(newer['rows_in_storage'], 1)
                self.assertEqual(newer['status'], 'awaiting_queue_checkpoint')

    def test_budget_skips_oversized_artifacts_and_keeps_all_objects(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = ai_queue(folder, 4, 9)
            item = queue['items'][0]
            path, _ = save_review(folder, item, '20261201T011000-abcdef', '原始点评')
            write_summary(folder, queue, item, 'a' * 32)
            save_sight_queue(folder, queue)
            with patch('sight_queue_research.MAX_BUNDLE_BYTES', path.stat().st_size):
                with local_http(folder) as connection:
                    response, raw = get_bundle(connection, queue)
                    self.assertEqual(response.status, 200)
            with ZipFile(io.BytesIO(raw)) as archive:
                self.assertEqual(len(archive.namelist()), 2)
                saved, pending = json.loads(archive.read('manifest.json'))['items']
                self.assertEqual(saved['review']['status'], 'included')
                self.assertEqual(saved['ai_summary']['status'], 'bundle_size_limit')
                self.assertEqual(pending['review']['status'], 'not_attempted')

    def test_query_is_local_with_one_queue_and_pending_queue_still_exports(self):
        with tempfile.TemporaryDirectory() as folder, local_http(folder) as connection:
            queue = ai_queue(folder, 4)
            item_id = queue['queue_id']
            for query, headers, status in (
                (f'queue={item_id}', {'Origin': 'https://other.example'}, 403),
                (f'queue={item_id}&queue={item_id}', {}, 404),
                ('queue=..%2Fother', {}, 404),
                (f'queue={item_id}&file=reviews.sqlite3', {}, 404),
                (f'queue={"0" * 32}', {}, 404),
            ):
                with self.subTest(query=query, status=status):
                    connection.request('GET', f'/api/sight-queue-research?{query}', headers=headers)
                    response = connection.getresponse()
                    self.assertEqual(response.status, status)
                    self.assertIn('error', json.load(response))
                    self.assertIsNone(response.getheader('Content-Disposition'))
            response, raw = get_bundle(connection, queue)
            self.assertEqual(response.status, 200)
            with ZipFile(io.BytesIO(raw)) as archive:
                self.assertEqual(archive.namelist(), ['manifest.json'])
                result = json.loads(archive.read('manifest.json'))
                self.assertEqual(result['items'][0]['queue_item_status'], 'pending')
