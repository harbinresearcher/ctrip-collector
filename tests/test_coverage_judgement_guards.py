"""手机点评覆盖率判定的两个安全分支：入库行数必须与观察一致、当前筛选必须是「全部」。

变异测试发现：把 `rows_in_storage != rows_observed` 放宽成 `<`、或去掉
`selected_filter != '全部'` 这一条，全量用例都仍然全绿——这两条防线此前没有用例盯着。
"""
import logging
import unittest

from sight_queue_research import display_coverage

logger = logging.getLogger(__name__)
RUN = '20261201T011000-abcdef'


def review(**overrides):
    base = {'rows_in_storage': 2, 'rows_observed': 2, 'stop_reason': 'target_reached', 'run_id': RUN}
    base.update(overrides)
    return base


def report(total=2, *, check_filter='全部', observation_filter='全部', reported='全部'):
    return {
        'run_id': RUN, 'reason': 'target_reached',
        'sampling_context': {'selected_filter': reported, 'sort_order': '最新',
                             'observations': [{'selected_filter': observation_filter,
                                               'visible_filters': [{'label': '全部',
                                                                    'display_count_text': str(total)}]}]},
        'review_count_check': {'scope': 'current_run_fingerprints_vs_app_filter_label',
                               'filter': check_filter, 'current_run_unique': 2,
                               'state': 'compared_display_only', 'display_total': total,
                               'display_count_labels': [str(total)]},
    }


class DisplayCoverageTests(unittest.TestCase):
    def test_matching_counts_are_reported_as_matched(self):
        # /* ===== 步骤1：基线；数据源：观察=入库=总数；操作：1) matches_display_count ===== */
        logger.info('开始覆盖判定基线用例')
        coverage = display_coverage(report(total=2), review(), '全部')
        self.assertEqual((coverage['state'], coverage['app_display_total'], coverage['display_count_gap']),
                         ('matches_display_count', 2, 0))
        logger.info('覆盖判定基线用例完成')

    def test_extra_rows_in_storage_block_the_judgement(self):
        # /* ===== 步骤2：库里比观察到的多；数据源：storage=3 observed=2；操作：1) 不判定为已采满 ===== */
        logger.info('开始多出行数用例')
        coverage = display_coverage(report(total=2), review(rows_in_storage=3), '全部')
        # 2.1 多出来的行可能来自别的运行，不能因为「至少不少」就当作完整。
        self.assertEqual(coverage['state'], 'unknown')
        self.assertEqual(coverage['reason'], 'stored_members_missing')
        self.assertIsNone(coverage['app_display_total'])
        logger.info('多出行数用例完成')

    def test_missing_rows_in_storage_block_the_judgement(self):
        # /* ===== 步骤3：库里比观察到的少；数据源：storage=1 observed=2；操作：1) 同样不判定 ===== */
        logger.info('开始缺少行数用例')
        coverage = display_coverage(report(total=2), review(rows_in_storage=1), '全部')
        self.assertEqual((coverage['state'], coverage['reason']), ('unknown', 'stored_members_missing'))
        logger.info('缺少行数用例完成')

    def test_run_filter_other_than_all_blocks_the_judgement(self):
        # /* ===== 步骤4：运行期间筛选不是全部；数据源：报告自称全部、运行记录是好评；操作：1) 不采信 ===== */
        logger.info('开始运行筛选用例')
        coverage = display_coverage(report(total=2), review(), '好评')
        # 4.1 报告里的 filter 可以是被改过的，必须以运行记录里实际看到的筛选为准。
        self.assertEqual(coverage['state'], 'unknown')
        self.assertEqual(coverage['reason'], 'all_filter_unverified')
        logger.info('运行筛选用例完成')

    def test_report_filter_other_than_all_blocks_the_judgement(self):
        # /* ===== 步骤5：报告自称的筛选不是全部；数据源：check.filter=好评；操作：1) 不采信 ===== */
        logger.info('开始报告筛选用例')
        coverage = display_coverage(report(total=2, check_filter='好评'), review(), '全部')
        self.assertEqual((coverage['state'], coverage['reason']), ('unknown', 'all_filter_unverified'))
        logger.info('报告筛选用例完成')


if __name__ == '__main__':
    unittest.main()