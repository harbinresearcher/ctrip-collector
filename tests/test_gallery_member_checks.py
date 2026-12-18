"""图集报告的两处校验：照片尺寸边界（photo_dimensions）与页数/计数一致性（gallery_members）。

变异测试发现把这两处判断去掉后，全量用例仍然全绿——它们只被正例路径覆盖。
"""
import logging
import unittest

from sight_queue_gallery_export import MAX_PHOTOS, MAX_PIXELS, gallery_members, photo_dimensions

logger = logging.getLogger(__name__)
DIGEST = 'a' * 64
QUEUE_ID = '0123456789abcdef0123456789abcdef'   # QUEUE_ID 要求 32 位十六进制
RUN_ID = '20261201T000000-abcdef'


def page(index, digest=DIGEST, bounds=(0, 0, 100, 100)):
    return {'page': index, 'sha256': digest, 'file': f'photos/{digest}.png', 'crop_bounds': list(bounds)}


def report(pages, **overrides):
    base = {'pages': pages, 'first_page': 1, 'last_page': len(pages), 'gallery_total': len(pages),
            'page_count': len(pages), 'entry_raw_hash': 'b' * 64, 'previous_run_id': None,
            'reason': 'gallery_end_reached', 'identity_verification': 'verified_sight_title_at_gallery_entry',
            'run_id': RUN_ID, 'unique_image_count': len(pages)}
    base.update(overrides)
    return base


class PhotoDimensionTests(unittest.TestCase):
    def test_valid_bounds_give_width_and_height(self):
        # /* ===== 步骤1：正常边界；数据源：[0,0,100,50]；操作：1) 返回宽高 ===== */
        logger.info('开始正常边界用例')
        self.assertEqual(photo_dimensions([0, 0, 100, 50]), (100, 50))
        logger.info('正常边界用例完成')

    def test_bad_shapes_and_values_are_refused(self):
        # /* ===== 步骤2：非法边界；数据源：非列表/长度不对/非整数/负起点/零宽/像素超限；操作：1) 一律拒绝 ===== */
        logger.info('开始非法边界用例')
        for bad in (None, '0,0,1,1', [0, 0, 100], [0, 0, 100, 50, 1], [0, 0, 100.0, 50],
                    [-1, 0, 100, 50], [0, 0, 0, 50], [0, 50, 100, 50],
                    [0, 0, MAX_PIXELS, 2]):
            with self.subTest(bounds=bad):
                with self.assertRaises(ValueError):
                    photo_dimensions(bad)
        logger.info('非法边界用例完成')


class GalleryMemberTests(unittest.TestCase):
    def test_single_page_report_is_accepted(self):
        # /* ===== 步骤3：基线；数据源：一页一张图；操作：1) 返回成员表 ===== */
        logger.info('开始基线用例')
        members = gallery_members(report([page(1)]))
        self.assertEqual(members, {f'photos/{DIGEST}.png': (DIGEST, (100, 100))})
        logger.info('基线用例完成')

    def test_page_count_must_match_pages_length(self):
        # /* ===== 步骤4：计数不符；数据源：page_count=2 但只有 1 页；操作：1) 拒绝 ===== */
        logger.info('开始计数不符用例')
        with self.assertRaises(ValueError):
            gallery_members(report([page(1)], page_count=2))
        logger.info('计数不符用例完成')

    def test_page_numbers_must_be_contiguous(self):
        # /* ===== 步骤5：页码不连续；数据源：第 1、3 页；操作：1) 拒绝 ===== */
        logger.info('开始页码不连续用例')
        with self.assertRaises(ValueError):
            gallery_members(report([page(1), page(3)], last_page=3, gallery_total=3,
                                   reason='page_budget_reached'))
        logger.info('页码不连续用例完成')

    def test_more_pages_than_the_cap_is_refused(self):
        # /* ===== 步骤7：页数超上限；数据源：MAX_PHOTOS+1 页；操作：1) 拒绝 ===== */
        logger.info('开始页数上限用例')
        many = [page(index, digest=f'{index:064x}') for index in range(1, MAX_PHOTOS + 2)]
        with self.assertRaises(ValueError):
            gallery_members(report(many, unique_image_count=len(many)))
        logger.info('页数上限用例完成')

    def test_unique_image_count_must_match_members(self):
        # /* ===== 步骤6：去重计数不符；数据源：unique_image_count=2 但只有 1 张图；操作：1) 拒绝 ===== */
        logger.info('开始去重计数用例')
        with self.assertRaises(ValueError):
            gallery_members(report([page(1)], unique_image_count=2))
        logger.info('去重计数用例完成')


if __name__ == '__main__':
    unittest.main()