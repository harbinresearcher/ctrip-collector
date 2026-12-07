"""Read App gallery archives whose identity was bound by a sight queue task."""

import hashlib
import json
import os
import re
import stat
import struct
from pathlib import Path
from tempfile import SpooledTemporaryFile
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from PIL import Image

from mobile_sight_queue import QUEUE_ID
from sight_photo_gallery import MAX_REPORT_BYTES, QUEUE_GALLERY_IDENTITY, SOURCE
from workbench_result_files import open_output_file


DIGEST = re.compile(r'[a-f0-9]{64}')
MAX_PHOTO_BYTES = 64 * 1024 * 1024
MAX_PHOTOS = 500
MAX_PIXELS = 20_000_000
GALLERY_REASONS = {'gallery_end_reached', 'page_budget_reached', 'cancelled',
                   'screen_changed', 'device_error', 'image_not_ready', 'interrupted'}
GALLERY_NOT_VERIFIED = '无法核对队列绑定的景点图集'


class GalleryBundleLimit(ValueError):
    """A saved artifact exceeds the available bytes in the research bundle."""


def valid_id(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def linked_segment_follows(report, previous):
    if previous is None:
        return report['first_page'] == 1 and report['previous_run_id'] is None
    return (report['previous_run_id'] == previous['run_id']
            and report['first_page'] == previous['last_page'] + 1
            and report['gallery_total'] == previous['gallery_total']
            and report['entry_raw_hash'] == previous['entry_raw_hash'])


def read_zip_json(stream):
    payload = stream.read(MAX_REPORT_BYTES + 1)
    if len(payload) > MAX_REPORT_BYTES:
        raise ValueError(GALLERY_NOT_VERIFIED)
    try:
        result = json.loads(payload)
    except (ValueError, RecursionError) as exc:
        raise ValueError(GALLERY_NOT_VERIFIED) from exc
    if not isinstance(result, dict):
        raise ValueError(GALLERY_NOT_VERIFIED)
    return result


def photo_dimensions(bounds):
    if not isinstance(bounds, list) or len(bounds) != 4 or any(type(value) is not int for value in bounds):
        raise ValueError(GALLERY_NOT_VERIFIED)
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    if min(left, top) < 0 or min(width, height) <= 0 or width * height > MAX_PIXELS:
        raise ValueError(GALLERY_NOT_VERIFIED)
    return width, height


def gallery_members(report):
    pages = report.get('pages')
    first, last, total = (report.get(key) for key in ('first_page', 'last_page', 'gallery_total'))
    count = report.get('page_count')
    if (not isinstance(pages, list) or not 1 <= len(pages) <= MAX_PHOTOS
            or any(type(value) is not int for value in (first, last, total, count))
            or not 1 <= first <= last <= total or last - first + 1 != len(pages) or count != len(pages)
            or not valid_id(report.get('entry_raw_hash'), DIGEST)):
        raise ValueError(GALLERY_NOT_VERIFIED)
    if 'previous_run_id' not in report:
        raise ValueError(GALLERY_NOT_VERIFIED)
    reason = report.get('reason')
    if (not isinstance(reason, str) or reason not in GALLERY_REASONS
            or (reason == 'gallery_end_reached' and last != total)
            or (reason == 'page_budget_reached' and last == total)):
        raise ValueError(GALLERY_NOT_VERIFIED)
    previous = report['previous_run_id']
    identity = 'verified_sight_title_at_gallery_entry' if previous is None else 'matched_previous_sight_gallery_page'
    if (report.get('identity_verification') != identity
            or (previous is None and first != 1)
            or (previous is not None and (first == 1 or not valid_id(previous, QUEUE_ID)
                                           or previous == report['run_id']))):
        raise ValueError(GALLERY_NOT_VERIFIED)
    members = {}
    for index, page in enumerate(pages, first):
        if not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] != index:
            raise ValueError(GALLERY_NOT_VERIFIED)
        digest = page.get('sha256')
        member = f'photos/{digest}.png'
        if not valid_id(digest, DIGEST) or page.get('file') != member:
            raise ValueError(GALLERY_NOT_VERIFIED)
        expected = (digest, photo_dimensions(page.get('crop_bounds')))
        if members.setdefault(member, expected) != expected:
            raise ValueError(GALLERY_NOT_VERIFIED)
    if type(report.get('unique_image_count')) is not int or report['unique_image_count'] != len(members):
        raise ValueError(GALLERY_NOT_VERIFIED)
    return members


