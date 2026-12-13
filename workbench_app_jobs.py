"""Adapt existing Android collectors to the workbench task contract."""
import logging
import re
from pathlib import Path
from xml.etree import ElementTree as ET

from ai_capture import capture_ai
from gallery_entry import capture_ai_gallery, capture_ai_gallery_to_end
from hotel_gallery_archive import RUN_ID as HOTEL_GALLERY_RUN_ID
from hotel_review_entry import HotelReviewEntry, checked_detail_entry, review_display_count
from hotel_review_thumbnails import REVIEW_THUMBNAIL_KINDS
from mobile_expansion import EXPANSION_LABELS
from object_identity import positive_identity, read_evidence, resolve_object_ref
from runner import Adb, collect
from sight_review_navigation import open_sight_reviews, read_screen, tap, wait_for

logger = logging.getLogger(__name__)


def resolve_app_job_object(request, output, *, expected_kind=None):
    object_ref = request.get('object_ref', '')
    if object_ref == '':
        return None
    if not isinstance(object_ref, str):
        raise ValueError('对象引用必须为文本')
    if request.get('name', '') != '' or request.get('resource_id', '') != '':
        raise ValueError('从本地目录选择对象时，请清空手填名称和对象 ID')
    evidence = resolve_object_ref(output, object_ref)
    kind = evidence['kind']
    if (expected_kind is not None and kind != expected_kind) or request.get('kind', kind) != kind:
        raise ValueError('所选对象与任务类型不一致')
    return evidence


def sight_navigation_address(folder, evidence, *, purpose='自动打开点评'):
    path = folder / f"{evidence['object_ref']}-object.json"
    try:
        data = read_evidence(path)
    except (OSError, ValueError) as exc:
        raise ValueError(f'{purpose}需要带地址的景点详情快照。请先读取该景点的网页详情。') from exc
    if (data.get('kind') != 'sight' or positive_identity(data.get('resource_id')) != evidence['object_id']
            or data.get('name') != evidence['name']):
        raise ValueError('景点详情快照与所选对象不一致，请重新读取详情。')
    addresses = set()
    for section in ('details', 'comment_info'):
        info = data.get(section)
        address = info.get('address') if isinstance(info, dict) else None
        if isinstance(address, str) and address.strip():
            addresses.add(address.strip())
    if len(addresses) != 1:
        raise ValueError('本地快照缺少可核对的唯一景点地址，请更新详情快照。')
    address = addresses.pop()
    if not 5 <= len(address) <= 160 or any(not char.isprintable() for char in address):
        raise ValueError(f'本地景点地址格式无法用于{purpose}。')
    return address


def open_hotel_review_entry(device, name, address, stop):
    entry, count, shown, detail_hash = checked_detail_entry(read_screen(device, stop), name, address)
    tap(device, entry, stop)

    def confirm(root):
        visible_count = review_display_count(root)
        if visible_count is None:
            return None
        if visible_count != count:
            raise ValueError('酒店详情与点评列表显示的条数不一致，请手动核对。')
        return HotelReviewEntry(ET.tostring(root, encoding='unicode'), count, shown, detail_hash)

    return wait_for(device, stop, confirm, '未识别到酒店的全部点评，请在 App 打开后手动采集。')


def prepare_app_job(request, output, adb_path, *, adb_serial=None):
    # /* ===== 步骤1：核对手机任务；数据源：工作台表单；操作：1) 验证模式和身份 2) 固定采集预算 ===== */
    logger.info('开始核对手机采集参数')
    mode = request.get('mode')
    kind = request.get('kind', 'hotel')
    name = request.get('name', '')
    resource_id = request.get('resource_id', '')
    evidence = resolve_app_job_object(request, output) if mode == 'app_reviews' else None
    if evidence is not None:
        kind, name, resource_id = evidence['kind'], evidence['name'], evidence['object_id']
    limit = request.get('limit', 500)
    pages = request.get('max_pages', 10)
    display_fallback = request.get('gallery_display_fallback', False)
    display_only = request.get('gallery_display_only', False)
    gallery_to_end = request.get('gallery_to_end', False)
    gallery_start_page = request.get('gallery_start_page')
    gallery_resume_run = request.get('gallery_resume_run', '')
    expand_reviews = request.get('expand_reviews', False)
    reuse_expansions = request.get('reuse_expansions', False)
    refresh = request.get('refresh', False)
    save_visible_ai = request.get('save_visible_ai', False)
    expand_first_ai = request.get('expand_first_ai', False)
    save_review_thumbnails = request.get('save_review_thumbnails', False)
    auto_open_sight = request.get('auto_open_sight', False)
    open_hotel = request.get('open_hotel_reviews', False)
    hotel_address = request.get('hotel_detail_address', '')
    swipes = request.get('max_swipes', max(1500, limit * 8) if type(limit) is int else 1500)
    if mode not in {'app_ai', 'app_gallery', 'app_reviews'} or kind not in {'hotel', 'sight', 'restaurant', 'shopping'}:
        raise ValueError('请选择支持的手机采集类型')
    if mode in {'app_ai', 'app_gallery'} and kind != 'hotel':
        raise ValueError('AI总结和图集当前仅支持酒店')
    if not isinstance(name, str) or (mode != 'app_gallery' and not name.strip()) or not adb_path:
        raise ValueError('手机采集需要对象名称和ADB路径')
    if not isinstance(resource_id, str) or not re.fullmatch(r'[0-9]{1,20}', resource_id) or int(resource_id) <= 0:
        raise ValueError('请填写正整数对象 ID')
    if type(limit) is not int or not 1 <= limit <= 100000:
        raise ValueError('目标评论条数须为1至100000')
    if type(pages) is not int or not 1 <= pages <= 500:
        raise ValueError('图集页数须为1至500')
    if mode == 'app_gallery' and (type(display_fallback) is not bool or type(display_only) is not bool
                                  or (display_only and display_fallback)):
        raise ValueError('请选择一种图集画面保存方式')
    if mode == 'app_gallery' and (type(gallery_to_end) is not bool or (gallery_to_end and not display_only)):
        raise ValueError('连续采集需要启用直接保存大图画面')
    if mode == 'app_gallery' and (not isinstance(gallery_resume_run, str)
                                  or (gallery_resume_run and (not HOTEL_GALLERY_RUN_ID.fullmatch(gallery_resume_run)
                                                              or not display_only or gallery_start_page is not None))):
        raise ValueError('请选择有效的图集续采记录')
    if mode == 'app_gallery' and gallery_start_page is not None and (
            type(gallery_start_page) is not int or not 1 <= gallery_start_page <= 1000000):
        raise ValueError('图集起始页码须为正整数')
    if mode == 'app_reviews' and (type(expand_reviews) is not bool or (expand_reviews and kind not in EXPANSION_LABELS)):
        raise ValueError('尝试展开正文选项无效')
    if type(reuse_expansions) is not bool or (reuse_expansions and (mode != 'app_reviews' or not expand_reviews)):
        raise ValueError('只补缺失长评需要启用 App 点评的展开长评选项')
    if mode == 'app_reviews' and type(refresh) is not bool:
        raise ValueError('重新读取选项无效')
    if type(save_visible_ai) is not bool or (save_visible_ai and (mode != 'app_reviews' or kind != 'hotel')):
        raise ValueError('首屏 AI 总结仅用于酒店点评任务')
    if type(expand_first_ai) is not bool or (expand_first_ai and not save_visible_ai):
        raise ValueError('尝试展开需要同时启用保存酒店首屏 AI 总结')
    if type(save_review_thumbnails) is not bool or (save_review_thumbnails and
                                                    (mode != 'app_reviews' or kind not in REVIEW_THUMBNAIL_KINDS)):
        raise ValueError('点评裁图仅用于 App 点评任务')
    if type(swipes) is not int or not 1 <= swipes <= 800000:
        raise ValueError('滑动次数须为1至800000')
    name, folder = name.strip(), Path(output).resolve()
    if type(auto_open_sight) is not bool or (auto_open_sight and (evidence is None or kind != 'sight')):
        raise ValueError('请从本地目录选择景点后启用自动打开点评。')
    address = sight_navigation_address(folder, evidence) if auto_open_sight else None
    if type(open_hotel) is not bool or (open_hotel and (mode != 'app_reviews' or kind != 'hotel')):
        raise ValueError('从详情打开点评仅适用于酒店点评任务。')
    if open_hotel and (not isinstance(hotel_address, str) or not 5 <= len(hotel_address.strip()) <= 160
                       or not hotel_address.strip().isprintable()):
        raise ValueError('请填写酒店详情显示的完整地址。')
    logger.info('手机采集参数核对完成')

    def job(stop, emit):
        # /* ===== 步骤2：运行手机采集；数据源：已校验参数；操作：1) 连接设备 2) 传递停止事件并释放 ===== */
        logger.info('开始工作台手机采集')
        if stop.is_set():
            logger.info('手机采集启动前已取消')
            return {'reason': 'cancelled', 'complete': False}
        emit('请保持手机解锁，并停留在指定对象页面')
        try:
            # 2.1 上下文管理器确保连接失败和异常路径也清理设备会话。
            with Adb(adb_path, serial=adb_serial, ui_backend='uiautomator2') as device:
                device.connect()
                if mode == 'app_ai':
                    result = capture_ai(device, kind, name, resource_id, folder, stop)
                elif mode == 'app_gallery' and gallery_to_end:
                    result = capture_ai_gallery_to_end(device, resource_id, folder, stop, emit, max_pages=pages,
                                                       start_page=gallery_start_page,
                                                       resume_run=gallery_resume_run or None)
                elif mode == 'app_gallery':
                    options = {}
                    if display_fallback:
                        options['save_display_fallback'] = True
                    if display_only:
                        options['display_only'] = True
                    if gallery_start_page is not None:
                        options['start_page'] = gallery_start_page
                    if gallery_resume_run:
                        options['resume_run'] = gallery_resume_run
                    result = capture_ai_gallery(device, resource_id, folder, stop, max_pages=pages,
                                                **options)
                else:
                    options = {}
                    if address is not None:
                        emit('正在核对景点地址并打开 App 点评')
                        options['sight_navigation'] = open_sight_reviews(device, name, address, stop)
                    if open_hotel:
                        emit('正在核对酒店名称、地址与点评条数')
                        options['hotel_entry'] = open_hotel_review_entry(device, name, hotel_address, stop)
                    if expand_reviews:
                        options['expand_reviews'] = True
                        if reuse_expansions:
                            options.update(reuse_expansions=True, refresh=True)
                    if refresh:
                        options['refresh'] = True
                    if save_visible_ai:
                        options.update(save_visible_ai=True, refresh=True)
                    if expand_first_ai:
                        options['expand_first_ai'] = True
                    if save_review_thumbnails:
                        options.update(save_review_thumbnails=True, refresh=True)
                    if evidence is not None:
                        options.update(identity_source=evidence['identity_source'],
                                       identity_evidence=evidence['identity_evidence'])
                    result = collect(device, kind, name, folder, limit, swipes, stop, emit, object_id=resource_id,
                                     **options)
        except InterruptedError:
            logger.info('手机采集已取消')
            return {'reason': 'cancelled', 'complete': False}
        emit('本次手机任务结束，请查看报告中的覆盖范围')
        logger.info('工作台手机采集结束')
        return result
    return job
