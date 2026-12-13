"""Resume booking observations for an ordered selection of catalog sights."""

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from subprocess import SubprocessError
from xml.etree import ElementTree as ET

from local_locks import exclusive_file_lock
from object_identity import OBJECT_REF
from runner import Adb
from sight_booking_scan import (
    COLUMNS, MAX_SCREENS, REPORT_FILE, booking_csv, booking_rows, booking_screen,
    capture_sight_booking, open_sight_booking, read_sight_booking,
)
from sight_review_navigation import (
    SearchMissError, SightManualAction, cancellation_check, compact_address,
    home_search, normalize_name, read_screen, search_editor, wait_for,
)
from workbench_app_jobs import resolve_app_job_object, sight_navigation_address
from workbench_result_files import open_output_file


SOURCE = 'android_sight_booking_batch'
BATCH_FILE = re.compile(r'sight-booking-batch-([0-9a-f]{32})\.json')
BATCH_ID = re.compile(r'[0-9a-f]{32}')
MAX_SIGHTS = 20
MAX_BATCH_BYTES = 128 * 1024
RECORDED_REASONS = {'screen_limit', 'repeated_screen', 'no_new_products', 'scroll_unverified'}


def batch_path(output, batch_id):
    if not isinstance(batch_id, str) or not BATCH_ID.fullmatch(batch_id):
        raise ValueError('景点门票批次编号无效')
    return output / f'sight-booking-batch-{batch_id}.json'


def validate_batch(batch, batch_id):
    if (not isinstance(batch, dict) or batch.get('source_method') != SOURCE or batch.get('batch_id') != batch_id
            or batch.get('complete') is not False or type(batch.get('max_pages')) is not int
            or not 1 <= batch['max_pages'] <= MAX_SCREENS):
        raise ValueError('景点门票批次资料无效')
    items = batch.get('items')
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_SIGHTS:
        raise ValueError('景点门票批次没有有效清单')
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get('object_ref'), str)
                or not OBJECT_REF.fullmatch(item['object_ref']) or not item['object_ref'].startswith('sight-')
                or not isinstance(item.get('name'), str) or not 1 <= len(item['name']) <= 160
                or not isinstance(item.get('address'), str) or not 5 <= len(item['address']) <= 160
                or any(not character.isprintable() for character in item['address'])
                or item.get('status') not in ('pending', 'running', 'recorded', 'retry')
                or any(not isinstance(item[key], str) or not REPORT_FILE.fullmatch(item[key])
                       for key in ('attempt', 'fallback') if key in item)):
            raise ValueError('景点门票批次的景点记录无效')
    if len({item['object_ref'] for item in items}) != len(items):
        raise ValueError('批次内每个景点只可选择一次')
    if len({(normalize_name(item['name']), compact_address(item['address'])) for item in items}) != len(items):
        raise ValueError('批次中有同名同址的景点，请核对本地目录后只选其中一个')


def load_batch(output, batch_id):
    output = Path(output).resolve()
    try:
        with open_output_file(output, batch_path(output, batch_id)) as stream:
            raw = stream.read(MAX_BATCH_BYTES + 1)
        if len(raw) > MAX_BATCH_BYTES:
            raise ValueError('景点门票批次文件过大')
        batch = json.loads(raw)
    except (OSError, RecursionError) as exc:
        raise ValueError('无法读取这份景点门票批次') from exc
    validate_batch(batch, batch_id)
    return batch


def save_batch(output, batch):
    path = batch_path(output, batch['batch_id'])
    if path.is_symlink() or path.is_junction():
        raise ValueError('景点门票批次必须保存在当前数据目录')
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


