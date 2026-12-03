import hashlib
import io
import json
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from mobile_sight_queue import save_sight_queue
from test_workbench_sight_queue_ai_export import ai_queue
from test_workbench_sight_queue_research import save_review


FIRST = 'a' * 32
SECOND = 'b' * 32
PENDING = 'c' * 32
OTHER = 'd' * 32
IDENTITY = 'search_result_address_and_matching_sight_title'


def write_gallery(root, queue, item, run_id, *, first=1, count=2, previous=None, total=6, changes=None,
                  archive_changes=None, corrupt=None, extra_member=None, missing=None):
    basename = f'sight-photo-gallery-{run_id}'
    archive_path = root / f'{basename}.zip'
    asset = io.BytesIO()
    Image.new('RGB', (8, 10), 'green').save(asset, format='PNG')
    payload = asset.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    name = f'photos/{digest}.png'
    report = {
        'kind': 'sight', 'name': item['name'], 'source': 'ctrip_android_ui',
        'source_method': 'android_sight_photo_gallery', 'gallery_total': total, 'page_count': count,
        'unique_image_count': 1, 'reason': 'gallery_end_reached' if first + count - 1 == total else 'page_budget_reached',
        'error': '', 'complete': False, 'original_files': False, 'entry_raw_hash': 'd' * 64,
        'identity_verification': ('matched_previous_sight_gallery_page' if previous
                                  else 'verified_sight_title_at_gallery_entry'),
        'captured_at': '2026-12-01T00:00:00+00:00', 'run_id': run_id,
        'pages': [{'page': page, 'file': name, 'sha256': digest, 'crop_bounds': [2, 3, 10, 13]}
                  for page in range(first, first + count)],
        'first_page': first, 'last_page': first + count - 1, 'previous_run_id': previous,
        'archive': archive_path.name, 'file': 'C:/private/local-path/ignored.json',
        'queue_id': queue['queue_id'], 'object_ref': item['object_ref'], 'object_id': item['object_id'],
        'queue_identity_verification': IDENTITY,
    }
    report.update(changes or {})
    if missing is not None:
        report.pop(missing)
    archive_meta = {key: value for key, value in report.items() if key != 'file'}
    archive_meta.update(archive_changes or {})
    (root / f'{basename}.json').write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
    with ZipFile(archive_path, 'w') as zipped:
        zipped.writestr('manifest.json', json.dumps(archive_meta, ensure_ascii=False))
        zipped.writestr(name, corrupt if corrupt is not None else payload)
        if extra_member:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', UserWarning)
                zipped.writestr(name if extra_member == 'duplicate' else extra_member, payload)
    return archive_path


def download(root, queue):
    from sight_queue_research import open_sight_queue_research
    with open_sight_queue_research(root, queue['queue_id']) as stream:
        return stream.read()


