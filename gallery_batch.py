"""当前已确认图集的有限翻页采集，逐页保留成功与缺失记录。"""
from contextlib import nullcontext
import io
import json
import logging
import uuid
from pathlib import Path

from PIL import Image

from gallery_cache import GalleryCandidateSession
from gallery_capture import capture_current_gallery_frame, capture_display_fallback, gallery_position, read_gallery_screenshot
from gallery_layout import viewer_region
from hotel_gallery_review import stable_gallery_review

logger = logging.getLogger(__name__)


def swipe_gallery_page(adb, region, stop):
    if stop.is_set():
        raise InterruptedError('图集采集已取消')
    adb.ensure_foreground()
    left, top, right, bottom = region
    mid = str((top + bottom) // 2)
    adb.run('shell', 'input', 'swipe', str(round(left + (right - left) * .8)), mid,
            str(round(left + (right - left) * .2)), mid, '350')
    if stop.wait(2):
        raise InterruptedError('图集采集已取消')


def collect_gallery_pages(adb, baseline, region, output, object_key, confirmed_category, stop, *,
                          max_pages=30, save_display_fallback=False, expected_start=None, display_only=False,
                          resume_from=None, stop_on_unverified=False):
    # /* ===== 步骤1：建立任务记录；数据源：当前已确认图集；操作：1) 限定页数 2) 创建独立进度文件 ===== */
    logger.info('开始图集分页任务')
    if not isinstance(max_pages, int) or isinstance(max_pages, bool) or not 1 <= max_pages <= 500:
        raise ValueError('单次图集页数须在1至500之间')
    if region is not None:
        left, top, right, bottom = region
        if not 0 <= left < right or not 0 <= top < bottom:
            raise ValueError('主图区边界无效')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    path = output / f'gallery-run-{uuid.uuid4().hex}.json'
    record = {'status': 'running', 'object_key': object_key, 'category': confirmed_category,
              'pages': [], 'complete': False, 'category_verification': 'operator_confirmed',
              'source_method': 'android_gallery_viewer', 'report_file': str(path.resolve())}
    if expected_start is not None:
        record.update(entry_mode='current_viewer', requested_start=expected_start[0], display_total=expected_start[1])
    if save_display_fallback:
        record['display_fallback_enabled'] = True
    if display_only:
        record.update(capture_mode='display_only', run_id=path.stem.removeprefix('gallery-run-'))
    if resume_from is not None:
        record.update(resume_from=resume_from, entry_mode='verified_previous_viewer')
    # 1.1 原子替换进度；不覆盖之前任务，不将显示总数当作已采数量。
    def checkpoint():
        temporary = path.with_suffix('.part')
        try:
            temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
            temporary.replace(path)
        finally:
            # 写入或替换失败都不能在输出目录留下半个文件。
            temporary.unlink(missing_ok=True)
    checkpoint()
    logger.info('图集任务记录建立完成')
    # /* ===== 步骤2：采集并翻页；数据源：当前页码和缓存会话；操作：1) 逐页记录 2) 不前进即停止 ===== */
    logger.info('开始连续读取图集')
    try:
        with (nullcontext() if display_only else GalleryCandidateSession(adb, baseline)) as session:
            previous = None
            previous_digest = resume_from['sha256'] if resume_from else None
            for _ in range(max_pages):
                if stop.is_set():
                    raise InterruptedError('图集采集已取消')
                adb.ensure_foreground()
                xml = adb.snapshot()
                position = gallery_position(xml, confirmed_category)
                if previous is None and expected_start is not None and position != expected_start:
                    raise ValueError('开始续采前图集页码或显示总数发生变化')
                if previous is None and display_only and expected_start is None and position[0] != 1:
                    raise ValueError('从网格启动时应读取图集第一页')
                current_region = viewer_region(xml, confirmed_category) if region is None else region
                if previous is not None and position != (previous[0] + 1, previous[1]):
                    record['status'] = 'page_not_advanced' if position == previous else 'page_changed_unexpectedly'
                    break
                # 2.1 无匹配与歧义保留为缺失，不阻止采集后续页。
                if display_only:
                    if stop.is_set():
                        raise InterruptedError('图集采集已取消')
                    viewer_frames = [xml]
                    with Image.open(io.BytesIO(read_gallery_screenshot(adb))) as screen:
                        if screen.width * screen.height > 20_000_000:
                            raise ValueError('截图尺寸超出限制')
                        result = capture_display_fallback(adb, screen, xml, current_region, output, object_key,
                                                          confirmed_category, stop, check_region=viewer_region,
                                                          observe_viewer=viewer_frames.append)
                    digest = result.get('sha256')
                    if digest and digest == previous_digest:
                        result = {'status': 'display_unverified', 'display_fallback_status': 'repeated_pixels'}
                    previous_digest = digest
                    record['display_total'] = position[1]
                else:
                    result = capture_current_gallery_frame(adb, baseline, current_region, output, object_key,
                                                           confirmed_category, stop, candidate_session=session,
                                                           save_display_fallback=save_display_fallback,
                                                           expected_position=position)
                adb.ensure_foreground()
                after = adb.snapshot()
                if gallery_position(after, confirmed_category) != position:
                    raise ValueError('采集期间页码被外部操作改变')
                if display_only and result['status'] == 'display_saved':
                    result.update(stable_gallery_review([*viewer_frames, after], position, current_region))
                if result['status'] in {'saved', 'display_saved'} and result['gallery_index'] != position[0]:
                    raise ValueError('保存图片与预期页码不一致')
                record['pages'].append({'index': position[0], 'total': position[1], 'result': result})
                checkpoint()
                if stop_on_unverified and result['status'] != 'display_saved':
                    record['status'] = 'page_unverified'
                    break
                if position[0] == position[1]:
                    record['status'] = 'end_reached'
                    break
                if len(record['pages']) == max_pages:
                    record['status'] = 'page_limit'
                    break
                # 2.2 只在当前已核验主图区内横向滑动，取消或切出携程即停止。
                swipe_gallery_page(adb, current_region, stop)
                previous = position
    except InterruptedError:
        record['status'] = 'cancelled'
    except Exception as exc:
        record.update(status='error', error_type=type(exc).__name__, error=str(exc))
    finally:
        # 末次写入失败时保留已采页面并把失败写进记录，不把结果丢给调用方。
        try:
            checkpoint()
        except OSError as exc:
            record['export_error'] = str(exc)
            logger.warning('图集进度写入失败，已采页面仍返回：%s', exc)
        logger.info('图集连续读取结束：%s', record['status'])
    return record
