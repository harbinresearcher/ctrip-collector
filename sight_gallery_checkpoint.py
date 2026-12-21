"""Durable per-page storage and offline publication for a sight photo gallery."""
import hashlib
import io
import json
import re
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from PIL import Image

from workbench_result_files import open_output_file


RUN_ID = re.compile(r'[a-f0-9]{32}')
PENDING_FILE = re.compile(r'sight-photo-gallery-([a-f0-9]{32})\.pending\.sqlite3')
MAX_REPORT_BYTES = 1_000_000
SOURCE = 'android_sight_photo_gallery'
CHECKPOINT_ERROR = '无法核对中断的景点图集'


def pending_gallery_path(output, run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError('中断图集任务编号无效')
    return output / f'sight-photo-gallery-{run_id}.pending.sqlite3'


def open_pending(path, mode):
    # 只拒绝真正的越界：末级是链接，或解析后父目录/文件名变了。
    # 不再要求 `path.resolve() == path`——输出目录带 8.3 短名（如 RUNNER~1）时
    # resolve 会给出另一种写法，旧写法会把合法中断库一律拒掉（CI 上实测 6 项全红）。
    resolved = path.resolve()
    if (path.is_symlink() or path.is_junction() or not path.is_file()
            or resolved.parent != path.parent.resolve() or resolved.name != path.name):
        raise ValueError(CHECKPOINT_ERROR)
    return sqlite3.connect(f'{path.as_uri()}?mode={mode}', uri=True)


def store_gallery_page(output, result, digest, payload):
    path = pending_gallery_path(output, result['run_id'])
    if not path.exists():
        with path.open('xb'):
            pass
    with closing(open_pending(path, 'rw')) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS photos (sha256 TEXT PRIMARY KEY, png BLOB NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS checkpoint (id INTEGER PRIMARY KEY, report TEXT NOT NULL)')
        db.execute('INSERT OR IGNORE INTO photos (sha256, png) VALUES (?, ?)', (digest, payload))
        db.execute('INSERT OR REPLACE INTO checkpoint (id, report) VALUES (1, ?)',
                   (json.dumps(result, ensure_ascii=False),))


def finish_pending_report(output, result):
    path = pending_gallery_path(output, result['run_id'])
    with closing(open_pending(path, 'rw')) as db, db:
        db.execute('UPDATE checkpoint SET report = ? WHERE id = 1', (json.dumps(result, ensure_ascii=False),))


def pending_has_saved_pages(output, run_id):
    path = pending_gallery_path(output, run_id)
    if not path.exists():
        return False
    try:
        with closing(open_pending(path, 'ro')) as db:
            table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'checkpoint'"
            ).fetchone()
            return table is not None and db.execute('SELECT 1 FROM checkpoint WHERE id = 1').fetchone() is not None
    except sqlite3.Error as exc:
        raise ValueError(CHECKPOINT_ERROR) from exc


def read_pending_report(db):
    row = db.execute('SELECT report FROM checkpoint WHERE id = 1 AND length(report) <= ?', (MAX_REPORT_BYTES,)).fetchone()
    if row is None:
        raise ValueError(CHECKPOINT_ERROR)
    report = json.loads(row[0])
    if not isinstance(report, dict):
        raise ValueError(CHECKPOINT_ERROR)
    return report


def check_pending_report(report, folder, run_id):
    # The same page and filename checks also protect linked research ZIP exports.
    from sight_queue_gallery_export import gallery_members

    name = report.get('name')
    stem = f'sight-photo-gallery-{run_id}'
    if (report.get('kind') != 'sight' or report.get('source') != 'ctrip_android_ui'
            or report.get('source_method') != SOURCE or report.get('run_id') != run_id
            or not isinstance(name, str) or not 1 <= len(name.strip()) <= 100
            or report.get('complete') is not False or report.get('original_files') is not False
            or report.get('archive') != stem + '.zip'):
        raise ValueError(CHECKPOINT_ERROR)
    report['file'] = str(folder / (stem + '.json'))
    return gallery_members(report)


def list_pending_galleries(output):
    folder = Path(output).resolve()
    if not folder.is_dir():
        return []
    found = []
    for path in folder.iterdir():
        match = PENDING_FILE.fullmatch(path.name)
        if match is None:
            continue
        run_id = match[1]
        if (folder / f'sight-photo-gallery-{run_id}.json').exists():
            continue
        try:
            with closing(open_pending(path, 'ro')) as db:
                report = read_pending_report(db)
            if 'queue_id' in report:
                continue
            check_pending_report(report, folder, run_id)
            found.append({'run_id': run_id, 'name': report['name'], 'first_page': report['first_page'],
                          'last_page': report['last_page'], 'modified': path.stat().st_mtime})
        except (OSError, ValueError, sqlite3.Error, RecursionError):
            continue
    return sorted(found, key=lambda item: item['modified'], reverse=True)[:100]


def write_pending_zip(db, archive, report, members, stop):
    from sight_queue_gallery_export import MAX_PHOTO_BYTES

    with ZipFile(archive, 'x') as bundle:
        for member, (digest, size) in members.items():
            if stop is not None and stop.is_set():
                raise InterruptedError
            row = db.execute('SELECT png FROM photos WHERE sha256 = ? AND length(png) BETWEEN 1 AND ?',
                             (digest, MAX_PHOTO_BYTES)).fetchone()
            if row is None or not isinstance(row[0], bytes) or hashlib.sha256(row[0]).hexdigest() != digest:
                raise ValueError('照片文件校验失败，中断图集已保留')
            try:
                with Image.open(io.BytesIO(row[0]), formats=['PNG']) as photo:
                    if photo.mode != 'RGB' or photo.size != size:
                        raise ValueError('尺寸或颜色模式无效')
                    photo.verify()
            except (OSError, ValueError, SyntaxError) as exc:
                raise ValueError('照片文件校验失败，中断图集已保留') from exc
            bundle.writestr(member, row[0])
        manifest = {key: value for key, value in report.items() if key != 'file'}
        bundle.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))


