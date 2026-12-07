import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch
from zipfile import ZipFile

from mobile_sight_queue import create_sight_queue, list_sight_queues, load_sight_queue, save_sight_queue
from test_sight_photo_gallery import GRID, NAME, PREVIEW, frame, viewer
from workbench_jobs import make_job


class FastStop(Event):
    def wait(self, timeout=None):
        return self.is_set()


def make_queue(folder):
    item = {'object_ref': 'sight-136039', 'object_id': '136039', 'name': NAME, 'address': '抚松县松江河镇',
            'identity_evidence': 'sight-136039-object.json'}
    queue = create_sight_queue(folder, [item], 50, 20)
    queue['items'][0].update(status='recorded', result={'count': 20, 'reason': 'target_reached'})
    queue['reason'] = 'queue_recorded'
    save_sight_queue(folder, queue)
    return queue


def request_for(queue, **changes):
    return {'mode': 'app_sight_queue_gallery', 'queue_id': queue['queue_id'],
            'object_ref': 'sight-136039', 'pages': 1, **changes}


def run_request(queue, folder, **changes):
    return make_job(request_for(queue, **changes), folder, 'adb.exe')(FastStop(), Mock())


class SightQueueGalleryJobTests(unittest.TestCase):
    def test_fresh_gallery_and_resume_keep_reviews_and_link_verified_segments(self):
        with TemporaryDirectory() as folder, patch('app_sight_queue_gallery_jobs.Adb') as adb, \
                patch('app_sight_queue_gallery_jobs.open_sight_reviews', return_value='opened') as navigate, \
                patch('sight_photo_gallery.read_gallery_screenshot', return_value=frame()):
            queue = make_queue(folder)
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [PREVIEW, GRID, viewer(1), viewer(1)]
            first = run_request(queue, folder)
            navigate.assert_called_once()
            self.assertEqual(navigate.call_args.args[1:3], (NAME, '抚松县松江河镇'))
            self.assertTrue(navigate.call_args.kwargs['require_address_search'])
            self.assertTrue(navigate.call_args.kwargs['require_full_search_address'])
            self.assertEqual(first['queue_id'], queue['queue_id'])
            self.assertEqual((first['object_ref'], first['object_id']), ('sight-136039', '136039'))
            self.assertEqual(first['queue_identity_verification'], 'search_result_address_and_matching_sight_title')
            original = (Path(folder) / first['archive']).read_bytes()
            with ZipFile(Path(folder) / first['archive']) as bundle:
                self.assertEqual(json.loads(bundle.read('manifest.json'))['queue_id'], queue['queue_id'])

            device.snapshot.side_effect = [viewer(1), viewer(1), viewer(2), viewer(2)]
            second = run_request(queue, folder)
            navigate.assert_called_once()
            self.assertEqual((second['previous_run_id'], second['first_page']), (first['run_id'], 2))
            current = load_sight_queue(folder, queue['queue_id'])
            item = current['items'][0]
            self.assertEqual(item['gallery_runs'], [first['run_id'], second['run_id']])
            self.assertEqual((item['gallery_last_page'], item['gallery_total']), (2, 896))
            self.assertNotIn('gallery_pending_run_id', item)
            self.assertEqual(list_sight_queues(folder, include_gallery=True)[0]['gallery_items'],
                             [{'name': NAME, 'object_ref': 'sight-136039', 'gallery_run_count': 2,
                               'gallery_last_page': 2, 'gallery_complete': False}])
            self.assertEqual(item['result'], queue['items'][0]['result'])
            self.assertEqual((item['status'], current['reason']), ('recorded', 'queue_recorded'))
            self.assertEqual((Path(folder) / first['archive']).read_bytes(), original)

    def test_queue_recovers_interrupted_photo_without_reopening_the_device(self):
        with TemporaryDirectory() as folder, patch('app_sight_queue_gallery_jobs.Adb') as adb, \
                patch('app_sight_queue_gallery_jobs.open_sight_reviews', return_value='opened') as navigate, \
                patch('sight_photo_gallery.read_gallery_screenshot', return_value=frame()):
            queue = make_queue(folder)
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [PREVIEW, GRID, viewer(1), viewer(1)]
            device.run.side_effect = [None, None, KeyboardInterrupt()]
            with self.assertRaises(KeyboardInterrupt):
                run_request(queue, folder, pages=2)
            item = load_sight_queue(folder, queue['queue_id'])['items'][0]
            run_id = item['gallery_pending_run_id']
            self.assertTrue((Path(folder) / f'sight-photo-gallery-{run_id}.pending.sqlite3').is_file())
            adb.reset_mock()
            recovered = make_job(request_for(queue, pages=2), folder)(FastStop(), Mock())
            adb.assert_not_called()
            navigate.assert_called_once()
            self.assertEqual((recovered['run_id'], recovered['last_page'], recovered['reason']),
                             (run_id, 1, 'interrupted'))
            item = load_sight_queue(folder, queue['queue_id'])['items'][0]
            self.assertEqual(item['gallery_runs'], [run_id])
            self.assertNotIn('gallery_pending_run_id', item)

    def test_queue_can_retry_when_interrupted_before_first_photo_was_committed(self):
        with TemporaryDirectory() as folder, patch('app_sight_queue_gallery_jobs.Adb') as adb, \
                patch('app_sight_queue_gallery_jobs.open_sight_reviews'), \
                patch('sight_photo_gallery.read_gallery_screenshot', return_value=frame()):
            queue = make_queue(folder)
            empty_id = 'e' * 32
            queue['items'][0]['gallery_pending_run_id'] = empty_id
            save_sight_queue(folder, queue)
            (Path(folder) / f'sight-photo-gallery-{empty_id}.pending.sqlite3').touch()
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [PREVIEW, GRID, viewer(1), viewer(1)]
            result = run_request(queue, folder)
            self.assertNotEqual(result['run_id'], empty_id)
            self.assertEqual(result['page_count'], 1)

    def test_recovers_completed_gallery_after_interruption_before_check_point(self):
        with TemporaryDirectory() as folder, patch('app_sight_queue_gallery_jobs.Adb') as adb, \
                patch('app_sight_queue_gallery_jobs.open_sight_reviews', return_value='opened') as navigate, \
                patch('sight_photo_gallery.read_gallery_screenshot', return_value=frame()):
            queue = make_queue(folder)
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [PREVIEW, GRID, viewer(1), viewer(1)]
            with patch('app_sight_queue_gallery_jobs.save_sight_queue') as save:
                # Persist the real reservation, then interrupt after archive and report were written.
                def fail_final(root, pending_queue):
                    if save.call_count == 1:
                        save_sight_queue(root, pending_queue)
                    else:
                        raise OSError('test checkpoint failure')
                save.side_effect = fail_final
                with self.assertRaisesRegex(OSError, 'test checkpoint failure'):
                    run_request(queue, folder)
            item = load_sight_queue(folder, queue['queue_id'])['items'][0]
            run_id = item['gallery_pending_run_id']
            self.assertFalse(item.get('gallery_runs'))
            original = (Path(folder) / f'sight-photo-gallery-{run_id}.zip').read_bytes()
            adb.reset_mock()
            recovered = run_request(queue, folder)
            adb.assert_not_called()
            navigate.assert_called_once()
            self.assertEqual(recovered['run_id'], run_id)
            item = load_sight_queue(folder, queue['queue_id'])['items'][0]
            self.assertEqual(item['gallery_runs'], [run_id])
            self.assertNotIn('gallery_pending_run_id', item)
            self.assertEqual((Path(folder) / recovered['archive']).read_bytes(), original)

    def test_rejects_foreign_ref_invalid_budget_and_injected_paths(self):
        with TemporaryDirectory() as folder:
            queue = make_queue(folder)
            for fields, message in (
                ({'object_ref': 'sight-999999'}, '不在.*队列'),
                ({'pages': True}, '页数'),
                ({'pages': 501}, '页数'),
                ({'file': 'unsafe.zip'}, '参数'),
            ):
                with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, message):
                    make_job(request_for(queue, **fields), folder, 'adb.exe')

    def test_keeps_review_checkpoint_when_gallery_navigation_fails(self):
        with TemporaryDirectory() as folder, patch('app_sight_queue_gallery_jobs.Adb'), \
                patch('app_sight_queue_gallery_jobs.open_sight_reviews', side_effect=ValueError('景点不符')):
            queue = make_queue(folder)
            with self.assertRaisesRegex(ValueError, '景点不符'):
                run_request(queue, folder)
            current = load_sight_queue(folder, queue['queue_id'])
            item = current['items'][0]
            self.assertEqual(item['result'], queue['items'][0]['result'])
            self.assertEqual(item['status'], 'recorded')
            self.assertEqual(current['reason'], 'queue_recorded')
            self.assertIn('gallery_pending_run_id', item)
            self.assertFalse(item.get('gallery_runs'))
