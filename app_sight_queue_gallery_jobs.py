"""Run a queue object's App gallery independently from its review checkpoint."""

import uuid
from pathlib import Path

from mobile_sight_queue import MAX_QUEUE_GALLERY_RUNS, load_sight_queue, lock_sight_queue, save_sight_queue
from runner import Adb
from sight_gallery_checkpoint import pending_has_saved_pages, recover_pending_gallery
from sight_photo_gallery import QUEUE_GALLERY_IDENTITY, capture_sight_photo_gallery
from sight_queue_gallery_export import linked_segment_follows, open_linked_gallery
from sight_review_navigation import open_sight_reviews


def queue_item(queue, ref):
    item = next((item for item in queue['items'] if item['object_ref'] == ref), None)
    if item is None:
        raise ValueError('所选景点不在这份点评队列中')
    return item


def saved_segment(output, queue_id, item, run_id):
    report, stream = open_linked_gallery(output, queue_id, item, run_id)
    with stream:
        return dict(report, file=str(output / f'sight-photo-gallery-{run_id}.json'))


def record_segment(output, queue, item, report, previous):
    if not linked_segment_follows(report, previous):
        raise ValueError('图集页码或来源与上次保存的照片不连续')
    item.setdefault('gallery_runs', []).append(report['run_id'])
    item.update(gallery_last_page=report['last_page'], gallery_total=report['gallery_total'])
    item.pop('gallery_pending_run_id', None)
    save_sight_queue(output, queue)
    return report


def run_queue_gallery(output, queue, item, pages, adb_path, adb_serial, stop, emit):
    if stop.is_set():
        return {'reason': 'cancelled', 'complete': False}
    queue_id = queue['queue_id']
    saved = item.get('gallery_runs', [])
    previous = saved_segment(output, queue_id, item, saved[-1]) if saved else None
    name = item['name']
    context = {'queue_id': queue_id, 'object_ref': item['object_ref'], 'object_id': item['object_id'],
               'queue_identity_verification': QUEUE_GALLERY_IDENTITY}
    pending = item.get('gallery_pending_run_id')
    if pending:
        try:
            report = saved_segment(output, queue_id, item, pending)
        except (FileNotFoundError, ValueError):
            if pending_has_saved_pages(output, pending):
                try:
                    recover_pending_gallery(output, pending, queue_context={**context, 'name': name}, stop=stop)
                except InterruptedError:
                    return {'reason': 'cancelled', 'complete': False}
                report = saved_segment(output, queue_id, item, pending)
                emit(f"已恢复 {name} 中断前保存的图集")
                return record_segment(output, queue, item, report, previous)
        else:
            emit(f"已恢复 {item['name']} 上次保存的图集")
            return record_segment(output, queue, item, report, previous)

    if previous and previous['last_page'] == previous['gallery_total']:
        emit(f"{item['name']} 已保存到图集末页")
        return previous
    if not adb_path:
        raise ValueError('采集队列图集需要配置 Android 模拟器')
    if len(saved) >= MAX_QUEUE_GALLERY_RUNS:
        raise ValueError('此景点的图集分段数量已达上限，请另建队列')

    run_id = uuid.uuid4().hex
    item['gallery_pending_run_id'] = run_id
    save_sight_queue(output, queue)
    with Adb(adb_path, serial=adb_serial, ui_backend='uiautomator2') as device:
        device.connect()
        if previous is None:
            open_sight_reviews(device, name, item['address'], stop, require_address_search=True,
                               require_full_search_address=True)
        emit(f'开始读取 {name} 的图集')
        result = capture_sight_photo_gallery(device, output, name, stop, max_pages=pages,
                                             resume_run=previous['run_id'] if previous else None,
                                             run_id=run_id, queue_context=context)
    if not result.get('page_count'):
        return dict(result, **context)
    report = saved_segment(output, queue_id, item, run_id)
    return record_segment(output, queue, item, report, previous)


def prepare_sight_queue_gallery_job(request, output, adb_path, *, adb_serial=None):
    if request.keys() - {'mode', 'queue_id', 'object_ref', 'pages'}:
        raise ValueError('队列图集只接受景点编号、队列编号和页数参数')
    pages = request.get('pages', 10)
    if type(pages) is not int or not 1 <= pages <= 500:
        raise ValueError('景点图集页数上限须为 1 至 500')
    output = Path(output).resolve()
    queue_id, ref = request.get('queue_id'), request.get('object_ref')
    try:
        queue_item(load_sight_queue(output, queue_id), ref)
    except FileNotFoundError as exc:
        raise ValueError(str(exc)) from exc

    def collect(stop, emit):
        with lock_sight_queue(output, queue_id):
            queue = load_sight_queue(output, queue_id)
            item = queue_item(queue, ref)
            return run_queue_gallery(output, queue, item, pages, adb_path, adb_serial, stop, emit)

    return collect
