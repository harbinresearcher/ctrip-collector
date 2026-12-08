import csv
import json
from zipfile import ZipFile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from core import parse_reviews
from mobile_review_research import open_mobile_review_research
from workbench_jobs import make_job


FIXTURES = Path(__file__).parent / 'fixtures'
CASES = (
    ('sight', '云冈石窟', 'sight-review-live-yungang.xml', ('1009', '1480')),
    ('restaurant', '琼州糟粕醋·海南酸汤火锅(清水湾东榕环球美食店)', 'restaurant-review-live-lingshui.xml',
     ('1334', '1411')),
)


def replay_expansion(before, kind):
    """Change the observed control and body for a simulated post-tap frame."""
    root = ET.fromstring(before)
    control = next(node for node in root.iter('node') if node.get('text') == '全文')
    parents = {child: parent for parent in root.iter() for child in parent}
    card = parents[control]
    body = list(card)[list(card).index(control) - 2]
    expected_start = parse_reviews(before, kind)[0]['content']
    assert body.get('text') == expected_start
    control.set('text', '收起')
    text = expected_start + '这是回放中的后续正文。'
    body.set('text', text)
    return ET.tostring(root, encoding='unicode'), text


class SightRestaurantExpansionTests(unittest.TestCase):
    def test_workbench_keeps_longer_body_bound_to_the_first_review(self):
        for kind, name, filename, xy in CASES:
            with self.subTest(kind=kind), TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory:
                before = (FIXTURES / filename).read_text(encoding='utf-8')
                after, text = replay_expansion(before, kind)
                stop = Mock(is_set=lambda: False, wait=lambda _: False)
                device = factory.return_value.__enter__.return_value
                device.snapshot.side_effect = [before, before, after]
                request = {'mode': 'app_reviews', 'kind': kind, 'name': name, 'resource_id': '188',
                           'expand_reviews': True, 'limit': 1, 'max_swipes': 1}
                result = make_job(request, folder, 'adb.exe')(stop, Mock())
                self.assertEqual(result['review_expansion'], {'attempted': 1, 'accepted': 1, 'unverified': 0})
                device.run.assert_called_once_with('shell', 'input', 'tap', *xy)
                with Path(result['sample_csv']).open(encoding='utf-8-sig', newline='') as source:
                    first = next(csv.DictReader(source))
                self.assertEqual(first['expanded_content'], text)
                self.assertNotEqual(first['content'], text)
                with open_mobile_review_research(folder, result['run_id']) as stream, ZipFile(stream) as archive:
                    manifest = json.loads(archive.read('manifest.json'))
                    self.assertEqual(manifest['review_expansion'], result['review_expansion'])

    def test_sight_detail_and_other_names_are_rejected_before_any_click(self):
        kind, name, filename, _ = CASES[0]
        before = (FIXTURES / filename).read_text(encoding='utf-8')
        other = before.replace(name, '另一景点')
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory:
            device = factory.return_value.__enter__.return_value
            device.snapshot.side_effect = [before, other]
            stop = Mock(is_set=lambda: False, wait=lambda _: False)
            request = {'mode': 'app_reviews', 'kind': kind, 'name': name, 'resource_id': '188',
                       'expand_reviews': True, 'limit': 1, 'max_swipes': 1}
            result = make_job(request, folder, 'adb.exe')(stop, Mock())
            self.assertEqual(result['reason'], 'error')
            self.assertEqual(result['sample_csv_count'], 1)
            device.run.assert_not_called()