def linked_observation(output, batch, item, filename):
    if filename is None:
        return None
    try:
        report = read_sight_booking(output, filename)
        if (report.get('booking_batch_id') != batch['batch_id']
                or report.get('catalog_object_ref') != item['object_ref']
                or report.get('name') != item['name'] or report.get('max_pages') != batch['max_pages']
                or not isinstance(report.get('context'), dict)
                or not isinstance(report['context'].get('address'), str)
                or compact_address(report['context']['address']) != compact_address(item['address'])):
            return None
        count = sum(1 for _ in booking_rows(report, filename))
    except (OSError, ValueError, TypeError):
        return None
    if len(report['screens']) > batch['max_pages']:
        return None
    reason = report.get('reason')
    status = ('recorded' if count and report.get('status') == 'partial' and isinstance(reason, str)
              and reason in RECORDED_REASONS else 'partial_observation')
    return filename, report, count, status


def best_observation(output, batch, item):
    current = linked_observation(output, batch, item, item.get('attempt'))
    if current and current[3] == 'recorded':
        return current
    fallback = linked_observation(output, batch, item, item.get('fallback'))
    return max((entry for entry in (current, fallback) if entry),
               key=lambda entry: (entry[2] > 0, len(entry[1]['screens']), entry[2]), default=None)


def batch_summary(output, batch):
    items = []
    for item in batch['items']:
        row = {key: item[key] for key in ('object_ref', 'name', 'status', 'stop_reason', 'error') if key in item}
        found = best_observation(output, batch, item)
        if found:
            filename, report, count, status = found
            row.update(report_file=filename, screen_count=len(report['screens']), observation_count=count,
                       report_state=status)
            if status == 'recorded':
                row.update(status=status, stop_reason=report['reason'])
                row.pop('error', None)
        if row['status'] in ('recorded', 'running') and row.get('report_state') != 'recorded':
            row['status'] = 'retry'
        items.append(row)
    recorded_count = sum(item['status'] == 'recorded' for item in items)
    reason = batch.get('reason')
    if reason == 'batch_recorded' and recorded_count < len(items):
        reason = 'items_need_retry'
    return dict(batch, items=items, reason=reason, recorded_count=recorded_count,
                exportable_count=sum(bool(item.get('observation_count')) for item in items))


def open_sight_booking_batch_csv(output, filename):
    match = BATCH_FILE.fullmatch(filename) if isinstance(filename, str) else None
    if match is None:
        raise ValueError('景点门票批次文件名无效')
    output = Path(output).resolve()
    batch = load_batch(output, match[1])

    def rows():
        for position, item in enumerate(batch['items'], 1):
            if found := best_observation(output, batch, item):
                source, report, _, status = found
                for row in booking_rows(report, source):
                    yield [batch['batch_id'], position, status, *row]

    return booking_csv(('batch_id', 'batch_position', 'batch_item_state', *COLUMNS), rows())


def return_to_search(device, previous, stop):
    def search_entry(root):
        home = home_search(root)
        return home if home is not None else search_editor(root)

    root = read_screen(device, stop)
    if search_entry(root) is not None:
        return
    context, *_ = booking_screen(ET.tostring(root, encoding='unicode'), previous['name'])
    if compact_address(context['address']) != compact_address(previous['address']):
        raise ValueError('上一景点的地址已变，请回到携程首页再继续')
    device.ensure_foreground()
    cancellation_check(stop)
    device.run('shell', 'input', 'keyevent', 'KEYCODE_BACK')
    wait_for(device, stop, search_entry, '未确认返回搜索，请回到携程首页再继续')


