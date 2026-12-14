"""Checkpoints for selected hotel details collected through the same App search."""

import csv
import hashlib
import io
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from subprocess import SubprocessError
from tempfile import SpooledTemporaryFile

from app_hotel_list_navigation import hotel_list_target, open_hotel_from_list, return_to_hotel_list
from app_hotel_snapshot import SOURCE as DETAIL_SOURCE, capture_hotel_snapshot
from hotel_list_export import REPORT_NAME, read_hotel_list_report
from hotel_quote_export import COLUMNS, MAX_REPORT_BYTES, csv_cell, quote_rows
from local_locks import FileLockBusy, exclusive_file_lock
from runner import Adb
from workbench_result_files import HOTEL_REPORT, open_hotel_report, open_output_file


SOURCE = 'android_hotel_detail_batch'
BATCH_ID = re.compile(r'[0-9a-f]{32}')
BATCH_FILE = re.compile(r'hotel-detail-batch-([0-9a-f]{32})\.json')
ITEM_LIMIT = 20
PAGE_LIMIT = 20
MAX_BATCH_BYTES = 128 * 1024
MAX_BATCH_CSV_BYTES = 64 * 1024 * 1024
DETAIL_STATUSES = frozenset({'partial', 'running', 'cancelled', 'error'})
RECORDED_REASONS = frozenset({'page_limit', 'repeated_screen', 'no_new_rooms', 'room_scroll_unavailable'})


def batch_path(output, batch_id):
    if not isinstance(batch_id, str) or not BATCH_ID.fullmatch(batch_id):
        raise ValueError('酒店详情批次编号无效')
    return Path(output) / f'hotel-detail-batch-{batch_id}.json'


def load_batch(output, batch_id):
    try:
        root = Path(output).resolve()
        with open_output_file(root, batch_path(root, batch_id)) as stream:
            raw = stream.read(MAX_BATCH_BYTES + 1)
        if len(raw) > MAX_BATCH_BYTES:
            raise ValueError('酒店详情批次文件过大')
        batch = json.loads(raw)
    except (OSError, RecursionError) as exc:
        raise ValueError('无法读取这份酒店详情批次') from exc
    validate_batch(batch, batch_id)
    return batch


def validate_batch(batch, batch_id):
    if (not isinstance(batch, dict) or batch.get('source_method') != SOURCE or batch.get('batch_id') != batch_id
            or not isinstance(batch.get('source_report'), str) or not REPORT_NAME.fullmatch(batch['source_report'])
            or type(batch.get('max_pages')) is not int or not 1 <= batch['max_pages'] <= PAGE_LIMIT
            or not isinstance(batch.get('query'), dict) or batch.get('complete') is not False):
        raise ValueError('酒店详情批次资料无效')
    items = batch.get('items')
    if not isinstance(items, list) or not 1 <= len(items) <= ITEM_LIMIT:
        raise ValueError('酒店详情批次没有有效清单')
    for item in items:
        if (not isinstance(item, dict) or type(item.get('row')) is not int or item['row'] < 0
                or not isinstance(item.get('name'), str) or not 1 <= len(item['name']) <= 100
                or not isinstance(item.get('location_labels'), dict)
                or item.get('status') not in ('pending', 'running', 'recorded', 'retry')
                or any(not isinstance(item[key], str) or not HOTEL_REPORT.fullmatch(item[key])
                       for key in ('report_file', 'partial_report_file') if key in item)):
            raise ValueError('酒店详情批次的酒店记录无效')
    if len({item['row'] for item in items}) != len(items) or len({item['name'] for item in items}) != len(items):
        raise ValueError('批次内每家酒店只可选择一次')