def recover_pending_gallery(output, run_id, *, queue_context=None, stop=None):
    from sight_queue_gallery_export import verify_archive

    folder = Path(output).resolve()
    pending = pending_gallery_path(folder, run_id)
    temporary_id = uuid.uuid4().hex
    staging_zip = pending.with_name(f'{pending.stem}.{temporary_id}.zip.part')
    staging_json = pending.with_name(f'{pending.stem}.{temporary_id}.json.part')
    try:
        with closing(open_pending(pending, 'ro')) as db:
            report = read_pending_report(db)
            members = check_pending_report(report, folder, run_id)
            if (queue_context is None and 'queue_id' in report) or (
                    queue_context is not None and any(report.get(key) != value for key, value in queue_context.items())):
                raise ValueError('中断图集的队列或景点身份不一致')
            report_path, archive_path = Path(report['file']), folder / report['archive']
            if report_path.exists() or report_path.is_symlink():
                raise ValueError('此图集已经有保存报告')
            if archive_path.exists() or archive_path.is_symlink():
                # An earlier publication may have finished the ZIP just before exit.
                with open_output_file(folder, archive_path) as stream:
                    verify_archive(stream, report, members, None)
            else:
                write_pending_zip(db, staging_zip, report, members, stop)
            if stop is not None and stop.is_set():
                raise InterruptedError
            with staging_json.open('x', encoding='utf-8') as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
            if staging_zip.exists():
                staging_zip.replace(archive_path)
            staging_json.replace(report_path)
    except (sqlite3.Error, BadZipFile, RecursionError) as exc:
        raise ValueError(CHECKPOINT_ERROR) from exc
    finally:
        staging_zip.unlink(missing_ok=True)
        staging_json.unlink(missing_ok=True)
    try:
        pending.unlink()
    except OSError:
        # The completed report remains authoritative, even if cleanup is delayed.
        pass
    return report