class QueueGalleryExportTests(unittest.TestCase):
    def test_preserves_exact_linked_zip_bytes_and_withholds_pending(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            queue = ai_queue(root, 4, 9)
            item, unlinked = queue['items']
            first = write_gallery(root, queue, item, FIRST)
            second = write_gallery(root, queue, item, SECOND, first=3, count=4, previous=FIRST)
            write_gallery(root, queue, item, PENDING, first=7, count=1, previous=SECOND, total=8)
            write_gallery(root, queue, unlinked, OTHER)
            item.update(gallery_runs=[FIRST, SECOND], gallery_pending_run_id=PENDING)
            save_sight_queue(root, queue)
            raw = download(root, queue)
            self.assertEqual(raw, download(root, queue))
            with ZipFile(io.BytesIO(raw)) as bundle:
                self.assertIsNone(bundle.testzip())
                manifest = json.loads(bundle.read('manifest.json'))
                self.assertEqual(manifest['media_files'], 'queue_linked_sight_gallery_crops')
                selected, other = manifest['items']
                self.assertNotIn('gallery', other)
                gallery = selected['gallery']
                self.assertEqual(gallery['pending'], {'run_id': PENDING, 'status': 'awaiting_queue_checkpoint'})
                self.assertEqual([row['run_id'] for row in gallery['runs']], [FIRST, SECOND])
                self.assertEqual([(row['first_page'], row['last_page']) for row in gallery['runs']], [(1, 2), (3, 6)])
                for row, original in zip(gallery['runs'], (first, second), strict=True):
                    data = bundle.read(row['file'])
                    self.assertEqual(data, original.read_bytes())
                    self.assertEqual(row['status'], 'included')
                    self.assertIs(row['original_files'], False)
                    self.assertIn(row['reason'], ('page_budget_reached', 'gallery_end_reached'))
                    self.assertEqual(row['bytes'], len(data))
                    self.assertEqual(row['sha256'], hashlib.sha256(data).hexdigest())
                self.assertNotIn(b'C:/private', bundle.read('manifest.json'))

    def test_masks_bad_artifacts_report_and_chain(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            queue = ai_queue(root, 4, 9, 2, 6)
            item, foreign, missing, broken = queue['items']
            write_gallery(root, queue, item, FIRST, extra_member='../unlisted.png')
            write_gallery(root, queue, foreign, SECOND, changes={'object_id': '4'})
            write_gallery(root, queue, broken, OTHER, first=3, previous=FIRST)
            for row, run_id in zip(queue['items'], (FIRST, SECOND, PENDING, OTHER), strict=True):
                row['gallery_runs'] = [run_id]
            save_sight_queue(root, queue)
            with ZipFile(io.BytesIO(download(root, queue))) as bundle:
                self.assertEqual(bundle.namelist(), ['review-coverage.csv', 'manifest.json'])
                result = json.loads(bundle.read('manifest.json'))
                self.assertEqual([row['gallery']['runs'][0]['status'] for row in result['items']],
                                 ['gallery_unavailable', 'gallery_unavailable', 'report_missing', 'chain_unverified'])

    def test_prioritizes_original_review_over_gallery_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            queue = ai_queue(root, 4, 9)
            gallery_item, review_item = queue['items']
            gallery = write_gallery(root, queue, gallery_item, FIRST)
            gallery_item['gallery_runs'] = [FIRST]
            review, _ = save_review(root, review_item, '20261201T011000-abcdef', '队列中后面的点评仍应保留')
            self.assertGreater(gallery.stat().st_size, 1)
            save_sight_queue(root, queue)
            with patch('sight_queue_research.MAX_BUNDLE_BYTES', review.stat().st_size + 1):
                raw = download(root, queue)
            with ZipFile(io.BytesIO(raw)) as bundle:
                result = json.loads(bundle.read('manifest.json'))
                first, second = result['items']
                self.assertEqual(first['gallery']['runs'][0]['status'], 'bundle_size_limit')
                self.assertEqual(bundle.read(second['review']['file']), review.read_bytes())
                self.assertEqual(bundle.namelist(), [second['review']['file'], 'review-coverage.csv', 'manifest.json'])

    def test_rejects_corrupted_bytes_bad_crop_duplicate_and_mismatched_inner_manifest(self):
        from sight_queue_gallery_export import open_linked_gallery

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            queue = ai_queue(root, 4)
            item = queue['items'][0]
            for variant in ({'corrupt': b'substitute'}, {'extra_member': 'duplicate'},
                            {'archive_changes': {'queue_id': 'f' * 32}},
                            {'changes': {'first_page': 3}}, {'changes': {'object_ref': 'sight-9'}},
                            {'changes': {'queue_identity_verification': 'name_only'}},
                            {'missing': 'previous_run_id'}, {'changes': {'reason': 'arbitrary process output'}}):
                with self.subTest(variant=variant):
                    write_gallery(root, queue, item, FIRST, **variant)
                    with self.assertRaises(ValueError), open_linked_gallery(root, queue['queue_id'], item, FIRST)[1]:
                        pass
            with self.assertRaises(ValueError):
                open_linked_gallery(root, queue['queue_id'], item, '../elsewhere')
            with self.assertRaises(FileNotFoundError):
                open_linked_gallery(root, queue['queue_id'], item, PENDING)