def run_batch(output, batch, adb_path, adb_serial, stop, emit):
    batch['reason'] = 'running'
    save_batch(output, batch)
    previous = None
    connected = False
    with Adb(adb_path, serial=adb_serial, ui_backend='uiautomator2') as device:
        for item in batch['items']:
            if stop.is_set():
                batch['reason'] = 'cancelled'
                break
            if (found := best_observation(output, batch, item)) and found[3] == 'recorded':
                item['status'] = 'recorded'
                continue
            if found:
                item['fallback'] = found[0]
            filename = f'sight-booking-{uuid.uuid4().hex}.json'
            item.update(status='running', attempt=filename)
            item.pop('error', None)
            item.pop('stop_reason', None)
            save_batch(output, batch)
            name = item['name']
            emit(f'正在核对景点门票 {name}')
            reason, error = 'needs_attention', ''
            try:
                if not connected:
                    device.connect()
                    connected = True
                if previous is not None:
                    return_to_search(device, previous, stop)
                navigation = open_sight_booking(device, name, item['address'], stop)
                catalog = {'object_ref': item['object_ref'], 'address': item['address'],
                           'file': f"{item['object_ref']}-object.json", 'navigation': navigation,
                           'batch_id': batch['batch_id']}
                report = capture_sight_booking(device, output, name, stop, max_pages=batch['max_pages'],
                                               emit=emit, catalog=catalog, filename=filename)
                reason = report['reason']
            except SearchMissError as exc:
                reason, error = 'search_not_found', str(exc)
            except SightManualAction as exc:
                reason, error = 'requires_manual_action', str(exc)
            except InterruptedError:
                reason = 'cancelled'
            except (RuntimeError, OSError, ValueError, SubprocessError) as exc:
                error = str(exc)
            if reason in RECORDED_REASONS:
                previous = item
                found = linked_observation(output, batch, item, filename)
                if found and found[3] == 'recorded':
                    item.update(status='recorded', stop_reason=reason)
                    save_batch(output, batch)
                    continue
                reason = 'no_products_observed'
            item.update(status='retry', stop_reason=reason)
            if error:
                item['error'] = error
            if reason in ('search_not_found', 'no_products_observed'):
                if reason == 'search_not_found':
                    previous = None
                save_batch(output, batch)
                continue
            batch['reason'] = reason
            break
        else:
            batch['reason'] = ('batch_recorded' if all(item['status'] == 'recorded' for item in batch['items'])
                               else 'items_need_retry')
    save_batch(output, batch)
    return batch_summary(output, batch)


def prepare_sight_booking_batch(request, output, adb_path, *, adb_serial=None):
    if not adb_path:
        raise ValueError('景点门票批次需要配置 Android 模拟器')
    output = Path(output).resolve()
    if 'batch_id' in request:
        if set(request) != {'mode', 'batch_id'}:
            raise ValueError('继续批次时沿用已保存的景点和屏数')
        batch_id = request['batch_id']
        load_batch(output, batch_id)
        batch = None
    else:
        refs = request.get('object_refs')
        if (not isinstance(refs, list) or not 1 <= len(refs) <= MAX_SIGHTS
                or not all(isinstance(ref, str) and OBJECT_REF.fullmatch(ref) for ref in refs)
                or len(set(refs)) != len(refs)):
            raise ValueError('请选择 1 至 20 个不同的本地景点')
        pages = request.get('max_pages', 5)
        if type(pages) is not int or not 1 <= pages <= MAX_SCREENS:
            raise ValueError('每个景点预订页读取屏数须为 1 至 20')
        items = []
        for ref in refs:
            evidence = resolve_app_job_object({'object_ref': ref}, output, expected_kind='sight')
            try:
                address = sight_navigation_address(output, evidence, purpose='加入景点门票批次')
            except ValueError as exc:
                raise ValueError(f"{evidence['name']}：{exc}") from exc
            items.append({'object_ref': ref, 'name': evidence['name'], 'address': address, 'status': 'pending'})
        batch_id = uuid.uuid4().hex
        batch = {'source_method': SOURCE, 'batch_id': batch_id, 'max_pages': pages, 'items': items,
                 'complete': False, 'created_at': datetime.now(timezone.utc).isoformat()}
        validate_batch(batch, batch_id)

    def job(stop, emit):
        lock = batch_path(output, batch_id).with_suffix('.lock')
        if lock.is_symlink() or lock.is_junction():
            raise ValueError('景点门票批次锁必须保存在当前数据目录')
        with exclusive_file_lock(lock):
            current = load_batch(output, batch_id) if batch is None else batch
            return run_batch(output, current, adb_path, adb_serial, stop, emit)

    return job
