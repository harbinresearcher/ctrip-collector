"""从酒店住客图集网格或当前大图启动AI优选图片采集。"""
import hashlib
import io
import logging
import re
import subprocess
import xml.etree.ElementTree as ET

from pathlib import Path

from PIL import Image

from ai_capture import parse_gallery
from core import bounds
from gallery_batch import collect_gallery_pages, swipe_gallery_page
from gallery_cache import cache_snapshot
from gallery_capture import gallery_position, read_gallery_screenshot
from gallery_layout import viewer_region
from hotel_gallery_archive import hotel_gallery_checkpoint
from hotel_gallery_review import REVIEW_FIELDS, visible_gallery_review
from workbench_result_files import open_output_file

logger = logging.getLogger(__name__)


def resume_gallery(adb, folder, object_key, run_id, stop, max_pages, *, stop_on_unverified=False):
    anchor = hotel_gallery_checkpoint(folder, run_id)
    if anchor['object_key'] != object_key:
        raise ValueError('所选续采记录与酒店编号不一致')
    index, total = anchor['confirmed_page'], anchor['display_total']
    region = tuple(anchor['crop_bounds'])
    prior_review = anchor.get('review_context')

    def confirm_viewer():
        adb.ensure_foreground()
        xml = adb.snapshot()
        if gallery_position(xml, 'AI优选') != (index, total) or viewer_region(xml, 'AI优选') != region:
            raise ValueError(f'请回到同一图集第 {index}/{total} 页再续采')
        if prior_review and visible_gallery_review(xml, (index, total), region) != {
                key: prior_review[key] for key in REVIEW_FIELDS[:-1]}:
            raise ValueError('当前页点评资料与保存的图片页不一致')

    confirm_viewer()
    if stop.is_set():
        raise InterruptedError('图集采集已取消')
    digest = anchor['sha256']
    with open_output_file(folder, folder / f'display-{digest}.png') as saved:
        payload = saved.read(anchor['bytes'] + 1)
    if len(payload) != anchor['bytes'] or hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError('已保存的图集图片校验值不一致')
    with Image.open(io.BytesIO(payload)) as previous, Image.open(io.BytesIO(read_gallery_screenshot(adb))) as current:
        left, top, right, bottom = region
        if (current.width * current.height > 20_000_000 or right > current.width or bottom > current.height
                or previous.size != tuple(anchor['dimensions'])
                or current.crop(region).convert('RGB').tobytes() != previous.convert('RGB').tobytes()):
            raise ValueError('当前图片与保存的图集断点不一致')
    confirm_viewer()
    swipe_gallery_page(adb, region, stop)
    reference = {'run_id': run_id, 'confirmed_page': index, 'sha256': digest}
    return collect_gallery_pages(adb, None, None, folder, object_key, 'AI优选', stop, max_pages=max_pages,
                                 expected_start=(index + 1, total), display_only=True, resume_from=reference,
                                 stop_on_unverified=stop_on_unverified)


