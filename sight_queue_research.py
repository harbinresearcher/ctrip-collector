"""Export one saved sight queue checkpoint with verifiable research artifacts."""

import csv
import hashlib
import io
import json
import os
import shutil
from pathlib import Path
from tempfile import SpooledTemporaryFile
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from mobile_review_recovery import has_run_tables, review_database
from mobile_sight_queue import load_sight_queue
from object_identity import read_evidence
from sight_queue_ai_export import read_sight_queue_ai_report, text_fields
from sight_queue_gallery_export import GalleryBundleLimit, linked_segment_follows, open_linked_gallery
from workbench_result_files import open_output_file


MAX_BUNDLE_BYTES = 256 * 1024 * 1024
SAMPLE_COLUMNS = {'key', 'kind', 'scope', 'object_id', 'run_order', 'run_first_seen_source'}


def sample_members(output, run_id, item):
    try:
        database = review_database(output)
    except FileNotFoundError:
        return None, []
    with database as db:
        db.execute('BEGIN')
        if not has_run_tables(db):
            return None, []
        scope = f"declared:ctrip:sight:{item['object_id']}"
        run = db.execute("""SELECT started_at, final_reason FROM mobile_review_runs
                            WHERE run_id=? AND kind='sight' AND scope=? AND object_id=? AND place=?""",
                         (run_id, scope, item['object_id'], item['name'])).fetchone()
        if run is None:
            return None, []
        members = db.execute('''SELECT review_key,first_source FROM mobile_review_run_items
                                WHERE run_id=? ORDER BY item_id''', (run_id,)).fetchall()
    return run, members


def sample_matches(stream, item, members):
    text_stream = io.TextIOWrapper(stream, encoding='utf-8-sig', newline='')
    try:
        rows = csv.DictReader(text_stream, strict=True)
        fields = rows.fieldnames or []
        if not SAMPLE_COLUMNS.issubset(fields) or len(set(fields)) != len(fields):
            return False
        scope = f"declared:ctrip:sight:{item['object_id']}"
        for index, (row, (key, source)) in enumerate(zip(rows, members, strict=True), 1):
            if (None in row or None in row.values()
                    or (row['key'], row['kind'], row['scope'], row['object_id'],
                        row['run_order'], row['run_first_seen_source'])
                    != (key, 'sight', scope, item['object_id'], str(index), source)):
                return False
        return True
    except (csv.Error, ValueError):
        return False
    finally:
        text_stream.detach()


def sample_context(output, run_id, item, count):
    try:
        report = read_evidence(output / f'report-{run_id}.json')
    except (ValueError, OSError):
        return {}
    expected = {'run_id': run_id, 'kind': 'sight', 'object_id': item['object_id'], 'place': item['name']}
    if any(report.get(key) != value for key, value in expected.items()):
        return {}
    result = text_fields(report, 'identity_verification')
    if type(report.get('identity_id_verified')) is bool:
        result['identity_id_verified'] = report['identity_id_verified']
    result['sampling_context'] = text_fields(report.get('sampling_context'), 'selected_filter', 'sort_order')
    check = report.get('review_count_check')
    if isinstance(check, dict) and type(check.get('current_run_unique')) is int and check['current_run_unique'] == count:
        evidence = text_fields(check, 'state', 'filter')
        total = check.get('display_total')
        evidence['display_total'] = total if type(total) is int and total >= 0 else None
        labels = check.get('display_count_labels')
        if isinstance(labels, list) and all(isinstance(label, str) for label in labels):
            evidence['display_count_labels'] = labels
        result['review_count_check'] = evidence
    return result


def artifact_info(name, stream, archive, *, compression=ZIP_DEFLATED):
    size = stream.seek(0, os.SEEK_END)
    stream.seek(0)
    digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    stream.seek(0)
    info = ZipInfo(name)
    info.compress_type = compression
    with archive.open(info, mode='w') as entry:
        shutil.copyfileobj(stream, entry, length=65536)
    return {'file': name, 'sha256': digest, 'bytes': size}


def archive_review(output, archive, item, remaining):
    result = item['result'] or {}
    run_id = result.get('sample_run_id') or result.get('run_id') or item.get('attempt_run_id')
    if not run_id:
        return {'status': 'not_attempted'}
    review = {'status': 'no_saved_reviews', 'run_id': run_id}
    run, members = sample_members(output, run_id, item)
    if run is None:
        return dict(review, status='run_unavailable')
    count = len(members)
    review.update(started_at=run[0], stop_reason=run[1], rows_in_storage=count)
    if not count:
        return review
    review.update(sample_context(output, run_id, item, count))
    name = f'sight-sample-{run_id}.csv'
    with SpooledTemporaryFile(max_size=4 * 1024 * 1024) as staged:
        try:
            with open_output_file(output, output / name) as source:
                if os.fstat(source.fileno()).st_size > remaining:
                    return dict(review, status='bundle_size_limit')
                while chunk := source.read(65536):
                    if staged.tell() + len(chunk) > remaining:
                        return dict(review, status='bundle_size_limit')
                    staged.write(chunk)
        except FileNotFoundError:
            return dict(review, status='saved_without_original_csv')
        except (ValueError, OSError):
            return dict(review, status='original_csv_unavailable')
        staged.seek(0)
        if not sample_matches(staged, item, members):
            return dict(review, status='original_csv_mismatch')
        staged.seek(0)
        return dict(review, status='included', source='original_sample_csv', rows=count,
                    **artifact_info(f"reviews/{item['object_ref']}-{run_id}.csv", staged, archive))


