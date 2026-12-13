import csv
import io
import sqlite3
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory

from mobile_scoped_store import MobileScopedStore
from workbench_preview import read_scoped_mobile_preview, write_pending_csv


class FoldAuditTests(unittest.TestCase):
    def test_filter_before_pagination_and_keep_later_fold(self):
        with TemporaryDirectory() as folder:
            store = MobileScopedStore(folder, 'hotel', '42')
            rows = [dict(author='sample', content=str(i), date='2026年1月入住', date_kind='stay_month',
                         rating='5.0', raw_texts=[str(i)], has_expand=i < 21) for i in range(24)]
            try:
                store.save('样例', rows, 'first.xml')
                store.save('样例', [dict(rows[21], has_expand=True)], 'raw/20261213T011223-abcdef/00007.xml')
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
            output = io.StringIO()
            write_pending_csv(folder, 'hotel-42', output)
            records = list(csv.DictReader(io.StringIO(output.getvalue())))
            self.assertEqual(len(records), pending['fold_counts']['pending'])
            self.assertEqual(records[0]['screen'], '8')
            self.assertEqual(records[0]['run_id'], '20261213T011223-abcdef')
            self.assertEqual(records[0]['content'], '21')
            self.assertNotIn('author', records[0])
            self.assertNotIn('raw_texts', records[0])
            self.assertNotIn('source', records[0])
            other_output = io.StringIO()
            write_pending_csv(folder, 'hotel-43', other_output)
            self.assertEqual(list(csv.DictReader(io.StringIO(other_output.getvalue()))), [])
            other = read_scoped_mobile_preview(folder, review_state='all', object_ref='hotel-43')
            self.assertEqual(other['fold_counts']['total'], 0)

    def test_legacy_export_keeps_long_body_and_escapes_spreadsheet_cells(self):
        with TemporaryDirectory() as folder:
            body = '=1+' + '长' * 5000
            db = sqlite3.connect(Path(folder) / 'reviews.sqlite3')
            try:
                db.execute('''CREATE TABLE reviews_scoped
                    (kind,object_id,place,key,date,date_kind,rating,content,source,has_expand)''')
                db.execute('INSERT INTO reviews_scoped VALUES (?,?,?,?,?,?,?,?,?,?)',
                           ('hotel', '42', '@样例', 'id', '2026', 'stay_month', '5', body, 'private.xml', 1))
                db.commit()
            finally:
                db.close()
            output = io.StringIO()
            write_pending_csv(folder, None, output)
            item, = csv.DictReader(io.StringIO(output.getvalue()))
            self.assertEqual(item['content'], "'" + body)
            self.assertEqual(item['place'], "'@样例")
            self.assertNotIn('private.xml', output.getvalue())
            self.assertEqual(item['screen'], '')
            with self.assertRaises(ValueError):
                write_pending_csv(folder, 'invalid', output)

    def test_empty_and_invalid(self):
        with TemporaryDirectory() as folder:
            self.assertEqual(read_scoped_mobile_preview(folder, review_state='all')['fold_counts']['pending'], 0)
            with self.assertRaises(ValueError):
                read_scoped_mobile_preview(folder, review_state='unknown')
