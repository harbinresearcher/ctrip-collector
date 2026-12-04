import hashlib
import unittest
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET

from sight_native_media import parse_sight_native_media


FIXTURES = Path(__file__).parent / 'fixtures'
PANEL = (FIXTURES / 'sight-native-media-panel.xml').read_text(encoding='utf-8')
NAME = '东方明珠'


class SightNativeMediaTests(unittest.TestCase):
    def test_reads_live_panel_and_keeps_its_counts_screen_local(self):
        report = parse_sight_native_media(PANEL, NAME)
        self.assertEqual(report['name'], NAME)
        self.assertEqual(report['source_method'], 'android_sight_native_media_snapshot')
        self.assertEqual(report['identity_verification'], 'operator_name_exact_match')
        self.assertEqual(report['primary_category_labels'], ['视频', '官方图片'])
        self.assertEqual(report['photo_filter_labels'], ['全部'])
        self.assertEqual(report['visible_photo_tile_count'], 2)
        self.assertEqual(report['visible_upper_preview_count'], 4)
        self.assertEqual(report['raw_hash'], hashlib.sha256(PANEL.encode('utf-8')).hexdigest())
        self.assertIs(report['complete'], False)
        self.assertNotIn('total_count', report)

    def test_rejects_wrong_title_and_ambiguous_same_app_windows(self):
        root = ET.fromstring(PANEL)
        root.append(deepcopy(root[0]))
        for xml, name in ((PANEL, '长白山西景区'), (ET.tostring(root, encoding='unicode'), NAME)):
            with self.subTest(name=name), self.assertRaises(ValueError):
                parse_sight_native_media(xml, name)

    def test_requires_the_media_tab_to_be_selected(self):
        root = ET.fromstring(PANEL)
        tab = next(node for node in root.iter('node') if node.get('content-desc') == '图片/视频')
        tab.remove(tab[1])  # This is the underline in the recorded hierarchy.
        with self.assertRaises(ValueError):
            parse_sight_native_media(ET.tostring(root, encoding='unicode'), NAME)
        review_xml = (FIXTURES / 'sight-review-nav-reviews.xml').read_text(encoding='utf-8')
        with self.assertRaises(ValueError):
            parse_sight_native_media(review_xml, NAME)

    def test_tab_indicators_cannot_disagree(self):
        root = ET.fromstring(PANEL)
        review_tab = next(node for node in root.iter('node') if node.get('content-desc') == '用户点评')
        review_tab.set('selected', 'true')
        with self.assertRaises(ValueError):
            parse_sight_native_media(ET.tostring(root, encoding='unicode'), NAME)

    def test_tab_requires_one_unambiguous_underline(self):
        root = ET.fromstring(PANEL)
        tab = next(node for node in root.iter('node') if node.get('content-desc') == '图片/视频')
        tab.append(deepcopy(tab[1]))
        with self.assertRaises(ValueError):
            parse_sight_native_media(ET.tostring(root, encoding='unicode'), NAME)

    def test_only_counts_photos_whose_image_matches_its_own_tile_layer(self):
        root = ET.fromstring(PANEL)
        photos = [node for node in root.iter('node') if node.get('resource-id') == 'image']
        self.assertEqual(len(photos), 2)
        photos[0].set('resource-id', '')
        root[0].append(deepcopy(photos[1]))
        report = parse_sight_native_media(ET.tostring(root, encoding='unicode'), NAME)
        self.assertEqual(report['visible_photo_tile_count'], 1)
        self.assertEqual(report['visible_upper_preview_count'], 4)

    def test_stops_on_manual_verification_and_refuses_unanchored_media(self):
        root = ET.fromstring(PANEL)
        title = next(node for node in root.iter('node') if node.get('text') == NAME)
        title.set('text', '请完成验证')
        with self.assertRaisesRegex(ValueError, '验证'):
            parse_sight_native_media(ET.tostring(root, encoding='unicode'), NAME)
        root = ET.fromstring(PANEL)
        for node in root.iter('node'):
            if node.get('resource-id') == 'gs_sightphotoalbum_view_photofilter':
                node.set('resource-id', '')
        with self.assertRaises(ValueError):
            parse_sight_native_media(ET.tostring(root, encoding='unicode'), NAME)
