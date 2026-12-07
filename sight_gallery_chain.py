"""Run and browse consecutive, independently recoverable App gallery segments."""

import json
import re
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile

from PIL import Image

from sight_photo_gallery import MAX_REPORT_BYTES, SOURCE, capture_sight_photo_gallery
from sight_queue_gallery_export import gallery_members, linked_segment_follows, verify_archive
from workbench_result_files import open_output_file


CHAIN_SOURCE = 'android_sight_photo_gallery_chain'
SEGMENT_PAGES = 500
RUN_ID = re.compile(r'[a-f0-9]{32}')
CHAIN_REPORT = re.compile(r'sight-photo-gallery-chain-([a-f0-9]{32})\.json')
SEGMENT_FIELDS = ('run_id', 'previous_run_id', 'first_page', 'last_page', 'page_count', 'archive')


def write_chain_report(path, report):
    temporary = path.with_suffix('.json.part')
    try:
        with temporary.open('x', encoding='utf-8') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def capture_sight_gallery_chain(device, output, name, stop, emit, *, resume_run=None):
    folder = Path(output).resolve()
    path = folder / f'sight-photo-gallery-chain-{uuid.uuid4().hex}.json'
    segments = []
    report = {'kind': 'sight', 'source': 'ctrip_android_ui', 'source_method': CHAIN_SOURCE, 'name': name,
              'chain_id': path.stem.rsplit('-', 1)[1], 'resumed_from': resume_run,
              'captured_at': datetime.now(timezone.utc).isoformat(), 'segments': segments,
              'complete': False, 'original_files': False, 'file': str(path)}
    previous = None
    reason = 'cancelled'
    while not stop.is_set():
        try:
            segment = capture_sight_photo_gallery(device, folder, name, stop, max_pages=SEGMENT_PAGES,
                                                  resume_run=resume_run, emit=emit)
        except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as exc:
            if previous is None:
                raise
            reason = 'continuation_unverified' if isinstance(exc, ValueError) else 'device_error'
            break
        if not segment.get('page_count'):
            if previous is None:
                return segment
            reason = segment['reason']
            break
        if previous is not None and not linked_segment_follows(segment, previous):
            reason = 'continuation_unverified'
            break

        segments.append({key: segment[key] for key in SEGMENT_FIELDS})
        reason = segment['reason']
        still_going = reason == 'page_budget_reached' and not stop.is_set()
        report.update(gallery_total=segment['gallery_total'], first_page=segments[0]['first_page'],
                      last_page=segment['last_page'], page_count=sum(row['page_count'] for row in segments),
                      reason='interrupted' if still_going else reason,
                      reached_display_end=reason == 'gallery_end_reached')
        write_chain_report(path, report)
        emit(f"已保存第 {len(segments)} 批，已读取第 {report['first_page']} 至 {report['last_page']} 页")
        if not still_going:
            if stop.is_set() and reason == 'page_budget_reached':
                reason = 'cancelled'
            break
        previous = segment
        resume_run = segment['run_id']
        reason = 'cancelled'

    if not segments:
        return {'reason': reason, 'complete': False}
    if report['reason'] != reason:
        report['reason'] = reason
        write_chain_report(path, report)
    return report


def read_report(output, filename):
    with open_output_file(output, output / filename) as stream:
        payload = stream.read(MAX_REPORT_BYTES + 1)
    if len(payload) > MAX_REPORT_BYTES:
        raise ValueError('图集报告过大')
    report = json.loads(payload)
    if not isinstance(report, dict):
        raise ValueError('图集报告无效')
    return report


def read_gallery_chain(output, chain_id):
    folder = Path(output).resolve()
    if not isinstance(chain_id, str) or not RUN_ID.fullmatch(chain_id):
        raise ValueError('景点图集批次编号无效')
    filename = f'sight-photo-gallery-chain-{chain_id}.json'
    report = read_report(folder, filename)
    if (report.get('kind') != 'sight' or report.get('source_method') != CHAIN_SOURCE
            or report.get('source') != 'ctrip_android_ui' or report.get('chain_id') != chain_id
            or not isinstance(report.get('name'), str) or report.get('complete') is not False
            or report.get('original_files') is not False):
        raise ValueError('景点图集批次清单无效')
    segments = report.get('segments')
    first, last, total, count = (report.get(k) for k in ('first_page', 'last_page', 'gallery_total', 'page_count'))
    if (not isinstance(segments, list) or not segments or any(type(n) is not int for n in (first, last, total, count))
            or not 1 <= first <= last <= total or last - first + 1 != count):
        raise ValueError('景点图集批次页码无效')
    next_page, previous_run = first, report.get('resumed_from')
    if (first == 1) != (previous_run is None) or (
            previous_run is not None and (not isinstance(previous_run, str) or not RUN_ID.fullmatch(previous_run))):
        raise ValueError('景点图集起点无效')
    seen = set()
    for segment in segments:
        if not isinstance(segment, dict):
            raise ValueError('景点图集批次页码无效')
        run_id, start, end, pages = (segment.get(k) for k in ('run_id', 'first_page', 'last_page', 'page_count'))
        if (not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id) or run_id in seen or run_id == previous_run
                or segment.get('archive') != f'sight-photo-gallery-{run_id}.zip'
                or segment.get('previous_run_id') != previous_run or any(type(n) is not int for n in (start, end, pages))
                or not next_page == start <= end <= last or end - start + 1 != pages):
            raise ValueError('景点图集批次页码无效')
        seen.add(run_id)
        next_page, previous_run = end + 1, run_id
    if next_page != last + 1:
        raise ValueError('景点图集批次页码不连续')
    report['file'] = str(folder / filename)
    return report


def list_gallery_chains(output):
    paths = []
    for path in output.iterdir() if output.is_dir() else ():
        if match := CHAIN_REPORT.fullmatch(path.name):
            try:
                paths.append((path.stat().st_mtime, match[1]))
            except OSError:
                continue
    choices = []
    for modified, chain_id in sorted(paths, reverse=True)[:100]:
        try:
            report = read_gallery_chain(output, chain_id)
        except (OSError, ValueError, RecursionError):
            continue
        choices.append({'chain_id': chain_id, 'name': report['name'], 'page_count': report['page_count'],
                        'modified': modified})
    return choices


def open_saved_gallery(output, run_id):
    folder = Path(output).resolve()
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError('景点图集批次编号无效')
    stem = f'sight-photo-gallery-{run_id}'
    name = stem + '.zip'
    report = read_report(folder, stem + '.json')
    if (report.get('kind') != 'sight' or report.get('source_method') != SOURCE
            or report.get('source') != 'ctrip_android_ui' or report.get('run_id') != run_id
            or report.get('archive') != name or report.get('complete') is not False
            or report.get('original_files') is not False):
        raise ValueError('景点图集批次报告无效')
    members = gallery_members(report)
    stream = open_output_file(folder, folder / name)
    try:
        verify_archive(stream, report, members, None)
        stream.seek(0)
    except (BadZipFile, RuntimeError, SyntaxError, Image.DecompressionBombError) as exc:
        stream.close()
        raise ValueError('景点图集批次 ZIP 无法核对') from exc
    except BaseException:
        stream.close()
        raise
    return stream, name
