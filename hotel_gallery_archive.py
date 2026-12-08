"""Export verified hotel AI gallery display crops from saved runs."""
import csv
import hashlib
import io
import json
import os
import re
from pathlib import Path
from tempfile import SpooledTemporaryFile
from zipfile import ZipFile, ZipInfo

from hotel_gallery_review import REVIEW_FIELDS, fields_are_valid
from object_identity import read_evidence
from workbench_result_files import open_output_file


RUN_ID = re.compile(r'[a-f0-9]{32}')
HOTEL_KEY = re.compile(r'hotel-[1-9][0-9]{0,19}')
PNG_HASH = re.compile(r'[a-f0-9]{64}')
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
STOP_STATES = {'running', 'end_reached', 'page_limit', 'cancelled', 'error', 'page_not_advanced',
               'page_changed_unexpectedly', 'page_unverified'}


def add_crop(archive, output, digest, expected_size, name):
    hasher = hashlib.sha256()
    with open_output_file(output, output / f'display-{digest}.png') as image:
        if os.fstat(image.fileno()).st_size != expected_size or image.read(8) != PNG_SIGNATURE:
            raise ValueError('图集图片格式或大小与报告不符')
        image.seek(0)
        copied = 0
        with archive.open(ZipInfo(name), 'w') as member:
            while chunk := image.read(65536):
                copied += len(chunk)
                if copied > expected_size:
                    raise ValueError('图集图片大小与报告不符')
                hasher.update(chunk)
                member.write(chunk)
        if copied != expected_size or hasher.hexdigest() != digest:
            raise ValueError('图集图片校验值与报告不符')


def display_crop_metadata(index, total, object_key, result):
    digest, size = result.get('sha256'), result.get('bytes')
    crop, dimensions = result.get('crop_bounds'), result.get('dimensions')
    if (result.get('source_method') != 'app_gallery_display_crop'
            or result.get('object_key') != object_key or result.get('category') != 'AI优选'
            or result.get('gallery_index') != index or result.get('gallery_total') != total
            or not isinstance(digest, str) or not PNG_HASH.fullmatch(digest)
            or result.get('file') != f'display-{digest}.png' or type(size) is not int or not 8 < size <= 64 * 1024**2
            or not isinstance(crop, list) or len(crop) != 4
            or any(type(value) is not int or value < 0 for value in crop)):
        raise ValueError('图集图片证据不完整')
    left, top, right, bottom = crop
    if not (left < right and top < bottom and dimensions == [right - left, bottom - top]):
        raise ValueError('图集图片尺寸与裁图区域不一致')
    return {'file': f'photos/{digest}.png', 'sha256': digest, 'bytes': size,
            'crop_bounds': crop, 'dimensions': dimensions}


def crop_entry(archive, folder, index, total, object_key, result, accepted):
    entry = display_crop_metadata(index, total, object_key, result)
    digest, size, dimensions, name = (entry[key] for key in ('sha256', 'bytes', 'dimensions', 'file'))
    if digest not in accepted:
        add_crop(archive, folder, digest, size, name)
        accepted[digest] = size, dimensions
    if accepted[digest] != (size, dimensions):
        raise ValueError('图集图片证据不一致')
    return entry


def include_review_context(page, result):
    status = result.get('review_context_status')
    if status in ('changed', 'unavailable'):
        page['review_context_status'] = status
    if status != 'observed':
        return
    review = result.get('review_context')
    if (not isinstance(review, dict) or not fields_are_valid(review)
            or not isinstance(review.get('ui_sha256'), str) or not PNG_HASH.fullmatch(review['ui_sha256'])):
        page['review_context_status'] = 'unavailable'
        return
    page.update(review_context_status='observed', review_context={key: review[key] for key in REVIEW_FIELDS})


