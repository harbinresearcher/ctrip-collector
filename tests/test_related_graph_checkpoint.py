"""关联发现断点的两处纯逻辑：链接校验（checked_url）与断点归一（normalize_checkpoint）。

这两个函数没有任何单元测试直接覆盖——变异测试把里面五处校验逐个删掉，全量用例都仍然全绿。
"""
import logging
import unittest

from related_graph import checked_url, normalize_checkpoint

logger = logging.getLogger(__name__)
SIGHT = 'https://you.ctrip.com/sight/changbaishan136039/136039.html'
# canonical_url 会去掉查询串，所以别名要用「不同 slug、同一资源编号」才算真正不同的地址。
SIGHT_ALT = 'https://you.ctrip.com/sight/changbaishan/136039.html'
FOOD = 'https://you.ctrip.com/food/changbaishan136039/7788.html'


def checkpoint(objects, edges=(), expanded=(), pending=()):
    return {'objects': list(objects), 'edges': list(edges),
            'expanded_sights': list(expanded), 'pending_sights': list(pending)}


def obj(url=SIGHT, kind='sight', resource_id=136039, **extra):
    base = {'url': url, 'kind': kind, 'resource_id': resource_id}
    base.update(extra)
    return base


class CheckedUrlTests(unittest.TestCase):
    def test_official_detail_link_is_accepted(self):
        # /* ===== 步骤1：正常链接；数据源：携程景点详情；操作：1) 返回规范地址与编号 ===== */
        logger.info('开始正常链接用例')
        value, identity = checked_url(SIGHT)
        self.assertTrue(value.startswith('https://you.ctrip.com/sight/'))
        self.assertEqual(identity, 136039)
        logger.info('正常链接用例完成')

    def test_non_string_and_foreign_host_are_refused(self):
        # /* ===== 步骤2：非法链接；数据源：None / 非携程域名 / 海报页；操作：1) 一律拒绝 ===== */
        logger.info('开始非法链接用例')
        for bad in (None, 123, 'https://you.ctrip.com.evil.example/sight/x/136039.html',
                    'https://you.ctrip.com/travels/x/136039.html'):
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    checked_url(bad)
        logger.info('非法链接用例完成')

    def test_kind_must_match_the_path(self):
        # /* ===== 步骤3：类型不符；数据源：food 链接声明成 sight；操作：1) 拒绝 ===== */
        logger.info('开始类型不符用例')
        self.assertEqual(checked_url(FOOD, 'restaurant')[1], 7788)
        with self.assertRaisesRegex(ValueError, '关联对象链接类型无效'):
            checked_url(FOOD, 'sight')
        logger.info('类型不符用例完成')


class NormalizeCheckpointTests(unittest.TestCase):
    def test_aliases_merge_into_one_object(self):
        # /* ===== 步骤4：别名合并；数据源：同一资源两条地址；操作：1) 只留一个对象 2) 别名映射到首个地址 ===== */
        logger.info('开始别名合并用例')
        report = checkpoint([obj(), obj(url=SIGHT_ALT, poi_id=88)],
                            edges=[{'source': SIGHT_ALT, 'target': SIGHT_ALT, 'observations': ['a']}])
        objects, edges = normalize_checkpoint(report)
        self.assertEqual(len(objects), 1)
        self.assertEqual(len(report['objects']), 1)
        self.assertEqual(list(edges), [(report['objects'][0]['url'], report['objects'][0]['url'])])
        self.assertEqual(report['objects'][0]['poi_id'], 88)
        logger.info('别名合并用例完成')

    def test_unknown_object_kind_is_refused(self):
        # /* ===== 步骤5：类型异常；数据源：kind='hotel'；操作：1) 拒绝 ===== */
        logger.info('开始类型异常用例')
        with self.assertRaisesRegex(ValueError, '断点对象类型无效'):
            normalize_checkpoint(checkpoint([obj(kind='hotel')]))
        logger.info('类型异常用例完成')

    def test_resource_id_must_match_the_url(self):
        # /* ===== 步骤6：编号不符；数据源：resource_id=1 但链接是 136039；操作：1) 拒绝 ===== */
        logger.info('开始编号不符用例')
        with self.assertRaisesRegex(ValueError, '断点对象资源编号不一致'):
            normalize_checkpoint(checkpoint([obj(resource_id=1)]))
        logger.info('编号不符用例完成')

    def test_conflicting_poi_is_refused(self):
        # /* ===== 步骤7：POI 冲突；数据源：同一资源两个不同 poi_id；操作：1) 拒绝 ===== */
        logger.info('开始 POI 冲突用例')
        with self.assertRaisesRegex(ValueError, '断点包含冲突的对象 POI'):
            normalize_checkpoint(checkpoint([obj(poi_id=1), obj(url=SIGHT_ALT, poi_id=2)]))
        logger.info('POI 冲突用例完成')

    def test_edge_with_unknown_endpoint_is_refused(self):
        # /* ===== 步骤8：边缺对象；数据源：target 不在对象表；操作：1) 拒绝 ===== */
        logger.info('开始边缺对象用例')
        with self.assertRaisesRegex(ValueError, '断点关联边缺少对象'):
            normalize_checkpoint(checkpoint([obj()], edges=[{'source': SIGHT, 'target': FOOD}]))
        logger.info('边缺对象用例完成')

    def test_expanded_object_is_removed_from_pending_queue(self):
        # /* ===== 步骤9：已展开不再排队；数据源：同一资源同时在两者；操作：1) 从待访问里去掉 ===== */
        logger.info('开始已展开去重用例')
        report = checkpoint([obj(), obj(url=SIGHT_ALT)], expanded=[SIGHT_ALT], pending=[SIGHT, SIGHT_ALT])
        normalize_checkpoint(report)
        self.assertEqual(len(report['expanded_sights']), 1)
        self.assertEqual(report['pending_sights'], [])
        logger.info('已展开去重用例完成')


if __name__ == '__main__':
    unittest.main()