def capture_ai_gallery(adb, resource_id, output, stop, *, max_pages=30, save_display_fallback=False, start_page=None,
                       display_only=False, resume_run=None, stop_on_unverified=False):
    # /* ===== 步骤1：验证网格入口；数据源：用户打开的住客图集；操作：1) 验证酒店ID 2) 点击前记录缓存 ===== */
    logger.info('开始准备AI图集采集')
    if (not isinstance(resource_id, str) or not re.fullmatch(r'[0-9]{1,20}', resource_id)
            or int(resource_id) <= 0 or type(max_pages) is not int or not 1 <= max_pages <= 500):
        raise ValueError('请填写正整数酒店ID和1至500页采集上限')
    if start_page is not None and (type(start_page) is not int or not 1 <= start_page <= 1000000):
        raise ValueError('起始页码须为正整数')
    if stop.is_set():
        raise InterruptedError('图集采集已取消')
    object_key = 'hotel-' + str(int(resource_id))
    if resume_run is not None:
        if not display_only or start_page is not None or save_display_fallback:
            raise ValueError('从保存记录续采时请选择直接保存大图画面')
        return resume_gallery(adb, Path(output).resolve(), object_key, resume_run, stop, max_pages,
                              stop_on_unverified=stop_on_unverified)
    capture_options = {'display_only': True} if display_only else {}
    if stop_on_unverified:
        capture_options['stop_on_unverified'] = True
    adb.ensure_foreground()
    xml = adb.snapshot()
    if start_page is not None:
        position = gallery_position(xml, 'AI优选')
        if position[0] != start_page:
            raise ValueError(f'手机当前页码为 {position[0]}/{position[1]}，与填写的起始页不一致')
        viewer_region(xml, 'AI优选')
        baseline = None if display_only else cache_snapshot(adb)
        logger.info('AI图集从已打开的大图第%s页开始读取', position[0])
        return collect_gallery_pages(adb, baseline, None, output, object_key, 'AI优选',
                                     stop, max_pages=max_pages, save_display_fallback=save_display_fallback,
                                     expected_start=position, **capture_options)
    metadata = parse_gallery(xml)
    nodes = [node for node in ET.fromstring(xml).iter('node') if node.get('package') == 'ctrip.android.view']
    labels = [n for n in nodes if n.get('text', '').strip() == f"AI优选 {metadata['selected_count']}"]
    if len(labels) != 1:
        raise ValueError('请打开住客晒图网格，并让AI优选分类可见')
    baseline = None if display_only else cache_snapshot(adb)
    # 1.1 按当前文字节点点击分类，不沿用历史坐标。
    def tap(box):
        if stop.is_set():
            raise InterruptedError('图集采集已取消')
        adb.ensure_foreground()
        left, top, right, bottom = box
        if not 0 <= left < right or not 0 <= top < bottom:
            raise ValueError('图集点击位置无效')
        adb.run('shell','input','tap',str((left+right)//2),str((top+bottom)//2))
        if stop.wait(1.5):
            raise InterruptedError('图集采集已取消')
    tap(bounds(labels[0]))
    logger.info('AI图集采集基线准备完成')

    # /* ===== 步骤2：打开首图；数据源：刷新后的网格；操作：1) 找首个可见大图 2) 验证首张再连续采集 ===== */
    logger.info('开始打开AI图集首张')
    adb.ensure_foreground()
    xml = adb.snapshot()
    metadata = parse_gallery(xml)
    nodes = [node for node in ET.fromstring(xml).iter('node') if node.get('package') == 'ctrip.android.view']
    windows = [bounds(n) for n in nodes if n.get('class') == 'android.widget.FrameLayout' and bounds(n)[:2] == [0,0]]
    if not windows:
        raise ValueError('无法识别图集网格窗口')
    _, _, width, height = max(windows,key=lambda b:b[2]*b[3])
    labels = [bounds(n) for n in nodes if n.get('text','').strip() == f"AI优选 {metadata['selected_count']}"]
    if len(labels) != 1:
        raise ValueError('AI图集分类不可见')
    # 2.1 小缩略图和背景排除；若网格停在中间，打开后页码检查会拒绝继续。
    images = [bounds(n) for n in nodes if n.get('class') == 'android.widget.ImageView']
    images = [b for b in images if 0 <= b[0] < b[2] <= width and labels[0][3] < b[1] < b[3] <= height
              and b[2]-b[0] >= width*.45 and b[3]-b[1] >= height*.08]
    if not images:
        raise ValueError('请将AI优选网格滚动到顶部，确保第一张图片可见')
    tap(min(images,key=lambda b:(b[1],b[0])))
    adb.ensure_foreground()
    if gallery_position(adb.snapshot(),'AI优选') != (1,metadata['selected_count']):
        raise ValueError('打开的不是AI图集首张，请回到网格顶部后重试')
    logger.info('AI图集首张已打开')
    return collect_gallery_pages(adb, baseline, None, output, object_key, 'AI优选', stop,
                                 max_pages=max_pages, save_display_fallback=save_display_fallback,
                                 **capture_options)


def capture_ai_gallery_to_end(adb, resource_id, output, stop, emit, *, max_pages, start_page=None, resume_run=None):
    folder = Path(output).resolve()
    segment = capture_ai_gallery(adb, resource_id, folder, stop, max_pages=max_pages, start_page=start_page,
                                 display_only=True, resume_run=resume_run, stop_on_unverified=True)
    latest = segment
    batches, saved_pages = 0, 0
    while True:
        pages = segment['pages']
        if pages:
            latest = segment
            batches += 1
            saved_pages += sum(page['result']['status'] == 'display_saved' for page in pages)
            emit(f"已读取第 {batches} 批，本次连续采集已保存 {saved_pages} 张照片")
        reason = 'report_write_failed' if segment.get('export_error') else segment['status']
        if reason != 'page_limit':
            break
        if stop.is_set():
            reason = 'cancelled'
            break
        try:
            segment = resume_gallery(adb, folder, segment['object_key'], segment['run_id'], stop, max_pages,
                                     stop_on_unverified=True)
        except InterruptedError:
            reason = 'cancelled'
            break
        except ValueError:
            reason = 'resume_unverified'
            break
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            reason = 'error'
            break
    return {**latest, 'continuous_batches': batches, 'continuous_saved_pages': saved_pages,
            'continuous_stop': reason}