def verify_archive(stream, report, members, max_bytes):
    with ZipFile(stream) as archive:
        indexes = archive.infolist()
        files = {info.filename: info for info in indexes}
        if len(indexes) != len(files) or files.keys() != {*members, 'manifest.json'}:
            raise ValueError(GALLERY_NOT_VERIFIED)
        for info in indexes:
            if (stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
                    or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or info.flag_bits & 1 or not 0 < info.file_size <= MAX_PHOTO_BYTES):
                raise ValueError(GALLERY_NOT_VERIFIED)
        if max_bytes is not None and sum(info.file_size for info in indexes) > max_bytes:
            raise GalleryBundleLimit
        if files['manifest.json'].file_size > MAX_REPORT_BYTES:
            raise ValueError(GALLERY_NOT_VERIFIED)
        with archive.open(files['manifest.json']) as manifest:
            if read_zip_json(manifest) != {key: value for key, value in report.items() if key != 'file'}:
                raise ValueError(GALLERY_NOT_VERIFIED)
        for name, (digest, size) in members.items():
            with archive.open(files[name]) as photo:
                if hashlib.file_digest(photo, 'sha256').hexdigest() != digest:
                    raise ValueError(GALLERY_NOT_VERIFIED)
                photo.seek(0)
                with Image.open(photo, formats=['PNG']) as image:
                    if image.mode != 'RGB' or image.size != size:
                        raise ValueError(GALLERY_NOT_VERIFIED)
                    image.verify()


def open_gallery_archive(folder, archive, max_bytes):
    source = open_output_file(folder, folder / archive)
    if max_bytes is None:
        return source
    with source:
        if os.fstat(source.fileno()).st_size > max_bytes:
            raise GalleryBundleLimit
        # Validate and package the very same bytes, even if the file is concurrently replaced.
        result = SpooledTemporaryFile(max_size=4 * 1024 * 1024)
        try:
            while chunk := source.read(65536):
                if result.tell() + len(chunk) > max_bytes:
                    raise GalleryBundleLimit
                result.write(chunk)
            result.seek(0)
            return result
        except BaseException:
            result.close()
            raise


def open_linked_gallery(output, queue_id, item, run_id, *, max_bytes=None):
    """Return the matched gallery report and an open ZIP positioned at its beginning."""
    if not (valid_id(queue_id, QUEUE_ID) and valid_id(run_id, QUEUE_ID)):
        raise ValueError(GALLERY_NOT_VERIFIED)
    folder = Path(output).resolve()
    basename = f'sight-photo-gallery-{run_id}'
    archive = basename + '.zip'
    with open_output_file(folder, folder / (basename + '.json')) as stream:
        report = read_zip_json(stream)
    expected = {'kind': 'sight', 'source': 'ctrip_android_ui', 'source_method': SOURCE,
                'queue_id': queue_id, 'run_id': run_id, 'archive': archive,
                'queue_identity_verification': QUEUE_GALLERY_IDENTITY,
                **{key: item[key] for key in ('name', 'object_ref', 'object_id')}}
    if (any(report.get(key) != value for key, value in expected.items())
            or report.get('original_files') is not False or report.get('complete') is not False):
        raise ValueError(GALLERY_NOT_VERIFIED)
    members = gallery_members(report)
    try:
        stream = open_gallery_archive(folder, archive, max_bytes)
    except FileNotFoundError as exc:
        raise ValueError(GALLERY_NOT_VERIFIED) from exc
    try:
        verify_archive(stream, report, members, max_bytes)
        stream.seek(0)
        return report, stream
    except GalleryBundleLimit:
        stream.close()
        raise
    except (BadZipFile, EOFError, OSError, RuntimeError, SyntaxError, ValueError,
            Image.DecompressionBombError, struct.error) as exc:
        stream.close()
        raise ValueError(GALLERY_NOT_VERIFIED) from exc
    except BaseException:
        stream.close()
        raise
