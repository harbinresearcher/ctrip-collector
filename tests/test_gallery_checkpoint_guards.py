"""中断图集的报告身份校验与照片完整性校验（sight_gallery_checkpoint）。

这三处校验在变异测试里删掉都不会让全量用例变红，而它们直接决定「中断图集能不能被恢复、
恢复出来的照片是不是原图」。
"""
import hashlib
import io
import json
import logging
import os
import sqlite3
import subprocess
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from PIL import Image

from sight_gallery_checkpoint import (list_pending_galleries, open_pending, pending_gallery_path,
                                      store_gallery_page, write_pending_zip)
from sight_queue_gallery_export import gallery_members

logger = logging.getLogger(__name__)
RUN_ID = 'a' * 32
QUEUE_FREE = None


def png_bytes(width=100, height=50, color=(10, 20, 30)):
    buffer = io.BytesIO()
    Image.new('RGB', (width, height), color).save(buffer, format='PNG')
    return buffer.getvalue()


def report(run_id=RUN_ID, digest=None, **overrides):
    digest = digest or hashlib.sha256(png_bytes()).hexdigest()
    base = {
        'kind': 'sight', 'source': 'ctrip_android_ui', 'source_method': 'android_sight_photo_gallery',
        'run_id': run_id, 'name': '长白山万达滑雪场', 'complete': False, 'original_files': False,
        'archive': f'sight-photo-gallery-{run_id}.zip',
        'pages': [{'page': 1, 'sha256': digest, 'file': f'photos/{digest}.png',
                   'crop_bounds': [0, 0, 100, 50]}],
        'first_page': 1, 'last_page': 1, 'gallery_total': 1, 'page_count': 1,
        'entry_raw_hash': 'b' * 64, 'previous_run_id': None, 'reason': 'gallery_end_reached',
        'identity_verification': 'verified_sight_title_at_gallery_entry', 'unique_image_count': 1,
    }
    base.update(overrides)
    return base


def seed(folder, payload, photo=None):
    """用生产函数把一页照片写进中断库。"""
    photo = photo if photo is not None else png_bytes()
    payload = dict(payload)
    digest = payload['pages'][0]['sha256']
    store_gallery_page(Path(folder), payload, digest, photo)


def tamper(folder, statement):
    with closing(open_pending(pending_gallery_path(Path(folder), RUN_ID), 'rw')) as db, db:
        db.execute(statement)


class PendingReportTests(unittest.TestCase):
    def test_valid_pending_gallery_is_listed(self):
        # /* ===== 步骤1：基线；数据源：合法中断库；操作：1) 能被列出且名称正确 ===== */
        logger.info('开始基线用例')
        with tempfile.TemporaryDirectory() as folder:
            seed(folder, report())
            found = list_pending_galleries(Path(folder))
        self.assertEqual([item['run_id'] for item in found], [RUN_ID])
        self.assertEqual(found[0]['name'], '长白山万达滑雪场')
        logger.info('基线用例完成')

    def test_wrong_source_is_filtered_out(self):
        # /* ===== 步骤2：来源不符；数据源：把 source 改成别的；操作：1) 不列出来 ===== */
        logger.info('开始来源不符用例')
        with tempfile.TemporaryDirectory() as folder:
            seed(folder, report(source='public_comment_api'))
            found = list_pending_galleries(Path(folder))
        self.assertEqual(found, [])
        logger.info('来源不符用例完成')

    def test_queue_bound_and_finished_galleries_are_skipped(self):
        # /* ===== 步骤3：带队列或已出报告；数据源：queue_id / 同名 .json 存在；操作：1) 跳过 ===== */
        logger.info('开始队列与完成态用例')
        with tempfile.TemporaryDirectory() as folder:
            seed(folder, report(queue_id='c' * 32))
            self.assertEqual(list_pending_galleries(Path(folder)), [])
        with tempfile.TemporaryDirectory() as folder:
            seed(folder, report())
            (Path(folder) / f'sight-photo-gallery-{RUN_ID}.json').write_text('{}', encoding='utf-8')
            self.assertEqual(list_pending_galleries(Path(folder)), [])
        logger.info('队列与完成态用例完成')


class PendingZipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.payload = report()
        seed(self.folder, self.payload)
        self.archive = self.folder / 'out.zip'

    def tearDown(self):
        self.tmp.cleanup()

    def members(self):
        return gallery_members(dict(self.payload))

    def test_intact_pending_gallery_writes_zip(self):
        # /* ===== 步骤4：基线；数据源：未被篡改的中断库；操作：1) 写出 ZIP 且含 manifest ===== */
        logger.info('开始写 ZIP 基线用例')
        with closing(open_pending(pending_gallery_path(self.folder, RUN_ID), 'ro')) as db:
            write_pending_zip(db, self.archive, self.payload, self.members(), None)
        import zipfile
        with zipfile.ZipFile(self.archive) as archive:
            self.assertIn('manifest.json', archive.namelist())
        logger.info('写 ZIP 基线用例完成')

    def test_tampered_photo_bytes_are_refused(self):
        # /* ===== 步骤5：照片被改；数据源：库里 BLOB 换成别的内容；操作：1) 报校验失败 ===== */
        logger.info('开始照片被改用例')
        tamper(self.folder, "UPDATE photos SET png = x'00' WHERE 1")
        with closing(open_pending(pending_gallery_path(self.folder, RUN_ID), 'ro')) as db:
            with self.assertRaisesRegex(ValueError, '照片文件校验失败'):
                write_pending_zip(db, self.archive, self.payload, self.members(), None)
        logger.info('照片被改用例完成')

    def test_size_mismatch_is_refused(self):
        # /* ===== 步骤6：尺寸不符；数据源：换成 120x50 的图但报告写 100x50；操作：1) 报校验失败 ===== */
        logger.info('开始尺寸不符用例')
        bigger = png_bytes(width=120, height=50)
        digest = hashlib.sha256(bigger).hexdigest()
        payload = report(digest=digest)
        with tempfile.TemporaryDirectory() as other:
            seed(other, payload, photo=bigger)
            with closing(open_pending(pending_gallery_path(Path(other), RUN_ID), 'ro')) as db:
                with self.assertRaisesRegex(ValueError, '照片文件校验失败'):
                    write_pending_zip(db, Path(other) / 'out.zip', payload,
                                      gallery_members(dict(payload)), None)
        logger.info('尺寸不符用例完成')


class AliasPathTests(unittest.TestCase):
    """8.3 短名 / junction 别名：同一目录的另一种写法，open_pending 不该因此拒绝。

    GitHub runner 的临时目录是 `C:\\Users\\RUNNER~1\\AppData\\Local\\Temp\\...` 这种短名，
    `Path.resolve()` 会给出另一种写法；旧代码要求 `resolve() == path`，把合法中断库一律拒掉
    （2026-12-21 CI 上 6 项 ERROR）。这里用 junction 别名在本机复现同一情形。
    """

    def test_directory_alias_is_accepted(self):
        # /* ===== 步骤7：目录别名；数据源：junction 指向真实目录；操作：1) 仍能打开中断库 ===== */
        logger.info('开始目录别名用例')
        with tempfile.TemporaryDirectory() as folder:
            real = Path(folder)
            seed(real, report())
            alias = real.parent / ('od-alias-' + uuid.uuid4().hex[:12])
            made = subprocess.run(['cmd', '/c', 'mklink', '/J', str(alias), str(real)],
                                  capture_output=True)
            if made.returncode != 0:
                self.skipTest('本机无法创建 junction')
            try:
                # 7.1 别名与规范名不同——旧代码正是在这里被拒。
                self.assertNotEqual(alias.resolve(), alias)
                with closing(open_pending(pending_gallery_path(alias, RUN_ID), 'ro')) as db:
                    row = db.execute('SELECT report FROM checkpoint WHERE id = 1').fetchone()
                self.assertIsNotNone(row)
            finally:
                os.rmdir(alias)
        logger.info('目录别名用例完成')


if __name__ == '__main__':
    unittest.main()