def include_review_table(archive, pages):
    table = io.StringIO(newline='')
    writer = csv.writer(table)
    writer.writerow(('page', 'photo_sha256', *REVIEW_FIELDS))
    count = 0
    for page in pages:
        review = page.get('review_context')
        if review is None:
            continue
        values = (page['index'], page['sha256'], *(review[key] for key in REVIEW_FIELDS))
        writer.writerow(["'" + value if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@'))
                         else value for value in values])
        count += 1
    if count:
        archive.writestr(ZipInfo('review-context.csv'), table.getvalue().encode('utf-8-sig'))
    return count


def read_display_report(output, run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError('图集编号无效')
    folder = Path(output).resolve()
    report = read_evidence(folder / f'gallery-run-{run_id}.json')
    object_key, total, status = (report.get(key) for key in ('object_key', 'display_total', 'status'))
    source_pages = report.get('pages')
    if (report.get('capture_mode') != 'display_only' or report.get('run_id') != run_id
            or report.get('source_method') != 'android_gallery_viewer' or report.get('category') != 'AI优选'
            or not isinstance(object_key, str) or not HOTEL_KEY.fullmatch(object_key)
            or type(total) is not int or total < 1 or not isinstance(status, str) or status not in STOP_STATES
            or not isinstance(source_pages, list) or not 1 <= len(source_pages) <= 500):
        raise ValueError('这份报告没有酒店 AI 图集画面')
    previous = None
    for row in source_pages:
        if not isinstance(row, dict):
            raise ValueError('图集页记录无效')
        index = row.get('index')
        if (type(index) is not int or not 1 <= index <= total or row.get('total') != total
                or (previous is not None and index != previous + 1) or not isinstance(row.get('result'), dict)):
            raise ValueError('图集页码不连续或记录有误')
        previous = index
    return folder, report


def hotel_gallery_checkpoint(output, run_id):
    folder, report = read_display_report(output, run_id)
    total, object_key = report['display_total'], report['object_key']
    latest = None
    for row in report['pages']:
        result = row['result']
        if result.get('status') != 'display_saved':
            break
        index = row['index']
        try:
            crop = display_crop_metadata(index, total, object_key, result)
            with open_output_file(folder, folder / result['file']) as saved:
                if os.fstat(saved.fileno()).st_size != crop['bytes']:
                    break
        except (OSError, ValueError):
            break
        latest = {'run_id': run_id, 'object_key': object_key, 'confirmed_page': index,
                  'display_total': total, **crop}
        include_review_context(latest, result)
    if latest is None or latest['confirmed_page'] == total:
        raise ValueError('这次图集没有可续采的页码')
    return latest


def list_hotel_gallery_checkpoints(output):
    folder = Path(output).resolve()
    paths = []
    for path in folder.glob('gallery-run-*.json'):
        run_id = path.stem.removeprefix('gallery-run-')
        if not RUN_ID.fullmatch(run_id):
            continue
        try:
            paths.append((path.stat().st_mtime, run_id))
        except OSError:
            continue
    options = []
    for modified, run_id in sorted(paths, reverse=True):
        try:
            checkpoint = hotel_gallery_checkpoint(folder, run_id)
        except (OSError, ValueError):
            continue
        keys = ('run_id', 'object_key', 'confirmed_page', 'display_total')
        options.append({**{key: checkpoint[key] for key in keys}, 'modified': modified})
        if len(options) == 50:
            break
    return options


def display_resume_reference(report):
    resume = report.get('resume_from')
    if not isinstance(resume, dict):
        return None
    previous, index, digest = (resume.get(key) for key in ('run_id', 'confirmed_page', 'sha256'))
    if (isinstance(previous, str) and RUN_ID.fullmatch(previous) and type(index) is int
            and index == report['pages'][0]['index'] - 1 and index >= 1
            and isinstance(digest, str) and PNG_HASH.fullmatch(digest)):
        return {'run_id': previous, 'confirmed_page': index, 'sha256': digest}
    return None


def write_display_manifest(archive, manifest):
    review_count = include_review_table(archive, manifest['pages'])
    if review_count:
        manifest.update(review_context_file='review-context.csv', review_context_pages=review_count)
    archive.writestr(ZipInfo('manifest.json'), json.dumps(manifest, ensure_ascii=False, indent=2))


def open_hotel_gallery_display(output, run_id):
    folder, report = read_display_report(output, run_id)
    object_key, total, status = (report[key] for key in ('object_key', 'display_total', 'status'))
    stream = SpooledTemporaryFile(max_size=4 * 1024 * 1024)
    pages, accepted = [], {}
    try:
        with ZipFile(stream, 'w') as archive:
            for row in report['pages']:
                index, result = row['index'], row['result']
                page = {'index': index, 'status': 'display_unverified'}
                if result.get('status') == 'display_saved':
                    page.update(status='display_saved',
                                **crop_entry(archive, folder, index, total, object_key, result, accepted))
                    include_review_context(page, result)
                pages.append(page)
            if not accepted:
                raise ValueError('这份报告没有已保存的图集图片')
            manifest = {'schema_version': 1, 'run_id': run_id, 'object_key': object_key, 'category': 'AI优选',
                        'source_method': 'app_gallery_display_crop', 'identity_verification': 'operator_declared',
                        'status': status, 'display_total': total, 'original_files': False, 'complete': False,
                        'unique_image_count': len(accepted), 'pages': pages}
            resume = display_resume_reference(report)
            if resume is not None:
                manifest['resume_from'] = resume
            write_display_manifest(archive, manifest)
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise


def linked_display_runs(folder, report):
    key, total = report['object_key'], report['display_total']
    batches = [(report, report['pages'])]
    visited = {report['run_id']}
    while 'resume_from' in report:
        reference = display_resume_reference(report)
        if reference is None or reference['run_id'] in visited:
            raise ValueError('图集续采记录无效')
        previous = reference['run_id']
        _, report = read_display_report(folder, previous)
        if (report['object_key'], report['display_total']) != (key, total):
            raise ValueError('图集续采记录对应不同的酒店或显示总数')
        index = reference['confirmed_page']
        # A later run supersedes any pages from its predecessor beyond the confirmed anchor.
        offset = index - report['pages'][0]['index']
        if not 0 <= offset < len(report['pages']):
            raise ValueError('上一批图集中找不到已核对的照片页')
        rows = report['pages'][:offset + 1]
        result = rows[-1]['result']
        if (result.get('status') != 'display_saved'
                or display_crop_metadata(index, total, key, result)['sha256'] != reference['sha256']):
            raise ValueError('上一批图集的照片与续采记录不一致')
        batches.append((report, rows))
        visited.add(previous)
    if len(batches) < 2:
        raise ValueError('这份图集没有可合并的续采记录')
    return list(reversed(batches))


def open_hotel_gallery_series(output, run_id):
    folder, report = read_display_report(output, run_id)
    key, total = report['object_key'], report['display_total']
    batches = linked_display_runs(folder, report)
    stream = SpooledTemporaryFile(max_size=4 * 1024 * 1024)
    pages, accepted, missing = [], {}, []
    next_page = 1
    verified = 0
    try:
        with ZipFile(stream, 'w') as archive:
            for batch, rows in batches:
                for row in rows:
                    index, result = row['index'], row['result']
                    page = {'index': index, 'run_id': batch['run_id'], 'status': 'display_unverified'}
                    if result.get('status') == 'display_saved':
                        page.update(status='display_saved',
                                    **crop_entry(archive, folder, index, total, key, result, accepted))
                        include_review_context(page, result)
                        if index > next_page:
                            missing.append([next_page, index - 1])
                        next_page = index + 1
                        verified += 1
                    pages.append(page)
            if next_page <= total:
                missing.append([next_page, total])
            manifest = {'schema_version': 1, 'category': 'AI优选', 'object_key': key, 'run_id': run_id,
                        'run_ids': [batch['run_id'] for batch, _ in batches], 'status': report['status'],
                        'source_method': 'app_gallery_display_crop', 'identity_verification': 'operator_declared',
                        'display_total': total, 'display_verified_pages': verified, 'display_complete': not missing,
                        'missing_page_ranges': missing, 'original_files': False,
                        'unique_image_count': len(accepted), 'pages': pages}
            write_display_manifest(archive, manifest)
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise
