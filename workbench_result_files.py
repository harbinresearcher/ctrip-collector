"""Open known local task artifacts with strict path validation."""
import json
import logging
import os
import re
import stat
from pathlib import Path
from zipfile import is_zipfile

from hotel_review_thumbnails import REVIEW_THUMBNAIL_KINDS
from mobile_scoped_store import MOBILE_REVIEW_RUN_ID

logger = logging.getLogger(__name__)
HOTEL_REPORT = re.compile(r'app-hotel-[a-f0-9]{32}\.json')
SEARCH_PRODUCT_REPORT = re.compile(r'app-search-products-[a-f0-9]{32}\.json')
MAX_NATIVE_MEDIA_REPORT_BYTES = 1024 * 1024
MAX_NATIVE_MEDIA_ARCHIVE_BYTES = 128 * 1024 * 1024


def local_file(path):
    return (not path.is_symlink() and not path.is_junction() and path.is_file()
            and path.resolve().parent == path.parent)


def open_task_csv(output, snapshot, *, sample=False):
    # /* ===== 步骤1：核验当前任务；数据源：管理器状态快照；操作：1) 限定终态 2) 校验手机导出报告 ===== */
    logger.info('开始核验手机评论导出')
    if not isinstance(snapshot, dict) or snapshot.get('status') not in {'finished', 'cancelled', 'error'}:
        raise ValueError('当前没有已结束的采集任务')
    result = snapshot.get('result')
    if not isinstance(result, dict):
        raise ValueError('当前任务没有可下载报告')
    raw, kind = result.get('sample_csv' if sample else 'csv'), result.get('kind')
    if not isinstance(raw, str) or not raw or kind not in {'hotel', 'sight', 'restaurant', 'shopping'}:
        raise ValueError('当前任务没有手机评论CSV')
    # 1.1 只接受采集器已返回的绝对路径及对应类型的摘要文件名。
    path = Path(raw)
    if sample:
        run_id = result.get('run_id')
        valid = (isinstance(run_id, str) and re.fullmatch(r'[0-9]{8}T[0-9]{6}-[a-f0-9]{6}', run_id)
                 and path.name == f'{kind}-sample-{run_id}.csv')
    else:
        valid = re.fullmatch(rf'{kind}-(?:[0-9a-f]{{12}}|v2-[0-9a-f]{{24}})\.csv', path.name)
    if not path.is_absolute() or not valid:
        raise ValueError('手机评论CSV路径或文件名无效')
    return open_output_file(output, path)


def open_hotel_report(output, name):
    if not isinstance(name, str) or not HOTEL_REPORT.fullmatch(name):
        raise ValueError('酒店房型报告文件名无效')
    root = Path(output).resolve()
    return open_output_file(root, root / name)


def open_search_product_report(output, name):
    if not isinstance(name, str) or not SEARCH_PRODUCT_REPORT.fullmatch(name):
        raise ValueError('搜索报价报告文件名无效')
    root = Path(output).resolve()
    return open_output_file(root, root / name)


def open_review_thumbnails(output, snapshot, run):
    result = snapshot.get('result')
    if (snapshot.get('status') not in {'finished', 'cancelled', 'error'}
            or not isinstance(result, dict) or result.get('run_id') != run
            or not isinstance(run, str) or not MOBILE_REVIEW_RUN_ID.fullmatch(run)):
        raise ValueError('当前任务没有对应的点评图片')
    kind = result.get('kind')
    if kind not in REVIEW_THUMBNAIL_KINDS:
        raise ValueError('当前任务不支持点评图片下载')
    name = f'{kind}-review-thumbnails-{run}.zip'
    metadata = result.get('review_thumbnails')
    if not isinstance(metadata, dict) or metadata.get('archive') != name:
        raise ValueError('当前任务没有保存点评图片')
    root = Path(output).resolve()
    return open_output_file(root, root / name), f'{kind}-review-thumbnails.zip'


def open_restaurant_review_gallery(output, snapshot, run):
    result = snapshot.get('result')
    if (snapshot.get('status') not in {'finished', 'cancelled', 'error'} or not isinstance(result, dict)
            or result.get('kind') != 'restaurant' or result.get('source') != 'ctrip_android_ui'
            or result.get('source_method') != 'android_restaurant_review_gallery'
            or not isinstance(run, str) or not MOBILE_REVIEW_RUN_ID.fullmatch(run)
            or result.get('run_id') != run):
        raise ValueError('当前任务没有对应的餐厅点评图集')
    root = Path(output).resolve()
    basename = f'restaurant-review-gallery-{run}'
    name = f'{basename}.zip'
    if result.get('archive') != name or result.get('file') != str(root / f'{basename}.json'):
        raise ValueError('当前任务没有保存该餐厅点评图集')
    return open_output_file(root, root / name), 'restaurant-review-gallery.zip'


def open_sight_gallery(output, snapshot, report_id):
    result = snapshot.get('result')
    if (snapshot.get('status') != 'finished' or not isinstance(result, dict)
            or result.get('source_method') != 'android_sight_ai_snapshot'
            or not isinstance(report_id, str) or not re.fullmatch(r'[a-f0-9]{32}', report_id)):
        raise ValueError('当前任务没有对应的景点晒图')
    name = f'sight-ai-thumbnails-{report_id}.zip'
    metadata = result.get('gallery_thumbnails') or {}
    if metadata.get('report_id') != report_id or metadata.get('archive') != name:
        raise ValueError('当前任务没有保存该组景点晒图')
    root = Path(output).resolve()
    return open_output_file(root, root / name)


def open_sight_photo_gallery(output, snapshot, run_id):
    result = snapshot.get('result')
    if (snapshot.get('status') not in {'finished', 'cancelled', 'error'} or not isinstance(result, dict)
            or result.get('kind') != 'sight' or result.get('source') != 'ctrip_android_ui'
            or result.get('source_method') != 'android_sight_photo_gallery'
            or not isinstance(run_id, str) or not re.fullmatch(r'[a-f0-9]{32}', run_id)
            or result.get('run_id') != run_id):
        raise ValueError('当前任务没有对应的景点图集')
    root = Path(output).resolve()
    basename = f'sight-photo-gallery-{run_id}'
    name = f'{basename}.zip'
    if result.get('archive') != name or result.get('file') != str(root / f'{basename}.json'):
        raise ValueError('当前任务没有保存该景点图集')
    return open_output_file(root, root / name)


def open_sight_native_media_crops(output, run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r'[a-f0-9]{32}', run_id):
        raise ValueError('景点目录裁图任务编号无效')
    root = Path(output).resolve()
    stem = f'sight-native-media-{run_id}'
    with open_output_file(root, root / f'{stem}.json') as stream:
        data = stream.read(MAX_NATIVE_MEDIA_REPORT_BYTES + 1)
    if len(data) > MAX_NATIVE_MEDIA_REPORT_BYTES:
        raise ValueError('景点目录裁图报告超过大小上限')
    report = json.loads(data)
    if (not isinstance(report, dict) or report.get('run_id') != run_id
            or report.get('source_method') != 'android_sight_native_media_snapshot'
            or report.get('identity_verification') != 'operator_name_exact_match'):
        raise ValueError('景点目录裁图报告与任务不符')
    filename = f'{stem}.zip'
    crops = report.get('photo_crops')
    if (not isinstance(crops, dict) or crops.get('status') != 'saved' or crops.get('archive') != filename
            or type(crops.get('saved_count')) is not int or crops['saved_count'] < 1):
        raise ValueError('景点目录报告没有已保存的裁图')
    archive = open_output_file(root, root / filename)
    try:
        if (os.fstat(archive.fileno()).st_size > MAX_NATIVE_MEDIA_ARCHIVE_BYTES
                or archive.read(4) != b'\x50\x4b\x03\x04' or not is_zipfile(archive)):
            raise ValueError('景点目录裁图 ZIP 无效')
        archive.seek(0)
    except BaseException:
        archive.close()
        raise
    return archive, filename


def open_sight_replay_csv(output, snapshot, replay_id):
    return _open_review_replay_csv(output, snapshot, replay_id, 'sight-review-replay',
                                   'android_sight_review_evidence_replay')


def open_app_replay_csv(output, snapshot, replay_id):
    return _open_review_replay_csv(output, snapshot, replay_id, 'app-review-replay',
                                   'android_review_evidence_replay')


def _open_review_replay_csv(output, snapshot, replay_id, stem, source_method):
    result = snapshot.get('result')
    if (snapshot.get('status') not in {'finished', 'cancelled'} or not isinstance(result, dict)
            or result.get('source_method') != source_method
            or not isinstance(replay_id, str) or not re.fullmatch(r'[a-f0-9]{32}', replay_id)
            or result.get('replay_id') != replay_id):
        raise LookupError('这份离线重读结果不可用')
    root = Path(output).resolve()
    path = root / f'{stem}-{replay_id}.csv'
    if result.get('csv') != str(path):
        raise LookupError('这份离线重读 CSV 不可用')
    return open_output_file(root, path)


def open_output_file(output, path):
    root = Path(output).resolve()
    if path.is_symlink():
        raise ValueError('不允许下载符号链接')
    resolved = path.resolve(strict=True)
    # 只保留「解析后的父目录必须是输出目录」这一条越界判定。
    # 原来还要求 `resolved == path.absolute()`，等于强制路径必须已经是规范长名：
    # 输出目录带 8.3 短名（如 RUNNER~1）时它必然不成立，所有下载都会被拒。
    if path.parent.resolve() != root or resolved.parent != root:
        raise ValueError('结果文件不在输出目录内')
    logger.info('手机评论导出路径核验完成')
    # /* ===== 步骤2：打开已核验文件；数据源：固定输出目录；操作：1) 限定普通文件 2) 返回已打开流 ===== */
    logger.info('开始打开手机评论CSV')
    # 2.1 Windows打开重解析点本身，不跟随末级链接；其他平台使用O_NOFOLLOW。
    if os.name == 'nt':
        import _winapi
        import msvcrt
        handle = _winapi.CreateFile(str(path), 0x80000000, 7, 0, 3, 0x00200000, 0)
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            _winapi.CloseHandle(handle)
            raise
    else:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0))
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode)
                or getattr(info, 'st_file_attributes', 0) & 0x400):
            raise ValueError('结果文件不是普通文件')
        stream = os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise
    logger.info('手机评论CSV打开完成')
    return stream
