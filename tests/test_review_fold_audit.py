import unittest
from tempfile import TemporaryDirectory

from mobile_scoped_store import MobileScopedStore
from workbench_preview import read_scoped_mobile_preview


class FoldAuditTests(unittest.TestCase):
    def test_filter_before_pagination_and_keep_later_fold(self):
        with TemporaryDirectory() as folder:
            store = MobileScopedStore(folder, 'hotel', '42')
            rows = [dict(author='sample', content=str(i), date='2026年1月入住', date_kind='stay_month',
                         rating='5.0', raw_texts=[str(i)], has_expand=i < 21) for i in range(24)]
            try:
                store.save('样例', rows, 'first.xml')
                store.save('样例', [dict(rows[21], has_expand=True)], 'second.xml')
                store.save('样例', [rows[21]], 'third.xml')
                self.assertTrue(store.save_expansion(rows[0], dict(rows[0], content='0 完整内容'), 'expanded.xml'))
            finally:
                store.close()
            pending = read_scoped_mobile_preview(folder, review_state='pending', object_ref='hotel-42')
            self.assertEqual(pending['fold_counts'], {'total': 24, 'pending': 21, 'expanded': 1})
            self.assertEqual(len(pending['items']), 20)
            self.assertEqual(pending['items'][0]['content'], '21')
            last = read_scoped_mobile_preview(folder, pending['next_cursor'], review_state='pending')
            self.assertEqual([item['content'] for item in last['items']], ['1'])
            done = read_scoped_mobile_preview(folder, review_state='expanded')
            self.assertEqual([item['content'] for item in done['items']], ['0 完整内容'])
            other = read_scoped_mobile_preview(folder, review_state='all', object_ref='hotel-43')
            self.assertEqual(other['fold_counts']['total'], 0)

    def test_empty_and_invalid(self):
        with TemporaryDirectory() as folder:
            self.assertEqual(read_scoped_mobile_preview(folder, review_state='all')['fold_counts']['pending'], 0)
            with self.assertRaises(ValueError):
                read_scoped_mobile_preview(folder, review_state='unknown')
