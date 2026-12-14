"""--check-env 是独立只读命令：和其它模式混用必须报错，不能被静默忽略。"""
import logging
import unittest
from types import SimpleNamespace

from app import guard_environment_cli

logger = logging.getLogger(__name__)

CONFLICTS = ('url', 'url_file', 'city_list', 'region_seeds', 'resume_regions', 'hotel_public',
             'collect', 'capture_ai', 'import_capture', 'download_media', 'coverage', 'audit',
             'collect_gaps', 'drive', 'workbench', 'desktop', 'gui_smoke', 'check')


class FakeParser:
    def __init__(self):
        self.message = None

    def error(self, message):
        self.message = message
        raise SystemExit(2)


def make_args(**overrides):
    base = {name: False for name in CONFLICTS}
    base['shopping_district'] = None
    base.update(overrides)
    return SimpleNamespace(**base)


class GuardTests(unittest.TestCase):
    def test_each_other_mode_is_rejected(self):
        # /* ===== 步骤1：逐个冲突项；数据源：构造参数；操作：1) 必须报错退出 ===== */
        logger.info('开始自检冲突用例')
        for name in CONFLICTS:
            with self.subTest(name=name):
                parser = FakeParser()
                with self.assertRaises(SystemExit) as caught:
                    guard_environment_cli(parser, make_args(**{name: True}))
                self.assertEqual(caught.exception.code, 2)
                self.assertIn('--check-env', parser.message)
        logger.info('自检冲突用例完成')

    def test_shopping_district_conflicts(self):
        # /* ===== 步骤2：--shopping-district 传值也算冲突 ===== */
        logger.info('开始购物街区冲突用例')
        parser = FakeParser()
        with self.assertRaises(SystemExit):
            guard_environment_cli(parser, make_args(shopping_district='南京东路'))
        logger.info('购物街区冲突用例完成')

    def test_alone_is_allowed(self):
        # /* ===== 步骤3：只有自检时放行 ===== */
        logger.info('开始单独自检放行用例')
        parser = FakeParser()
        guard_environment_cli(parser, make_args())
        self.assertIsNone(parser.message)
        logger.info('单独自检放行用例完成')


if __name__ == '__main__':
    unittest.main()