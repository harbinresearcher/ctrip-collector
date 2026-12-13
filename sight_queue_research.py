"""Export one saved sight queue checkpoint with verifiable research artifacts."""

import csv
import io
import os
from pathlib import Path
from tempfile import SpooledTemporaryFile
from zipfile import ZIP_STORED, ZipFile

from coverage_audit import phone_comparison_total
from mobile_expansion import checked_expansion_counts
from mobile_review_attachments import add_review_images
from mobile_review_recovery import has_run_tables, review_database
from mobile_sight_queue import load_sight_queue
from object_identity import read_evidence
from research_zip import artifact_info, json_bytes
from sight_queue_ai_export import read_sight_queue_ai_report, text_fields
from sight_queue_gallery_export import GalleryBundleLimit, linked_segment_follows, open_linked_gallery
from workbench_result_files import open_output_file


MAX_BUNDLE_BYTES = 256 * 1024 * 1024
SAMPLE_COLUMNS = {'key', 'kind', 'scope', 'object_id', 'run_order', 'run_first_seen_source'}


def sample_members(output, run_id, item):
    try:
        database = review_database(output)
    except FileNotFoundError:
        return None, [], None
    with database as db:
        db.execute('BEGIN')
        if not has_run_tables(db):
            return None, [], None
        scope = f"declared:ctrip:sight:{item['object_id']}"
        run = db.execute("""SELECT started_at, final_reason FROM mobile_review_runs
                            WHERE run_id=? AND kind='sight' AND scope=? AND object_id=? AND place=?""",
                         (run_id, scope, item['object_id'], item['name'])).fetchone()
        if run is None:
            return None, [], None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reviews_scoped'").fetchone() is None:
            members = db.execute('''SELECT review_key,first_source,NULL FROM mobile_review_run_items
                                    WHERE run_id=? ORDER BY item_id''', (run_id,)).fetchall()
            return run, members, None
        members = db.execute('''SELECT item.review_key,item.first_source,review.key IS NOT NULL
                                FROM mobile_review_run_items item
                                LEFT JOIN reviews_scoped review ON review.key=item.review_key
                                  AND review.kind='sight' AND review.scope=? AND review.object_id=?
                                WHERE item.run_id=? ORDER BY item.item_id''',
                             (scope, item['object_id'], run_id)).fetchall()
    return run, members, sum(present for _, _, present in members)


def sample_matches(stream, item, members):
    text_stream = io.TextIOWrapper(stream, encoding='utf-8-sig', newline='')
    try:
        rows = csv.DictReader(text_stream, strict=True)
        fields = rows.fieldnames or []
        if not SAMPLE_COLUMNS.issubset(fields) or len(set(fields)) != len(fields):
            return False
        scope = f"declared:ctrip:sight:{item['object_id']}"
        for index, (row, (key, source, _)) in enumerate(zip(rows, members, strict=True), 1):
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


def unknown_coverage(reason):
    return {'state': 'unknown', 'reason': reason, 'app_display_total': None, 'display_count_gap': None}


def display_coverage(report, review, selected_filter):
    if review['rows_in_storage'] is None:
        return unknown_coverage('storage_unavailable')
    if review['rows_in_storage'] != review['rows_observed']:
        return unknown_coverage('stored_members_missing')
    if not review['stop_reason'] or report.get('reason') != review['stop_reason']:
        return unknown_coverage('run_stop_reason_unverified')
    check = report.get('review_count_check')
    if (not isinstance(check, dict) or check.get('scope') != 'current_run_fingerprints_vs_app_filter_label'
            or type(check.get('current_run_unique')) is not int
            or check['current_run_unique'] != review['rows_observed']):
        return unknown_coverage('run_count_unverified')
    if selected_filter != '全部' or check.get('filter') != '全部':
        return unknown_coverage('all_filter_unverified')
    observations = report['sampling_context'].get('observations')
    if (not isinstance(observations, list) or not observations
            or any(not isinstance(row, dict) or row.get('selected_filter') != '全部' for row in observations)):
        return unknown_coverage('all_filter_unverified')
    labels, reported_total = check.get('display_count_labels'), check.get('display_total')
    if (not isinstance(labels, list) or not labels or not all(isinstance(label, str) for label in labels)
            or type(reported_total) is not int):
        return unknown_coverage('display_count_unverified')
    total = phone_comparison_total(report)
    if total is None:
        return unknown_coverage('display_count_unverified')
    gap = total - review['rows_in_storage']
    if gap < 0:
        return {'state': 'above_display_count', 'app_display_total': total, 'display_count_gap': None}
    return {'state': 'below_display_count' if gap else 'matches_display_count',
            'app_display_total': total, 'display_count_gap': gap}


def sample_context(output, run_id, item, review):
    try:
        report = read_evidence(output / f'report-{run_id}.json')
    except (ValueError, OSError):
        return {'coverage': unknown_coverage('run_report_unavailable')}, None
    expected = {'run_id': run_id, 'kind': 'sight', 'object_id': item['object_id'], 'place': item['name']}
    if any(report.get(key) != value for key, value in expected.items()):
        return {'coverage': unknown_coverage('run_report_mismatch')}, None
    result = text_fields(report, 'identity_verification')
    if type(report.get('identity_id_verified')) is bool:
        result['identity_id_verified'] = report['identity_id_verified']
    result['sampling_context'] = text_fields(report.get('sampling_context'), 'selected_filter', 'sort_order')
    check = report.get('review_count_check')
    if (isinstance(check, dict) and type(check.get('current_run_unique')) is int
            and check['current_run_unique'] == review['rows_observed']):
        evidence = text_fields(check, 'state', 'filter')
        total = check.get('display_total')
        evidence['display_total'] = total if type(total) is int and total >= 0 else None
        labels = check.get('display_count_labels')
        if isinstance(labels, list) and all(isinstance(label, str) for label in labels):
            evidence['display_count_labels'] = labels
        result['review_count_check'] = evidence
    if review['stop_reason'] and report.get('reason') == review['stop_reason']:
        if expansion := checked_expansion_counts(report.get('review_expansion')):
            result['review_expansion'] = expansion
    result['coverage'] = display_coverage(report, review, result['sampling_context'].get('selected_filter'))
    return result, report


def archive_review(output, archive, item, remaining, *, include_review_images=False):
    result = item['result'] or {}
    run_id = result.get('sample_run_id') or result.get('run_id') or item.get('attempt_run_id')
    if not run_id:
        return {'status': 'not_attempted', 'coverage': unknown_coverage('not_attempted')}, None
    review = {'status': 'no_saved_reviews', 'run_id': run_id}
    run, members, stored = sample_members(output, run_id, item)
    if run is None:
        return dict(review, status='run_unavailable', coverage=unknown_coverage('run_unavailable')), None
    count = len(members)
    review.update(started_at=run[0], stop_reason=run[1], rows_observed=count, rows_in_storage=stored)
    context, report = sample_context(output, run_id, item, review)
    review.update(context)
    if not count:
        return review, None
    name = f'sight-sample-{run_id}.csv'
    with SpooledTemporaryFile(max_size=4 * 1024 * 1024) as staged:
        try:
            with open_output_file(output, output / name) as source:
                if os.fstat(source.fileno()).st_size > remaining:
                    return dict(review, status='bundle_size_limit'), None
                while chunk := source.read(65536):
                    if staged.tell() + len(chunk) > remaining:
                        return dict(review, status='bundle_size_limit'), None
                    staged.write(chunk)
        except FileNotFoundError:
            return dict(review, status='saved_without_original_csv'), None
        except (ValueError, OSError):
            return dict(review, status='original_csv_unavailable'), None
        staged.seek(0)
        if not sample_matches(staged, item, members):
            return dict(review, status='original_csv_mismatch'), None
        staged.seek(0)
        info = artifact_info(f"reviews/{item['object_ref']}-{run_id}.csv", staged, archive)
    media = None
    if (include_review_images and report is not None and run[1] and report.get('reason') == run[1]
            and 'review_thumbnails' in report):
        media = report['review_thumbnails'], [key for key, _, _ in members]
    return dict(review, status='included', source='original_sample_csv', rows=count, **info), media