def save_batch(output, batch):
    path = batch_path(output, batch['batch_id'])
    if path.is_symlink() or path.is_junction():
        raise ValueError('酒店详情批次必须保存在当前数据目录')
    batch['updated_at'] = datetime.now(timezone.utc).isoformat()
    raw = json.dumps(batch, ensure_ascii=False, indent=2).encode('utf-8')
    temp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        with temp.open('xb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def read_linked_report(output, batch, item, filename, expected_digest):
    if filename is None:
        return None
    try:
        with open_hotel_report(output, filename) as stream:
            raw = stream.read(MAX_REPORT_BYTES + 1)
        if len(raw) > MAX_REPORT_BYTES:
            return None
        record = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(record, dict) or not isinstance(record.get('list_navigation'), dict):
        return None
    binding = record['list_navigation']
    if (record.get('source_method') != DETAIL_SOURCE or record.get('name') != item['name']
            or binding.get('source_report') != batch['source_report'] or binding.get('batch_id') != batch['batch_id']
            or binding.get('hotel_row') != item['row'] + 1 or binding.get('query') != batch['query']
            or binding.get('location_labels') != item['location_labels']
            or not isinstance(record.get('status'), str) or record['status'] not in DETAIL_STATUSES
            or not isinstance(record.get('room_cards'), list)
            or not isinstance(record.get('pages'), list) or not record['pages']):
        return None
    digest = hashlib.sha256(raw).hexdigest()
    if expected_digest is not None and expected_digest != digest:
        return None
    summary = {'report_file': filename, 'report_sha256': digest, 'room_card_count': len(record['room_cards']),
               'page_count': len(record['pages']), 'stop_reason': record.get('reason')}
    try:
        quotes = list(quote_rows(record, filename))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return summary, record['status'], quotes


def verified_report(output, batch, item):
    found = read_linked_report(output, batch, item, item.get('report_file'), item.get('report_sha256'))
    if (found is not None and found[1] == 'partial' and found[0]['room_card_count']
            and isinstance(found[0]['stop_reason'], str) and found[0]['stop_reason'] in RECORDED_REASONS):
        return found
    return None


def partial_report(output, batch, item):
    attempts = [
        read_linked_report(output, batch, item, item.get(prefix + 'report_file'), item.get(prefix + 'report_sha256'))
        for prefix in ('', 'partial_')
    ]
    return max((attempt for attempt in attempts if attempt is not None),
               key=lambda attempt: attempt[0]['page_count'], default=None)


def batch_summary(output, batch):
    items = []
    for item in batch['items']:
        found = verified_report(output, batch, item)
        summary = {key: item[key] for key in ('name', 'row', 'status', 'error') if key in item}
        if found is not None:
            summary.update(found[0], status='recorded')
        else:
            if item['status'] in ('running', 'recorded'):
                summary['status'] = 'retry'
            if partial := partial_report(output, batch, item):
                summary.update(partial_report_file=partial[0]['report_file'], partial_page_count=partial[0]['page_count'])
        items.append(summary)
    return {**batch, 'items': items, 'recorded_count': sum(item['status'] == 'recorded' for item in items),
            'exportable_count': sum('report_file' in item or 'partial_report_file' in item for item in items)}


def open_hotel_batch_csv(output, filename, *, expected=None):
    match = BATCH_FILE.fullmatch(filename) if isinstance(filename, str) else None
    if match is None:
        raise ValueError('酒店详情批次文件名无效')
    batch = load_batch(output, match[1])
    if expected is not None and batch_summary(output, batch) != expected:
        raise ValueError('酒店批次已变化或报告不可用，请从任务历史打开最新批次')
    stream = SpooledTemporaryFile(max_size=4 * 1024 * 1024)
    wrapper = io.TextIOWrapper(stream, encoding='utf-8-sig', newline='')
    try:
        writer = csv.writer(wrapper)
        writer.writerow(('batch_id', 'batch_position', 'batch_item_state', *COLUMNS))
        for position, item in enumerate(batch['items'], 1):
            recorded = verified_report(output, batch, item)
            if found := recorded or partial_report(output, batch, item):
                _, _, quotes = found
                state = 'recorded' if recorded else 'partial_observation'
                for row in quotes:
                    writer.writerow([batch['batch_id'], position, state, *(csv_cell(row.get(key)) for key in COLUMNS)])
                    if wrapper.tell() > MAX_BATCH_CSV_BYTES:
                        raise ValueError('批次报价 CSV 超过可导出的体积')
        wrapper.detach()
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise


def run_batch(output, batch, targets, adb_path, adb_serial, stop, emit):
    batch['reason'] = 'running'
    save_batch(output, batch)
    emit('已保存酒店详情批次')
    reason = 'batch_recorded'
    previous = None
    with Adb(adb_path, serial=adb_serial, ui_backend='uiautomator2') as device:
        connected = False
        for item, target in zip(batch['items'], targets):
            if stop.is_set():
                reason = 'cancelled'
                break
            if existing := verified_report(output, batch, item):
                item.update(existing[0], status='recorded')
                item.pop('error', None)
                save_batch(output, batch)
                emit(f"复用已保存的 {item['name']}")
                continue
            if partial := partial_report(output, batch, item):
                item.update(partial_report_file=partial[0]['report_file'], partial_report_sha256=partial[0]['report_sha256'])
            report_id = uuid.uuid4().hex
            item.update(status='running', report_file=f'app-hotel-{report_id}.json')
            for key in ('error', 'report_sha256', 'stop_reason', 'page_count', 'room_card_count'):
                item.pop(key, None)
            save_batch(output, batch)
            try:
                if not connected:
                    device.connect()
                    connected = True
                emit(f"正在打开 {item['name']}")
                origin = return_to_hotel_list(device, stop, batch['query'], previous) if previous is not None else None
                first_frame, evidence = open_hotel_from_list(device, stop, target, item['name'], list_frame=origin)
                previous = capture_hotel_snapshot(device, output, item['name'], stop, max_pages=batch['max_pages'],
                                                  emit=emit, first_frame=first_frame, report_id=report_id,
                                                  list_navigation=dict(evidence, batch_id=batch['batch_id']))
                if stop.is_set():
                    raise InterruptedError('已停止酒店详情批次')
                saved = verified_report(output, batch, item)
                if saved is None:
                    raise ValueError(previous.get('stop_detail') or '本次尚未保存可复用的房型结果，请检查酒店详情页')
            except InterruptedError:
                reason = 'cancelled'
                item.update(status='retry', error='本次任务已停止')
            except (ValueError, OSError, RuntimeError, SubprocessError) as exc:
                reason = 'needs_attention'
                item.update(status='retry', error=str(exc)[:240])
                emit(f"暂停在 {item['name']}，先前结果已保存")
            else:
                item.update(saved[0], status='recorded')
            save_batch(output, batch)
            if reason != 'batch_recorded':
                break
    batch['reason'] = reason
    save_batch(output, batch)
    return batch_summary(output, batch)


def read_batch_source(output, filename):
    try:
        return read_hotel_list_report(output, filename)
    except OSError as exc:
        raise ValueError('找不到这份酒店搜索报告，请重新读取列表') from exc


def selection_digest(targets):
    encoded = json.dumps(targets, sort_keys=True, ensure_ascii=True).encode('ascii')
    return hashlib.sha256(encoded).hexdigest()


def prepare_hotel_batch_job(request, output, adb_path, *, adb_serial=None):
    if not adb_path:
        raise ValueError('酒店详情批次需要配置 Android 模拟器')
    output = Path(output).resolve()
    resume = 'batch_id' in request
    if resume:
        if request.keys() != {'mode', 'batch_id'}:
            raise ValueError('继续批次时沿用原酒店和采集设置')
        batch_id = request['batch_id']
        load_batch(output, batch_id)
    else:
        if not request.keys() <= {'mode', 'source_report', 'rows', 'hotel_max_pages', 'selection_digest'}:
            raise ValueError('酒店详情批次设置无效')
        batch_id = uuid.uuid4().hex
        rows, filename = request.get('rows'), request.get('source_report')
        pages = request.get('hotel_max_pages', 1)
        if (not isinstance(rows, list) or not 1 <= len(rows) <= ITEM_LIMIT
                or any(type(row) is not int or row < 0 for row in rows)):
            raise ValueError('请选择 1 至 20 家酒店')
        if type(pages) is not int or not 1 <= pages <= PAGE_LIMIT:
            raise ValueError('每家酒店详情读取屏数须为 1 至 20')
        if len(set(rows)) != len(rows):
            raise ValueError('批次内每家酒店只可选择一次')
        report = read_batch_source(output, filename)
        targets = [hotel_list_target(report, filename, row) for row in rows]
        if 'selection_digest' in request and request['selection_digest'] != selection_digest(targets):
            raise ValueError('所选酒店或查询条件已变化，请重新选择列表')
        initial = {'source_method': SOURCE, 'batch_id': batch_id, 'source_report': filename, 'max_pages': pages,
                   'query': targets[0]['query'], 'complete': False, 'reason': 'pending',
                   'items': [{key: target[key] for key in ('row', 'name', 'location_labels')} | {'status': 'pending'}
                             for target in targets]}
        validate_batch(initial, batch_id)

    def job(stop, emit):
        output.mkdir(parents=True, exist_ok=True)
        lock = batch_path(output, batch_id).with_suffix('.lock')
        if lock.is_symlink() or lock.is_junction():
            raise ValueError('酒店详情批次锁必须保存在当前数据目录')
        try:
            with exclusive_file_lock(lock):
                batch = load_batch(output, batch_id) if resume else initial
                source = read_batch_source(output, batch['source_report'])
                current = [hotel_list_target(source, batch['source_report'], item['row'], item['name'])
                           for item in batch['items']]
                if any(target['query'] != batch['query'] or target['location_labels'] != item['location_labels']
                       for target, item in zip(current, batch['items'])):
                    raise ValueError('批次引用的搜索报告已变化，请重新读取酒店列表')
                return run_batch(output, batch, current, adb_path, adb_serial, stop, emit)
        except FileLockBusy as exc:
            raise RuntimeError('这份酒店详情批次正在另一个工作台运行') from exc

    return job