def latest_attempt(output, item, run_id):
    run, members = sample_members(output, run_id, item)
    if run is None:
        return {'run_id': run_id, 'status': 'run_unavailable'}
    status = 'awaiting_queue_checkpoint' if item['status'] == 'running' else 'not_selected_as_sample'
    return {'run_id': run_id, 'status': status, 'started_at': run[0], 'stop_reason': run[1],
            'rows_in_storage': len(members)}


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8', 'backslashreplace')


def archive_summary(output, archive, queue_id, item, enabled, remaining):
    summary = item.get('ai_summary') or {}
    status = summary.get('status', 'not_attempted' if enabled else 'not_requested')
    if status != 'saved':
        return {'status': status}
    try:
        report = read_sight_queue_ai_report(output, queue_id, item, summary['report_file'])
        if any(report[key] != summary[key] for key in ('summary_state', 'section_count')):
            return {'status': 'report_unavailable'}
    except (OSError, ValueError):
        return {'status': 'report_unavailable'}
    data = json_bytes(report)
    if len(data) > remaining:
        return {'status': 'bundle_size_limit'}
    with io.BytesIO(data) as stream:
        return {'status': 'included', 'summary_state': report['summary_state'],
                'section_count': report['section_count'],
                **artifact_info(f"ai/{item['object_ref']}.json", stream, archive)}


def archive_detail(archive, item, remaining):
    detail = item['detail_snapshot']
    if detail['status'] != 'saved':
        return {'status': detail['status']}
    snapshot = detail['snapshot']
    data = json_bytes(snapshot)
    if len(data) > remaining:
        return {'status': 'bundle_size_limit'}
    with io.BytesIO(data) as stream:
        return {'status': 'included', 'captured_at': snapshot['captured_at'],
                **artifact_info(f"details/{item['object_ref']}.json", stream, archive)}


def archive_gallery(output, archive, queue_id, item, remaining):
    result = {'runs': []}
    previous = None
    for run_id in item.get('gallery_runs', ()):
        entry = {'run_id': run_id, 'status': 'chain_unverified'}
        if len(result['runs']) == 0 or previous is not None:
            try:
                report, stream = open_linked_gallery(output, queue_id, item, run_id, max_bytes=remaining)
            except GalleryBundleLimit:
                entry['status'] = 'bundle_size_limit'
                previous = None
            except FileNotFoundError:
                entry['status'] = 'report_missing'
                previous = None
            except (OSError, ValueError):
                entry['status'] = 'gallery_unavailable'
                previous = None
            else:
                with stream:
                    if linked_segment_follows(report, previous):
                        name = f"gallery/{item['object_ref']}-{run_id}.zip"
                        entry.update(artifact_info(name, stream, archive, compression=ZIP_STORED))
                        remaining -= entry['bytes']
                        entry.update(status='included', **{key: report[key] for key in (
                            'first_page', 'last_page', 'gallery_total', 'page_count', 'unique_image_count',
                            'original_files', 'previous_run_id', 'reason')})
                        previous = report
                    else:
                        previous = None
        result['runs'].append(entry)
    if pending := item.get('gallery_pending_run_id'):
        result['pending'] = {'run_id': pending, 'status': 'awaiting_queue_checkpoint'}
    return result, remaining


def open_sight_queue_research(output, queue_id):
    output = Path(output).resolve()
    queue = load_sight_queue(output, queue_id)
    enabled = queue.get('save_ai_summary', False)
    manifest = {'schema_version': 1, 'queue_id': queue_id, 'scope': 'saved_app_sight_queue_checkpoint',
                'complete': False, 'source': 'ctrip_android_ui', 'queue_reason': queue['reason'],
                'created_at': queue['created_at'],
                'checkpoint_at': queue['updated_at'], 'default_review_budget': queue['limit'],
                'swipe_budget': queue['max_swipes'], 'app_version': None, 'media_files': 'not_in_queue_scope',
                'ai_requested': enabled, 'items': []}
    stream = SpooledTemporaryFile(max_size=4 * 1024 * 1024)
    remaining = MAX_BUNDLE_BYTES
    try:
        with ZipFile(stream, 'w') as archive:
            for item in queue['items']:
                entry = {key: item[key] for key in ('object_ref', 'object_id', 'name')}
                entry['queue_item_status'] = item['status']
                entry['review_target'] = item.get('review_target', queue['limit'])
                if 'gap_evidence' in item:
                    entry['gap_evidence_at_planning'] = item['gap_evidence']
                entry.update(text_fields(item['result'], 'reason'))
                review = archive_review(output, archive, item, remaining)
                remaining -= review.get('bytes', 0)
                attempt_id = item.get('attempt_run_id')
                if attempt_id and attempt_id != review.get('run_id'):
                    entry['latest_attempt'] = latest_attempt(output, item, attempt_id)
                summary = archive_summary(output, archive, queue_id, item, enabled, remaining)
                remaining -= summary.get('bytes', 0)
                manifest['items'].append(dict(entry, review=review, ai_summary=summary))
            for item, entry in zip(queue['items'], manifest['items'], strict=True):
                if 'detail_snapshot' in item:
                    detail = archive_detail(archive, item, remaining)
                    entry['detail'] = detail
                    remaining -= detail.get('bytes', 0)
            # Optional large media can use the space left after every object's research tables.
            for item, entry in zip(queue['items'], manifest['items'], strict=True):
                if item.get('gallery_runs') or item.get('gallery_pending_run_id'):
                    manifest['media_files'] = 'queue_linked_sight_gallery_crops'
                    entry['gallery'], remaining = archive_gallery(output, archive, queue_id, item, remaining)
            with io.BytesIO(json_bytes(manifest)) as content:
                artifact_info('manifest.json', content, archive)
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise
