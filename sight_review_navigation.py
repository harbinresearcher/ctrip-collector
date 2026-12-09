import re
"""Open a known sight's review page using the observed Ctrip search controls."""

from xml.etree import ElementTree as ET

from core import bounds
from runner import AndroidReadinessError, sight_screen_title
from sight_snapshot import APP, parse_sight_snapshot


HOME_GUIDE = 'ctrip.android.view:id/home_grid_guide_widget'
DETAIL_TITLE = 'gs_spotdetail_view_name'
DETAIL_MAP = 'gs_spotdetail_view_map_button'
MANUAL_PROMPTS = {'安全验证', '请完成验证', '拖动滑块完成拼图', '请先登录',
                  '访问过于频繁', '请求过于频繁', '访问受限'}
RESTRICTION_NOTICE = re.compile(r'^(?:访问过于频繁|请求过于频繁|访问受限)[，,。！!：:]')


class SearchMissError(RuntimeError):
    # 在搜索结果里找不到「名称+地址」都匹配的景点：这是「定位不到对象」，不是「页面认不出」。
    pass


class SightManualAction(ValueError):
    """The current App page requires the operator to act."""


class SearchLostError(RuntimeError):
    # 等待结果的过程中离开了搜索页（设备掉线、页面被顶掉）：这不是「搜索里没有」，不能记成 search_not_found。
    pass


class DetailAddressMismatch(ValueError):
    def __init__(self, shown_address, *, modern_notes=False):
        super().__init__('景点详情地址与目录不符，请核对后重试。')
        self.shown_address = shown_address
        self.modern_notes = modern_notes


REVIEW_NOT_CONFIRMED = '未确认已进入目标景点的用户点评，请核对后重试。'
STANDARD_READS = 12
LOADING_READS = 44
# 1.3.2 搜索结果等约 18 秒：真机实测小景点查询明显更慢。
SEARCH_READS = 40


def text(node):
    return node.get('text', '').strip()


def app_nodes(root):
    return [node for node in root.iter('node') if node.get('package') == APP]


def manual_prompt_visible(root):
    pending = [root]
    while pending:
        node = pending.pop()
        if node.get('visible-to-user') == 'false':
            continue
        if node.get('package') == APP and (text(node) in MANUAL_PROMPTS or RESTRICTION_NOTICE.match(text(node))):
            return True
        pending.extend(node)
    return False


def visible_in(node, container, *, read_only=False):
    left, top, right, bottom = bounds(container)
    x1, y1, x2, y2 = bounds(node)
    visible = node.get('visible-to-user')
    enabled = node.get('enabled')
    return (node.get('package') == APP and visible != 'false'
            and (enabled == 'true' or (read_only and enabled is None and visible == 'true'))
            and left <= x1 < x2 <= right and top <= y1 < y2 <= bottom)


def cancellation_check(stop):
    if stop.is_set():
        raise InterruptedError('已取消打开景点点评')


def read_screen(device, stop):
    cancellation_check(stop)
    device.ensure_foreground()
    cancellation_check(stop)
    try:
        root = ET.fromstring(device.snapshot())
    except ET.ParseError as exc:
        raise RuntimeError('无法读取携程页面，请等待页面加载后重试。') from exc
    if manual_prompt_visible(root):
        raise SightManualAction('携程显示登录或验证提示或限制访问，请在处理后重新打开采集页面。')
    return root


def wait_for(device, stop, find, message, *, loading=None, reads=None, error=None):
    # 1.3.1 reads 用于「网络查询类」等待（如搜索结果）：默认窗口约 5 秒，
    #       小景点的查询经常比这个大景点慢，用默认窗口会误判成「搜不到」。
    max_reads = reads or (LOADING_READS if loading else STANDARD_READS)
    load_in_progress = False
    for attempt in range(1, max_reads + 1):
        still_loading = False
        try:
            root = read_screen(device, stop)
        except AndroidReadinessError as exc:
            if exc.state != 'focus_unknown':
                raise
        else:
            if (result := find(root)) is not None:
                return result
            if loading is not None and loading(root):
                still_loading = True
                load_in_progress = True
            elif load_in_progress and blank_app_page(root):
                # The detail page can show empty content for several reads after its loader disappears.
                still_loading = True
            else:
                load_in_progress = False
        # 显式指定 reads 时使用调用方的等待窗口。
        if attempt == max_reads or (reads is None and attempt >= STANDARD_READS and not still_loading):
            break
        if stop.wait(0.45):
            cancellation_check(stop)
    raise (error or RuntimeError)(message)


def tap(device, node, stop):
    cancellation_check(stop)
    device.ensure_foreground()
    cancellation_check(stop)
    left, top, right, bottom = bounds(node)
    device.run('shell', 'input', 'tap', str((left + right) // 2), str((top + bottom) // 2))


def home_search(root):
    window = root.find('node')
    nodes = app_nodes(root)
    if window is None or not any(node.get('resource-id') == HOME_GUIDE for node in nodes):
        return None
    entries = []
    for container in nodes:
        if tuple(node.get('class') for node in container) != (
                'android.widget.ImageView', 'android.widget.FrameLayout', 'android.widget.ImageView'):
            continue
        if not all(node.get('clickable') == 'true' and visible_in(node, container) and visible_in(node, window)
                   for node in container):
            continue
        left_icon, entry, right_icon = container
        if not bounds(left_icon)[2] <= bounds(entry)[0] < bounds(entry)[2] <= bounds(right_icon)[0]:
            continue
        labels = [node for node in entry.iter('node') if node.get('class') == 'android.widget.TextView'
                  and text(node) and visible_in(node, entry)]
        if len(labels) == 1:
            entries.append(entry)
    return entries[0] if len(entries) == 1 else None


def search_editor(root):
    window = root.find('node')
    if window is None:
        return None
    nodes = app_nodes(root)
    if not any(text(node) == '搜索' and node.get('clickable') == 'true' and visible_in(node, window)
               for node in nodes):
        return None
    editors = [node for node in nodes if node.get('class') == 'android.widget.EditText'
               and node.get('focused') == 'true' and visible_in(node, window)]
    return editors[0] if len(editors) == 1 else None


WIDTH_TABLE = str.maketrans({'（': '(', '）': ')', '［': '[', '］': ']', '【': '[', '】': ']'})


def normalize_name(value):
    # /* ===== 步骤1.1：名称宽度归一；数据源：目录名与页面标题；操作：1) 全角括号转半角 2) 去空白 ===== */
    # 1.1.1 App 会把「(原鲁能胜地)」显示成全角括号，逐字符相等就会永远对不上。
    return compact_address(value.translate(WIDTH_TABLE))


def same_name(left, right):
    return normalize_name(left) == normalize_name(right)


def compact_address(value):
    return ''.join(value.split())


def matching_sight_result(root, name, address, *, require_full_search_address=False, district=None,
                          require_exact_name=False):
    editor = search_editor(root)
    if editor is None or not same_name(text(editor), name):
        return None
    window = root.find('node')
    results = []
    for listing in app_nodes(root):
        if listing.get('class') != 'android.widget.ListView' or not visible_in(listing, window):
            continue
        for row in listing:
            if row.get('clickable') != 'true' or not visible_in(row, listing):
                continue
            labels = [n for n in row.iter('node') if n.get('class') == 'android.widget.TextView'
                      and visible_in(n, row)]

            def is_title(node):
                value = text(node)
                if same_name(value, name):
                    return True
                if require_exact_name:
                    head, bar, _ = value.partition('|')
                    if bar:
                        head = re.sub(r'\s+(?:10(?:\.0)?|[0-9](?:\.[0-9])?)\s*$', '', head)
                    candidate = re.sub(r'\s*可订(?:今日|明日)$', '', head.strip())
                    return same_name(candidate, name)
                # 1.1.2 有的结果行把「标题 + 评分 + 地址」塞进同一个节点
                #       （实测：「吉林省长白山如来寺   1.9 | 吉林-抚松-302省道」），
                #       这时标题按「head 以名称开头」认，不能要求整段相等。
                # 1.1.3 标题后可能跟「可订今日 / 可订明日」这类标记（随日期变化），
                #       不能只认「可订明日」：实测今天的搜索结果写的是「可订今日」。
                if re.sub(r'可订.*$', '', normalize_name(value)) == normalize_name(name):
                    return True
                head, bar, _ = value.partition('|')
                return bool(bar) and bool(head.strip()) and normalize_name(head).startswith(normalize_name(name))

            titles = [n for n in labels if is_title(n)]
            for label in labels:
                _, bar, location = text(label).partition('|')
                location = compact_address(location)
                if len(titles) != 1 or not bar:
                    continue
                # 1.1.5 地址有两种粒度：目录卡片常常只给到区县（如「抚松」），
                #       而结果里的地区串是「吉林-抚松-长白山西坡…」——要求它「以 -地址 结尾」永远匹配不上。
                #       所以：整串结尾匹配（完整地址）或地址是其中一个 `-` 分段（区县级）都算对上；
                #       名称仍然必须唯一，别的区县照样不认。
                suffix = '-' + address
                if require_full_search_address:
                    # Keep the full-address rule for artifacts tied to an object ID.
                    address_matches = len(location) > len(suffix) and location.endswith(suffix)
                else:
                    address_matches = location.endswith(suffix) or address in location.split('-')
                if not address_matches and district and not require_full_search_address:
                    # 1.1.6 目录地址可能是片区名（如「长白山国际度假区」），而结果显示街道，两边对不上；
                    #       这时用目录里的区县名（如「抚松」）兜底——名称仍须唯一。
                    address_matches = (district in location.split('-') or district in location
                                       or location.endswith('-' + district))
                if address_matches:
                    results.append(titles[0])
                    break
    if len(results) > 1:
        raise ValueError('搜索显示多个同名同地址结果，请手动打开目标景点点评。')
    return results[0] if results else None


def _name_unique_with_count(stripped, name):
    # 没有可核对的地址时，退一步用「名称唯一 + 页面有 N条点评 / 暂无评分」作为最低门槛。
    if sum(1 for value in stripped if same_name(value, name)) != 1:
        return False
    return (any(re.match(r'^\d+条点评$', value) for value in stripped)
            or '暂无评分' in stripped)


def review_notes_tab(root, name, address):
    # /* ===== 步骤1.1.4：新版详情页（页签「预订/点评/笔记/周边」）；数据源：本屏；操作：1) 认出页签版式 2) 名称与地址核对 ===== */
    # 1.1.4.1 新版页签没有「景点详情/用户点评」，标题也没有 resource-id；
    #         但导航本来就知道目标名称，直接核对「页面上有且只有这个名称」即可，不猜。
    values = [text(node) for node in app_nodes(root) if text(node)]
    if '点评/笔记' not in values:
        return None
    stripped = [value.strip() for value in values]
    if sum(1 for value in stripped if same_name(value, name)) != 1:
        return None
    # 1.1.4.3 地址不一定能核对：目录卡片只给到区县（如「抚松」），而详情页只印街道
    #         （如「长白山西坡北锦江谷地锦江大峡谷内」），两边没有公共片段。
    #         这时以「名称唯一 + 页面有点评计数」为准——搜索结果那一步已经按名称+地址选过行，
    #         这里再卡地址只会把正常对象挡在门外（实测 8 个对象因此被判 arrival_failed）。
    address_on_page = any(compact_address(value) == address or address in compact_address(value)
                          for value in stripped if len(value) > 6)
    if not address_on_page and not _name_unique_with_count(stripped, name):
        return None
    # 1.1.4.2 实测：「点评/笔记」页签打开的是图文笔记流，滑两屏就跑到地图和附近景点；
    #         真正进入结构化点评列表的是「101条点评」这个计数。优先点计数，没有计数才退回页签。
    counts = [node for node in app_nodes(root) if re.match(r'^\d+条点评$', (text(node) or '').strip())]
    if len(counts) == 1:
        return counts[0]
    if '暂无评分' in stripped:
        tabs = [node for node in app_nodes(root) if text(node) == '点评/笔记']
        return tabs[0] if len(tabs) == 1 else None
    return None


def detail_review_entry(root, name, address, *, allow_address_granularity=True):
    try:
        entry = detail_review_entry_by_title_id(root, name, address)
    except DetailAddressMismatch as error:
        if not allow_address_granularity:
            raise
        expected = compact_address(address) if isinstance(address, str) else ''
        location = compact_address(error.shown_address)
        area_suffixes = ('省', '市', '州', '区', '县', '旗', '镇', '乡', '街道')
        declared_area = expected.endswith(area_suffixes) or any(
            expected + suffix in location for suffix in area_suffixes)
        same_area = len(expected) >= 2 and expected in location and declared_area
        # Existing directory results can give a short area name, while this detail layout
        # displays only a street or a local place description with no area to compare.
        short_area = re.fullmatch(r'[\u3400-\u9fff]{2,3}', expected) and not re.search(r'[路街巷道弄线号村屯]', expected)
        declared_detail_area = re.search(r'[省市州县旗镇乡]|(?<!景)区|街道', location)
        street_only = (error.modern_notes and (short_area or (2 <= len(expected) <= 6 and declared_area))
                       and not declared_detail_area)
        if not (same_area or street_only):
            raise
        entry = review_notes_tab(root, name, address)
        if entry is None or (street_only and not same_area and not (
                re.fullmatch(r'\d+条点评', text(entry)) and visible_in(entry, root.find('node')))):
            raise
    return entry if entry is not None else review_notes_tab(root, name, address)


def has_visible_map_address(header, window, address, *, read_only=False):
    map_rows = [(row, marker) for row in app_nodes(header) for marker in row
                if marker.get('resource-id') == DETAIL_MAP and visible_in(marker, row, read_only=read_only)
                and visible_in(marker, window, read_only=read_only)]
    if len(map_rows) != 1:
        return False
    row, marker = map_rows[0]
    left, top, _, bottom = bounds(marker)
    matches = []
    for node in row.iter('node'):
        if (node.get('class') != 'android.widget.TextView' or compact_address(text(node)) != address
                or not visible_in(node, row, read_only=read_only)
                or not visible_in(node, window, read_only=read_only)):
            continue
        _, y1, x2, y2 = bounds(node)
        if x2 <= left and max(top, y1) < min(bottom, y2):
            matches.append(node)
    return len(matches) == 1


def detail_review_entry_by_title_id(root, name, address):
    titles = [node for node in app_nodes(root) if node.get('resource-id') == DETAIL_TITLE]
    if not titles:
        return None
    if len(titles) != 1:
        raise ValueError('景点详情抬头不唯一，请手动打开目标景点点评。')
    title = titles[0]
    words = [text(node) for node in title if node.get('package') == APP and text(node)]
    if words != [name]:
        raise ValueError('景点详情名称与目录不符，请核对后重试。')
    try:
        detail = parse_sight_snapshot(ET.tostring(root, encoding='unicode'), name)
    except ValueError:
        return None
    location = detail.get('address_text')
    if location and compact_address(location) != address:
        raise DetailAddressMismatch(location, modern_notes=detail.get('layout') == 'booking_review_nearby')
    review = detail.get('review_display')
    if not review:
        return None
    header = next((node for node in root.iter('node') if title in node), None)
    window = root.find('node')
    if header is None or window is None:
        return None
    # A map row can include a distance label, so the general address parser may
    # return no value. The exact visible street next to the map remains usable.
    if not location and (not visible_in(title, window) or not has_visible_map_address(header, window, address)):
        return None
    buttons = [node for node in header.iter('node') if text(node) == review['count_text']
               and visible_in(node, window)]
    return buttons[0] if len(buttons) == 1 else None


def checked_reviews_title(root, name):
    title = sight_screen_title(root)
    window = root.find('node')
    if not title or window is None:
        return None
    labels = {text(node) for node in app_nodes(root) if visible_in(node, window)}
    if '全部' not in labels or not labels.intersection(('好评', '差评', '有图·视频')):
        return None
    if not same_name(title, name):
        raise ValueError('打开的点评页与目录景点名称不符，请核对后重试。')
    return title


def detail_or_reviews(root, name, address, *, allow_address_granularity=True):
    if checked_reviews_title(root, name):
        return 'reviews', None
    entry = detail_review_entry(root, name, address, allow_address_granularity=allow_address_granularity)
    return ('detail', entry) if entry is not None else None


def detail_loading(root):
    window = root.find('node')
    return window is not None and any(text(node) == '精彩即将呈现' and visible_in(node, window)
                                      for node in app_nodes(root))


def ensure_home(device, stop, attempts=4):
    # /* ===== 步骤1.5：回到能开始搜索的页面；数据源：当前屏幕；操作：1) 已是首页直接返回 2) 否则返回键最多 4 次 ===== */
    # 1.5.1 导航要从首页搜索框开始；停在搜索结果页时先退回，别硬点。
    for index in range(attempts + 1):
        root = read_screen(device, stop)
        if home_search(root) is not None:
            return True
        if index == attempts:
            break
        cancellation_check(stop)
        device.run('shell', 'input', 'keyevent', 'KEYCODE_BACK')
    return False


def reviews_ready(root, name):
    # /* ===== 步骤1.2：确认真的停在点评列表；数据源：当前屏幕；操作：1) 标签判据 2) 锚点判据 ===== */
    # 1.2.1 只看「全部/好评」这些字会被详情页的点评摘要骗过；扫描用的是锚点判据
    #       （review_screen_state），两边必须一致，否则导航以为到了、扫描说没到。
    if checked_reviews_title(root, name) is None:
        return None
    from review_screen import review_screen_state
    state = review_screen_state(ET.tostring(root, encoding='unicode'), name)
    # 1.2.2 只要求「点评列表锚点」在，不要求屏幕上一定有计数：
    #       有的点评页不显示条数，导航不该因此重来；计数缺失由扫描如实记录。
    return root if state['anchor'] else None


def reviews_loading(root, name):
    window = root.find('node')
    title = sight_screen_title(root)
    if window is None or not title or not same_name(title, name):
        return False
    for scene in app_nodes(root):
        tabs = [node for node in scene if node.get('content-desc') == '用户点评'
                and node.get('clickable') == 'true' and visible_in(node, window)]
        if len(tabs) != 1:
            continue
        tab = tabs[0]
        tab_row = bounds(tab)[1::2]
        if not any(node.get('content-desc') == '景点详情' and bounds(node)[1::2] == tab_row
                   and visible_in(node, window) for node in scene):
            continue
        # The rendered tab shows an underline child while the accessibility selected flag is false.
        if not (any(text(node) == '用户点评' and visible_in(node, tab) for node in tab)
                and any(node.get('class') == 'android.view.ViewGroup' and not text(node)
                        and not node.get('content-desc') and visible_in(node, tab) for node in tab)):
            continue
        for pane in scene:
            if bounds(pane)[1] < tab_row[1]:
                continue
            for scroll in pane.iter('node'):
                if scroll.get('class') != 'android.widget.ScrollView' or not visible_in(scroll, window):
                    continue
                if any(text(node) == '加载中。。。' and visible_in(node, scroll) for node in scroll.iter('node')):
                    return True
    return False


def blank_app_page(root):
    window = root.find('node')
    return (window is not None and window.get('package') == APP
            and not any(text(node) or node.get('content-desc', '').strip() for node in root.iter('node')))


def search_result_or_lost(root, name, address, *, require_full_search_address=False, district=None,
                          require_exact_name=False):
    # /* ===== 步骤1.4：等搜索结果时的判定；数据源：当前屏幕；操作：1) 命中就返回 2) 丢了搜索页就抛 SearchLostError ===== */
    # 1.4.1 只有「确实停在搜索结果页、搜索框里还是这个查询词」时，等不到匹配行才算
    #       search_not_found；设备掉线/被别的页面顶掉不能冒充「搜索里没有这个对象」。
    match = matching_sight_result(root, name, address,
                                  require_full_search_address=require_full_search_address,
                                  district=district, require_exact_name=require_exact_name)
    if match is not None:
        return match
    editor = search_editor(root)
    if editor is None or compact_address(text(editor) or '') != compact_address(name):
        raise SearchLostError('搜索页已丢失（搜索框不在了或查询词不符）')
    return None


def tap_sight_search_result(device, stop, entry, name, address, *, require_full_search_address=False, district=None,
                           require_exact_name=False):
    if entry is not None:
        tap(device, entry, stop)
        wait_for(device, stop, search_editor, '未打开携程搜索框，请回到首页重试。')
    device.ensure_foreground()
    cancellation_check(stop)
    device.enter_text(name)
    candidate = wait_for(
        device, stop,
        lambda root: search_result_or_lost(root, name, address,
                                           require_full_search_address=require_full_search_address,
                                           district=district, require_exact_name=require_exact_name),
        '搜索未找到同时匹配名称和地址的景点，请手动打开目标景点。',
        reads=SEARCH_READS, error=SearchMissError,
    )
    tap(device, candidate, stop)


def open_sight_reviews(device, name, address, stop, *, allow_search=False, require_address_search=False,
                       require_full_search_address=False, district=None, on_detail=None):
    """Open reviews and optionally pass the accepted detail frame to a caller."""
    if not isinstance(name, str) or not (name := name.strip()):
        raise ValueError('请填写景点名称。')
    start = read_screen(device, stop)
    if sight_screen_title(start) == name:
        if require_address_search or require_full_search_address:
            raise ValueError('请回到携程首页，队列会先从搜索结果核对景点地址。')
        if reviews_ready(start, name) is None:
            wait_for(device, stop, lambda root: reviews_ready(root, name), REVIEW_NOT_CONFIRMED,
                     loading=lambda root: reviews_loading(root, name))
        return 'already_open'
    entry = home_search(start)
    reuse_search = allow_search and search_editor(start) is not None
    if entry is None and not reuse_search:
        if not any(node.get('resource-id') == HOME_GUIDE for node in app_nodes(start)):
            raise ValueError('请先在模拟器打开携程首页或目标景点的用户点评。')
        entry = wait_for(device, stop, home_search, '携程首页的搜索框还未加载，请稍后继续。')
    if not isinstance(address, str) or not (address := compact_address(address)):
        raise ValueError('目录缺少景点地址，请手动打开目标景点点评。')

    tap_sight_search_result(device, stop, entry, name, address,
                           require_full_search_address=require_full_search_address, district=district)

    def locate_arrival(root):
        arrival = detail_or_reviews(root, name, address,
                                    allow_address_granularity=not require_full_search_address)
        return (*arrival, root) if arrival is not None else None

    scene, entry, accepted_frame = wait_for(device, stop, locate_arrival,
                                            '未找到可核对的景点详情或点评，请稍后回到首页重试。',
                                            loading=detail_loading)
    if scene == 'detail':
        if on_detail is not None:
            cancellation_check(stop)
            on_detail(ET.tostring(accepted_frame, encoding='unicode'))
        tap(device, entry, stop)
        wait_for(device, stop, lambda root: reviews_ready(root, name), REVIEW_NOT_CONFIRMED,
                 loading=lambda root: reviews_loading(root, name))
    return 'opened'


def queue_return_scene(root, previous_name, next_name):
    if home_search(root) is not None:
        return 'home'
    title = sight_screen_title(root)
    if title and checked_reviews_title(root, title):
        if title != previous_name:
            raise ValueError('当前景点点评名称与队列记录不符，请回到携程首页。')
        return 'reviews'
    titles = [node for node in app_nodes(root) if node.get('resource-id') == DETAIL_TITLE]
    if titles:
        words = [text(node) for title in titles for node in title if node.get('package') == APP and text(node)]
        if words and words != [previous_name]:
            raise ValueError('返回的景点详情名称与队列记录不符。')
        if len(titles) == 1 and words:
            try:
                parse_sight_snapshot(ET.tostring(root, encoding='unicode'), previous_name)
            except ValueError:
                return None
            return 'detail'
    editor = search_editor(root)
    if editor is not None and text(editor):
        if text(editor) not in (previous_name, next_name):
            raise ValueError('当前搜索框与队列景点不符，请回到携程首页。')
        return 'search'
    return None


def return_from_sight_reviews(device, previous_name, stop, *, next_name=None):
    def scene(root):
        return queue_return_scene(root, previous_name, next_name)

    state = scene(read_screen(device, stop))
    for known in ('reviews', 'detail'):
        if state != known:
            continue
        cancellation_check(stop)
        device.ensure_foreground()
        cancellation_check(stop)
        device.run('shell', 'input', 'keyevent', 'KEYCODE_BACK')
        state = wait_for(device, stop, lambda root: changed_scene(root, scene, known),
                         '未确认返回景点搜索，请回到携程首页后继续队列。')
    if state in ('home', 'search'):
        return state
    raise ValueError('无法核对当前页面，请回到携程首页后继续队列。')


def changed_scene(root, classify, previous):
    state = classify(root)
    return state if state != previous else None
