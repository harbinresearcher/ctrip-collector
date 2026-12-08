"""Include only locally saved attachments that belong to the exported review run."""

import hashlib
import io
import json
import struct
from contextlib import ExitStack
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from hotel_review_bundle import latest_matching_summary
from hotel_review_thumbnails import MAX_TILES, REVIEW_THUMBNAIL_KINDS
from sight_queue_research import artifact_info, json_bytes
from workbench_result_files import open_output_file


MAX_MEDIA_MANIFEST_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 64 * 1024 * 1024


def add_review_attachments(output, archive, manifest, report, members, exported):
    if manifest['kind'] == 'hotel' and 'first_screen_ai' in report:
        manifest['ai_summary'] = add_summary(output, archive, manifest, report['first_screen_ai'])
    if manifest['kind'] in REVIEW_THUMBNAIL_KINDS and 'review_thumbnails' in report:
        manifest['review_images'] = add_review_images(output, archive, manifest, report['review_thumbnails'],
                                                      members, exported)


def add_summary(output, archive, manifest, capture):
    state = capture.get('status') if isinstance(capture, dict) else None
    if state in ('not_visible', 'not_read', 'save_failed'):
        return {'status': state}
    if state != 'saved' or not isinstance(name := capture.get('source_file'), str) or not name:
        return {'status': 'unavailable'}
    try:
        summary = latest_matching_summary(output, int(manifest['object_id']), manifest['place'],
                                          selected_file=name, run_id=manifest['run_id'])
    except (LookupError, OSError, ValueError, RecursionError):
        return {'status': 'unavailable'}
    with io.BytesIO(json_bytes(summary)) as body:
        return {'status': 'included', 'same_review_run': True, 'section_count': len(summary['sections']),
                **artifact_info('ai-summary.json', body, archive)}


def add_review_images(output, archive, manifest, capture, members, exported):
    state = {'status': 'unavailable', 'included_count': 0, 'original_files': False}
    if not isinstance(capture, dict):
        return state
    count, kind, run_id = capture.get('saved_count'), manifest['kind'], manifest['run_id']
    if type(count) is not int or not 0 <= count <= MAX_TILES:
        return state
    state['reported_count'] = count
    if count == 0 and capture.get('archive') is None:
        return dict(state, status='not_saved')
    name = f'{kind}-review-thumbnails-{run_id}.zip'
    if not count or capture.get('archive') != name:
        return state
    if not exported or not manifest['reviews']['rows_in_csv']:
        return dict(state, status='sample_unavailable')
    original_orders = {key: i for i, key in enumerate(members, 1)}
    export_orders = original_orders if members is exported else {key: i for i, key in enumerate(exported, 1)}
    with ExitStack() as files:
        try:
            body = files.enter_context(open_output_file(output, output / name))
            source = files.enter_context(ZipFile(body))
            names = source.namelist()
            if len(names) != count + 1 or len(set(names)) != count + 1:
                return state
            metadata = source.getinfo('manifest.json')
            if metadata.file_size > MAX_MEDIA_MANIFEST_BYTES or metadata.compress_type != ZIP_STORED:
                return state
            saved = json.loads(source.read(metadata))
        except (OSError, BadZipFile, KeyError, ValueError, RuntimeError):
            return state
        if (not isinstance(saved, dict) or saved.get('run_id') != run_id
                or saved.get('source') != f'{kind}_review_display_crops'
                or saved.get('sample_csv') != f'{kind}-sample-{run_id}.csv'
                or saved.get('original_files') is not False
                or not isinstance(items := saved.get('thumbnails'), list) or len(items) != count):
            return state
        included = []
        for index, item in enumerate(items, 1):
            image = read_review_image(source, item, index, original_orders, export_orders)
            if image is None:
                continue
            data, record = image
            with io.BytesIO(data) as payload:
                entry = artifact_info('review-images/' + item['file'].split('/')[-1], payload, archive,
                                      compression=ZIP_STORED)
            included.append({**record, **entry})
    status = 'included' if len(included) == count else 'partial' if included else 'unavailable'
    return dict(state, status=status, included_count=len(included), items=included)


def read_review_image(source, item, index, original_orders, export_orders):
    if not isinstance(item, dict):
        return None
    key, original, screen, box = (item.get(field) for field in ('review_key', 'sample_order', 'screen', 'crop_bounds'))
    if (not isinstance(key, str) or key not in export_orders or type(original) is not int
            or original_orders.get(key) != original or type(screen) is not int or screen < 1
            or not isinstance(box, list) or len(box) != 4 or any(type(edge) is not int for edge in box)):
        return None
    left, top, right, bottom = box
    name = f'thumbnails/{original:05d}-{index:04d}.png'
    if left < 0 or top < 0 or right <= left or bottom <= top or item.get('file') != name:
        return None
    try:
        info = source.getinfo(name)
        if not 24 <= info.file_size <= MAX_IMAGE_BYTES or info.compress_type != ZIP_STORED:
            return None
        data = source.read(info)
    except (KeyError, OSError, BadZipFile, RuntimeError):
        return None
    if (len(data) < 24 or data[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
            or struct.unpack('>II', data[16:24]) != (right - left, bottom - top)
            or hashlib.sha256(data).hexdigest() != item.get('sha256')):
        return None
    return data, {'review_key': key, 'sample_order': export_orders[key], 'screen': screen, 'crop_bounds': box}