def latest_attempt(output, item, run_id):
    run, members, stored = sample_members(output, run_id, item)
    if run is None:
        return {'run_id': run_id, 'status': 'run_unavailable'}
    status = 'awaiting_queue_checkpoint' if item['status'] == 'running' else 'not_selected_as_sample'
    return {'run_id': run_id, 'status': status, 'started_at': run[0], 'stop_reason': run[1],
            'rows_observed': len(members), 'rows_in_storage': stored}


def archive_review_coverage(archive, items):
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(('object_ref', 'name', 'run_id', 'started_at', 'filter', 'sort_order', 'review_target',
                     'stop_reason', 'rows_observed', 'rows_in_storage', 'rows_in_export', 'review_status',
                     'coverage_state', 'coverage_reason', 'app_display_total', 'display_count_gap',
                     'attempt_run_id', 'attempt_status', 'attempt_stop_reason',
                     'attempt_rows_observed', 'attempt_rows_in_storage'))
    for item in items:
        review = item['review']
        context = review.get('sampling_context', {})
        coverage = review['coverage']
        # A retry can have its own evidence while the queue retains a previous sample.
        attempt = item.get('latest_attempt', {})
        attempt_status = attempt.get('status')
        if item.get('attempt_run_id') and item['attempt_run_id'] == review.get('run_id'):
            attempt = review
            attempt_status = 'same_run' if review['status'] != 'run_unavailable' else 'run_unavailable'
        row = (item['object_ref'], item['name'], review.get('run_id'), review.get('started_at'),
               context.get('selected_filter'), context.get('sort_order'), item['review_target'],
               review.get('stop_reason'), review.get('rows_observed'), review.get('rows_in_storage'),
               review.get('rows', 0), review['status'], coverage['state'], coverage.get('reason'),
               coverage['app_display_total'], coverage['display_count_gap'],
               item.get('attempt_run_id'), attempt_status, attempt.get('stop_reason'),
               attempt.get('rows_observed'), attempt.get('rows_in_storage'))
        writer.writerow(["'" + value if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@'))
                         else value for value in row])
    with io.BytesIO(output.getvalue().encode('utf-8-sig', 'backslashreplace')) as stream:
        return artifact_info('review-coverage.csv', stream, archive)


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
    review_images = queue.get('save_review_thumbnails', False)
    manifest = {'schema_version': 1, 'queue_id': queue_id, 'scope': 'saved_app_sight_queue_checkpoint',
                'complete': False, 'source': 'ctrip_android_ui', 'queue_reason': queue['reason'],
                'created_at': queue['created_at'],
                'checkpoint_at': queue['updated_at'], 'default_review_budget': queue['limit'],
                'swipe_budget': queue['max_swipes'], 'app_version': None, 'media_files': 'not_in_queue_scope',
                'ai_requested': enabled, 'review_expansion_requested': queue.get('expand_reviews', False), 'items': []}
    if review_images:
        manifest['review_images_requested'] = True
    media_sources = []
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
                review, media = archive_review(output, archive, item, remaining, include_review_images=review_images)
                media_sources.append(media)
                remaining -= review.get('bytes', 0)
                attempt_id = item.get('attempt_run_id')
                if attempt_id:
                    entry['attempt_run_id'] = attempt_id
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
            if review_images:
                for entry, media in zip(manifest['items'], media_sources, strict=True):
                    review = entry['review']
                    if media is None:
                        status = 'unavailable' if review['status'] == 'included' else 'sample_unavailable'
                        entry['review_images'] = {'status': status, 'included_count': 0, 'original_files': False}
                        continue
                    capture, members = media
                    run_id = review['run_id']
                    prefix = f"review-images/{entry['object_ref']}/{run_id}/"
                    pictures = add_review_images(output, archive, 'sight', run_id, capture, members, members,
                                                 prefix=prefix, remaining=remaining)
                    entry['review_images'] = pictures
                    remaining -= pictures.get('bytes', 0)
                if any(entry['review_images']['included_count'] for entry in manifest['items']):
                    manifest['media_files'] = (
                        'queue_linked_review_and_gallery_crops'
                        if manifest['media_files'] == 'queue_linked_sight_gallery_crops' else 'queue_linked_review_crops')
            manifest['review_coverage_file'] = archive_review_coverage(archive, manifest['items'])
            with io.BytesIO(json_bytes(manifest)) as content:
                artifact_info('manifest.json', content, archive)
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise
