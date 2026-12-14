"""Native Qt workbench. Tasks run directly in the shared collection engine."""
import json
import sqlite3
from pathlib import Path

from PySide6.QtCore import QThread, QIODevice, QSaveFile, QVariantAnimation, Qt, QSize, QTimer, QUrl, QSettings
from PySide6.QtGui import QDesktopServices, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFrame, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLineEdit, QPushButton, QLabel, QPlainTextEdit,
    QListWidget, QListWidgetItem, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QSplitter,
    QGraphicsBlurEffect, QBoxLayout, QScrollArea, QFileDialog, QMessageBox,
)
from hotel_review_bundle import display_counts_csv
from desktop_export import EXPORTS, is_ai_summary, report_csv
from mobile_review_research import open_mobile_review_research
from mobile_review_recovery import open_saved_review_sample
from mobile_scoped_store import MOBILE_REVIEW_RUN_ID
from desktop_frame import TitleBar, resize_hit
from desktop_preferences import Preferences, RepoLink, Switch, logo
from desktop_nav import NavGroup, NavItem
from desktop_paper import Specimen, paper_style
from app_hotel_batch import load_batch, read_batch_source, selection_digest
from app_hotel_list_navigation import hotel_list_target
from app_page_fields import MAX_FIELD_SCREENS, list_raw_page_runs
from desktop_effects import Activity, MotionButton, Pages, Check, Choice, Number, PrettyLabel, CopyButton, FocusRing, InkLine, Reveal, SlideGrip
from desktop_theme import Lift, Series, theme, card, install_font, nav_icon, overview
from workbench_jobs import make_job
from workbench_tasks import TaskManager
from workbench_preview import read_scoped_mobile_preview, read_preview, write_pending_csv

KINDS = {'hotel': '酒店', 'sight': '景点', 'restaurant': '餐饮', 'shopping': '购物'}
DETAIL_KINDS = {'android_hotel_detail_snapshot': 'hotel', 'android_restaurant_detail_snapshot': 'restaurant',
                'android_shopping_detail_snapshot': 'shopping'}
CATALOG = {
    'app_hotel_list': ('酒店列表', 'hotel_max_pages', '填写酒店列表中的地区，保留日期和人数条件。'),
    'app_hotel': ('酒店详情与房型', 'hotel_max_pages', '填写酒店全名，停在酒店标题和首个房型可见的位置。'),
    'app_restaurant_list': ('餐厅列表', 'restaurant_max_pages', '打开美食列表，填写页面显示的城市。'),
    'app_restaurant_detail': ('餐厅详情', None, '打开餐厅详情，填写餐厅全名。'),
    'app_shopping_list': ('购物列表', 'shopping_max_pages', '打开购物列表，填写页面显示的城市。'),
    'app_shopping_detail': ('购物详情', None, '打开购物详情，填写购物地点全名。'),
    'app_city': ('城市必看推荐', None, '打开城市必看推荐，填写地区名称。'),
    'app_search_products': ('带价搜索建议', 'search_max_pages', '保持搜索建议展开，填写与搜索框一致的关键词。'),
}
MODES = {'app_reviews': 'App 点评', 'app_ai': '酒店 AI 总结', 'app_gallery': '酒店 AI 图集',
         'app_review_replay': '离线重读点评', 'reviews': '网页点评', 'app_page_fields': 'App 页面文字和字段',
         'catalog': 'App 列表与详情', 'app_hotel_batch': '批量读取酒店详情'}
STATUS = {'idle': '就绪', 'running': '采集中', 'stopping': '正在停止', 'error': '出错',
          'finished': '已结束', 'cancelled': '已停止', 'interrupted': '已中断'}
FIELD_NAMES = {
    'room_type': '房型', 'travel_type': '出游类型', 'visit_duration': '游玩时长',
    'visit_activities_display': '游玩项目', 'hotel_reply': '酒店回复', 'verified_purchase_visible': '消费后评价',
    'helpful_count_display': '有用票数', 'thread_comment_count_display': '下方评论数',
    'photo_count_display': '图片数', 'media_tiles_visible': '可见媒体格数',
    'review_spend_per_person_display': '人均消费', 'shopping_product_score': '商品评分',
    'shopping_environment_score': '环境评分', 'shopping_service_score': '服务评分',
    'shopping_reaction_count_display': '互动数', 'full_text_entry_observed': '曾见全文入口',
    'latest_has_expand': '最近可见展开入口', 'media_layout_unrecognized': '图片布局未识别',
}
def review_progress_text(report):
    check = report.get('review_count_check')
    if not isinstance(check, dict):
        return ''
    current = check.get('current_run_unique')
    total = report.get('count')
    target = report.get('target')
    if not all(type(n) is int and n >= 0 for n in (current, total, target)):
        return ''
    fresh = report.get('target_scope') == 'current_run'
    remaining = target - (current if fresh else total)
    scope = '本次' if fresh else '累计'
    goal = (f'距{scope}目标还差 {remaining} 条' if remaining > 0 else f'{scope}目标 {target} 条已达到')
    reason = report.get('reason')
    stop = {
        'target_reached': '', 'screen_budget_reached': '已用完滑动次数',
        'stalled_unverified': '列表未继续推进', 'stopped_by_user': '手动停止',
        'requires_manual_action': '等待人工处理', 'identity_unverified': '无法确认对象',
        'review_filter_changed': '筛选条件改变', 'review_screen_changed': '已离开点评页',
        'ai_review_return_unverified': '展开总结后未能确认返回点评页',
        'hotel_review_entry_mismatch': '酒店点评入口不匹配', 'arrival_failed': '未到达点评页',
        'error': '采集出错', 'unrecognized_page': '未识别点评页',
    }.get(reason, '请查看报告中的停止原因')
    note = {
        'selection_unconfirmed': '未确认当前筛选项', 'display_count_unavailable': '页面未显示数量',
        'approximate_count': '页面仅显示约数', 'count_not_stable': '页面显示数量发生变化',
    }.get(check.get('state'), '没有可比较的页面计数')
    displayed = check.get('display_total')
    if check.get('state') == 'compared_display_only' and type(displayed) is int:
        gap = displayed - current
        comparison = f'与本次相差 {gap} 条' if gap >= 0 else f'本次超过页面显示数 {-gap} 条'
        note = f'「{check.get("filter")}」显示 {displayed} 条，{comparison}'
    added = report.get('new_count')
    delta = f'    新增 {added} 条' if type(added) is int else ''
    outcome = f'{goal} · {stop}' if stop else goal
    return (f'本次去重 {current} 条{delta}    累计入库 {total} 条\n'
            f'{outcome}\n{note} · 未验证全量')


def combo(mapping):
    box = Choice()
    for value, title in mapping.items():
        box.addItem(title, value)
    return box


def label(text, name='hint'):
    item = PrettyLabel()
    item.setText(text)
    item.setObjectName(name)
    item.setWordWrap(True)
    return item


def button(title, action):
    item = MotionButton(title)
    item.clicked.connect(action)
    return item


def table(headers, stretch):
    grid = QTableWidget(0, len(headers))
    grid.setHorizontalHeaderLabels(headers)
    grid.setSelectionBehavior(QAbstractItemView.SelectRows)
    grid.setSelectionMode(QAbstractItemView.SingleSelection)
    grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
    grid.setAlternatingRowColors(True)
    grid.setShowGrid(False)
    grid.setWordWrap(False)
    grid.verticalHeader().hide()
    grid.verticalHeader().setDefaultSectionSize(40)
    grid.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)
    return grid


def populate(grid, rows, numeric=()):
    grid.setRowCount(0)
    for i, row in enumerate(rows):
        grid.insertRow(i)
        for j, value in enumerate(row):
            cell = QTableWidgetItem(str(value if value is not None else ''))
            if j in numeric:
                cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                font = cell.font()
                font.setFeature(type(font).Tag('tnum'), 1)
                cell.setFont(font)
            grid.setItem(i, j, cell)
    if grid.rowCount():
        grid.selectRow(0)


class ReviewExport(QThread):
    def __init__(self, owner, folder, run_id, path, bundle):
        super().__init__(owner)
        self.folder, self.run_id, self.path = folder, run_id, path
        self.open_stream = open_mobile_review_research if bundle else open_saved_review_sample
        self.error = None

    def run(self):
        try:
            with self.open_stream(self.folder, self.run_id) as stream:
                target = QSaveFile(self.path)
                if not target.open(QIODevice.WriteOnly):
                    raise OSError(target.errorString())
                while block := stream.read(256 * 1024):
                    if target.write(block) != len(block):
                        target.cancelWriting()
                        raise OSError(target.errorString())
                if not target.commit():
                    raise OSError(target.errorString())
        except Exception as error:
            self.error = str(error) or type(error).__name__


class Desktop(QMainWindow):
    def __init__(self, output, adb=None, serial=None):
        super().__init__()
        self.setWindowFlag(Qt.FramelessWindowHint)
        self.setWindowTitle('携程采集工作台')
        self.setWindowIcon(logo())
        self.resize(1300, 848)
        self.setMinimumSize(540, 596)
        self.settings = QSettings('CtripCollector', 'Desktop')
        self.paper = Switch('Anthropic 纸张风格')
        self.paper.setChecked(self.settings.value('paper', True, type=bool))
        self.paper.toggled.connect(lambda: self.apply_theme(self.dark.isChecked()))
        self.dark = Switch('暗色模式')
        self.dark.setChecked(self.settings.value('dark', False, type=bool))
        self.dark.toggled.connect(self.apply_theme)
        self.apply_theme(self.dark.isChecked())
        self.output = Path(output).resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.manager = TaskManager(self.output)
        self.active = False
        self.closing = False
        self.pages = [None]
        self.items = []
        install_font()
        self.focus_ring = FocusRing(self)
        QApplication.instance().installEventFilter(self.focus_ring)
        canvas = QWidget()
        canvas.setObjectName('canvas')
        self.setCentralWidget(canvas)
        shell = QHBoxLayout(canvas)
        shell.setContentsMargins(0,0,0,0)
        shell.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName('sidebar')
        sidebar.setFixedWidth(240)
        shell.addWidget(sidebar)
        rail = QVBoxLayout(sidebar)
        rail.setContentsMargins(16,32,16,24)
        rail.setSpacing(8)
        brand = QHBoxLayout()
        # 品牌位留给仓库入口：点它打开 GitHub；窗口图标才是小橘子。
        icon = self.brand_icon = RepoLink(self)
        icon.setFixedSize(26, 26)
        brand.addWidget(icon)
        self.brand = label('携程采集工作台','heading')
        brand.addWidget(self.brand,1)
        rail.addLayout(brand)
        rail.addSpacing(24)
        self.group_label = label('工作空间')
        rail.addWidget(self.group_label)
        self.nav = []
        titles = ['数据概览','采集任务','点评数据','任务历史','任务报告','设置']
        self.navigation = NavGroup(len(titles) - 1)
        rail.addWidget(self.navigation)
        for i, title in enumerate(titles):
            item = NavItem(title, i)
            item.clicked.connect(lambda checked=False, n=i: self.navigate(n))
            item.setShortcut('Ctrl+,' if i == 5 else f'Ctrl+{i+1}')
            if i != 5:
                self.navigation.layout().addWidget(item)
            self.nav.append(item)
        rail.addStretch()
        self.status = label('就绪','heading')
        self.activity = Activity()
        activity_row = QHBoxLayout()
        activity_row.addWidget(self.activity)
        activity_row.addWidget(self.status, 1)
        rail.addLayout(activity_row)
        self.path_label = label(self.output.name or str(self.output))
        self.path_label.setToolTip(str(self.output))
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        rail.addWidget(self.path_label)
        self.folder_action = button('切换目录', self.choose_folder)
        rail.addWidget(self.folder_action)
        self.open_folder = button('打开输出目录', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output))))
        rail.addWidget(self.open_folder)
        self.motion = Switch('减少动态效果')
        self.motion.setChecked(self.settings.value('reduceMotion', False, type=bool))
        self.motion.toggled.connect(self.motion_changed)
        self.motion_changed(self.motion.isChecked())
        rail.addSpacing(8)
        rail.addWidget(self.nav[5])
        self.rail = rail
        self.sidebar = sidebar
        self.shell = shell
        self.rail_extras = [self.brand, self.group_label, self.activity, self.status, self.path_label, self.folder_action,
                            self.open_folder]
        self.frost = QLabel(canvas)
        self.frost.hide()
        blur = QGraphicsBlurEffect(self.frost)
        blur.setBlurRadius(12)
        self.frost.setGraphicsEffect(blur)
        self.scrim = QPushButton(canvas)
        self.scrim.setStyleSheet("background:rgba(58,51,48,40);border:none;border-radius:0")
        self.scrim.clicked.connect(self.dismiss_drawer)
        self.scrim.setAccessibleName('关闭导航抽屉')
        self.scrim.hide()
        area = self.area = QWidget()
        shell.addWidget(area,1)
        column = QVBoxLayout(area)
        column.setContentsMargins(0,0,0,0)
        column.setSpacing(0)
        toolbar = self.titlebar = TitleBar(self)
        tools = QHBoxLayout(toolbar)
        tools.setContentsMargins(16,0,10,0)
        tools.setSpacing(4)
        self.toggle = button('', self.toggle_sidebar)
        self.toggle.setToolTip('展开或收起导航')
        self.toggle.setAccessibleName('切换侧栏')
        self.toggle.setIcon(nav_icon(7))
        self.toggle.setFixedSize(32,32)
        self.toggle.setObjectName('toggle')
        tools.addWidget(self.toggle)
        self.crumb = QLabel()
        self.crumb.setAttribute(Qt.WA_TransparentForMouseEvents)
        tools.addWidget(self.crumb,1)
        self.search = QLineEdit()
        self.search.setObjectName('search')
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText('搜索本地 App 点评、对象名称或编号')
        self.search.setAccessibleName('搜索本地 App 点评')
        self.search.setFixedHeight(36)
        self.search.setMaximumWidth(360)
        self.search_icon = self.search.addAction(nav_icon(6), QLineEdit.LeadingPosition)
        self.search.returnPressed.connect(self.search_data)
        self.search.textChanged.connect(self.clear_search)
        self.query = ''
        tools.addWidget(self.search,2)
        tools.addSpacing(20)
        tools.addStretch(1)
        for control in (toolbar.minimize, toolbar.maximize, toolbar.close_button):
            tools.addWidget(control)
        column.addWidget(toolbar)
        self.viewport = QScrollArea()
        self.viewport.setWidgetResizable(True)
        self.viewport.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        column.addWidget(self.viewport)
        content = QWidget()
        content.setMaximumWidth(1200)
        self.viewport.setWidget(content)
        main = QVBoxLayout(content)
        main.setContentsMargins(24,24,24,24)
        main.setSpacing(16)
        top = QHBoxLayout()
        self.title = label(titles[0],'title')
        top.addWidget(self.title,1)
        refresh = self.refresh_button = button('刷新数据    F5',self.refresh)
        refresh.setShortcut('F5')
        top.addWidget(refresh)
        create = button('新建任务', self.new_task)
        create.setObjectName('primary')
        create.setShortcut(QKeySequence.New)
        self.create_action = Lift(create,True)
        top.addWidget(self.create_action)
        main.addLayout(top)
        self.tabs = Pages()
        main.addWidget(self.tabs,1)
        self.compact = False
        self.drawer_open = False
        self.escape = QShortcut(QKeySequence('Esc'), self)
        self.escape.activated.connect(self.dismiss_drawer)
        self.find_shortcut = QShortcut(QKeySequence.Find, self)
        self.find_shortcut.activated.connect(self.search.setFocus)
        home = QWidget()
        self.tabs.addWidget(home)
        dashboard = QVBoxLayout(home)
        dashboard.setContentsMargins(0,0,0,0)
        dashboard.setSpacing(16)
        metrics = QHBoxLayout()
        metrics.setSpacing(16)
        dashboard.addLayout(metrics)
        self.metrics = []
        for index, text in enumerate(('App 点评总数', '已保存展开正文', '长评待复查')):
            tile, box = card()
            tile.setMinimumWidth(240)
            tile.setFixedHeight(148)
            box.addWidget(label(text))
            value = label('0','metric')
            value.setAlignment(Qt.AlignRight)
            value.setWordWrap(False)
            self.metrics.append(value)
            if index == 0:
                self.feature = tile.child
                self.moth = Specimen()
                line = QHBoxLayout()
                line.addWidget(self.moth)
                line.addWidget(value,1)
                box.addLayout(line)
            else:
                box.addWidget(value)
            metrics.addWidget(tile,1)
        charts = QHBoxLayout()
        charts.setSpacing(16)
        dashboard.addLayout(charts, 3)
        self.bars, self.ring = Series(), Series(True)
        for chart, text in ((self.bars,'各类点评数量'), (self.ring,'长评复查进度')):
            tile, box = card()
            box.addWidget(label(text,'heading'))
            box.addWidget(chart,1)
            charts.addWidget(tile,1)
        recent, box = card()
        box.addWidget(label('最近任务','heading'))
        self.recent_table = table(['任务号','采集方式','状态','开始时间'],1)
        self.recent_table.cellDoubleClicked.connect(self.open_run)
        self.empty = label('暂无任务。点击右上角「新建任务」开始，或切换到已有的数据目录。')
        box.addWidget(self.empty)
        box.addWidget(self.recent_table,1)
        dashboard.addWidget(recent, 2)
        jobs = QWidget()
        self.tabs.addWidget(jobs)
        split = QHBoxLayout(jobs)
        split.setContentsMargins(0,0,0,0)
        split.setSpacing(16)
        left, layout = card()
        left.setMinimumWidth(392)
        split.addWidget(left, 5)
        layout.addWidget(label('任务设置', 'heading'))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.config = QWidget()
        self.config.setObjectName('panel')
        scroll.setWidget(self.config)
        layout.addWidget(scroll)
        form = self.form = QFormLayout(self.config)
        form.setContentsMargins(4, 4, 6, 4)
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.mode = combo(MODES)
        self.kind = combo(KINDS)
        self.review_start = combo({'list': '已在点评列表', 'detail': '从酒店详情进入'})
        self.hotel_address = QLineEdit()
        self.hotel_address.setPlaceholderText('酒店详情显示的完整地址')
        self.name, self.code = QLineEdit(), QLineEdit()
        self.name.setPlaceholderText('与 App 标题保持一致')
        self.code.setPlaceholderText('详情链接中的数字 ID')
        self.url = QLineEdit()
        self.url.setPlaceholderText('粘贴携程详情链接')
        self.limit = Number()
        self.limit.setRange(1, 100000)
        self.limit.setValue(500)
        self.limit.setSuffix(' 条')
        self.gallery = Number()
        self.gallery.setRange(1, 500)
        self.gallery.setValue(10)
        self.gallery.setSuffix(' 页')
        self.catalog = combo({key: info[0] for key, info in CATALOG.items()})
        self.catalog_count = Number()
        self.catalog_count.setRange(1, 20)
        self.catalog_count.setSuffix(' 屏')
        self.dishes = Check('继续读取推荐菜')
        self.batch_file = button('选择酒店列表或已有批次', self.choose_batch_file)
        self.hotels = QListWidget()
        self.hotels.setFixedHeight(158)
        self.hotels.itemChanged.connect(self.update_batch_count)
        self.source_report = self.batch_id = None
        self.page_run = combo({'': '当前 Android 页面'})
        self.page_format = combo({'text': '可见文字', 'fields': '指定标签'})
        self.page_start = Number()
        self.page_start.setRange(1, 1000000)
        self.page_count = Number()
        self.page_count.setRange(1, MAX_FIELD_SCREENS)
        self.page_count.setSuffix(' 屏')
        self.labels = QPlainTextEdit()
        self.labels.setObjectName('pageLabels')
        self.labels.setTabChangesFocus(True)
        self.labels.setPlaceholderText('每行一个标签，例如营业时间')
        self.labels.setFixedHeight(86)
        for title, widget in [('采集方式', self.mode), ('页面类型', self.catalog),
                              ('报告', self.batch_file), ('酒店', self.hotels), ('最多读取', self.catalog_count),
                              ('对象类型', self.kind), ('对象名称', self.name),
                              ('对象编号', self.code), ('起始页面', self.review_start),
                              ('酒店地址', self.hotel_address), ('详情链接', self.url), ('目标数量', self.limit),
                              ('图集上限', self.gallery), ('页面来源', self.page_run),
                              ('读取内容', self.page_format), ('标签', self.labels),
                              ('起始屏号', self.page_start), ('最多读取', self.page_count)]:
            form.addRow(title, widget)
        self.ai = Check('同时保存酒店首屏 AI 总结')
        self.expand = Check('展开长评并核对正文')
        self.advanced = Check('高级设置')
        self.reuse = Check('跳过已保存的展开正文')
        self.reuse.setChecked(True)
        self.reread = Check('重新读取已达到目标的对象')
        self.images = Check('保存点评图片裁图')
        self.more_ai = Check('尝试展开酒店 AI 总结')
        self.tip = label('')
        for field in (self.ai, self.expand, self.tip, self.advanced):
            form.addRow(field)
        self.extra = Reveal()
        form.addRow(self.extra)
        form = self.details = QFormLayout(self.extra)
        form.setContentsMargins(4,4,4,4)
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        for field in (self.reuse, self.reread, self.images, self.more_ai, self.dishes):
            form.addRow(field)
        self.swipes = Number()
        self.swipes.setRange(0, 800000)
        self.swipes.setSpecialValueText('自动')
        self.adb = QLineEdit(str(adb or ''))
        self.serial = QLineEdit(serial or '')
        self.serial.setPlaceholderText('留空自动选择')
        form.addRow('滑动上限', self.swipes)
        form.addRow('ADB 路径', self.adb)
        form.addRow('设备编号', self.serial)
        self.mode.currentIndexChanged.connect(self.load_archives)
        for field in (self.mode, self.kind, self.review_start, self.page_run, self.page_format, self.catalog):
            field.currentIndexChanged.connect(self.options)
        for field in (self.advanced, self.ai, self.expand, self.reread, self.images, self.reuse):
            field.toggled.connect(self.options)
        self.start = button('开始采集    F9', self.run)
        self.options()
        self.start.setObjectName('primary')
        self.start.setShortcut('F9')
        self.stop = button('停止并保存', self.cancel)
        self.stop.setEnabled(False)
        layout.addWidget(Lift(self.start, True))
        layout.addWidget(self.stop)
        panel, data = card()
        self.tabs.addWidget(panel)
        controls = QHBoxLayout()
        self.source = combo({'all': '全部 App 点评', 'pending': '长评待复查', 'expanded': '已保存展开正文', 'network': '网页点评'})
        self.counts = QLabel()
        controls.addWidget(self.source)
        controls.addWidget(self.counts, 1)
        self.download = button('导出清单', self.export_pending)
        controls.addWidget(self.download)
        self.backfill = button('准备补采', self.prepare)
        controls.addWidget(self.backfill)
        self.prev = button('上一页', self.previous)
        self.next = button('下一页', self.forward)
        controls.addWidget(self.prev)
        controls.addWidget(self.next)
        data.addLayout(controls)
        self.grid = table(['类型', '对象', '评分', '点评正文', '采集时间'], 3)
        for index, width in ((0, 62), (1, 158), (2, 58), (4, 196)):
            self.grid.setColumnWidth(index, width)
        self.body = QPlainTextEdit(readOnly=True)
        self.body.setObjectName('reader')
        self.body.setPlaceholderText('这里会显示选中点评的正文和字段。可按 Ctrl+C 复制选中内容。')
        body_split = QSplitter(Qt.Vertical)
        body_split.setHandleWidth(2)
        body_split.addWidget(self.grid)
        body_split.addWidget(self.body)
        body_split.setSizes([380, 130])
        data.addWidget(body_split)
        self.copy = CopyButton(self.copy_content)
        data.addWidget(self.copy,0,Qt.AlignRight)
        self.history = table(['任务号', '采集方式', '状态', '开始时间'], 1)
        history_panel, history_layout = card()
        history_layout.addWidget(label('双击任务查看保存的报告'))
        history_layout.addWidget(self.history)
        self.tabs.addWidget(history_panel)
        self.report = QPlainTextEdit(readOnly=True)
        report_panel, report_layout = card()
        self.report.setPlaceholderText('任务结束后在这里查看报告，或从历史记录中双击选择任务。')
        self.current_result = None
        self.export_report = button('导出数据 CSV', self.save_report_csv)
        self.ai_counts = button('导出计数与评分 CSV', lambda: self.save_report_csv(counts=True))
        self.ai_counts.setToolTip('按页面保留 AI 主题、点评筛选项的显示数量及分项评分')
        self.review_export = None
        self.from_detail = button('新建点评任务', self.prepare_detail_reviews)
        self.review_csv = button('重导点评正文 CSV', lambda: self.save_reviews(False))
        self.review_zip = button('导出研究包 ZIP', lambda: self.save_reviews(True))
        self.review_csv.setToolTip('按本次采集的点评顺序，导出数据库中当前可用的正文')
        self.review_zip.setToolTip('优先使用本次原始样本，附带可用的 AI 总结和采集说明')
        actions = QHBoxLayout()
        actions.addStretch()
        for action in (self.export_report, self.from_detail, self.ai_counts, self.review_csv, self.review_zip):
            action.hide()
            actions.addWidget(action)
        report_layout.addLayout(actions)
        self.review_progress = label('')
        self.review_progress.setTextFormat(Qt.PlainText)
        self.review_progress.hide()
        report_layout.addWidget(self.review_progress)
        report_layout.addWidget(self.report, 1)
        self.tabs.addWidget(report_panel)
        self.history.cellDoubleClicked.connect(self.open_run)
        preferences = QWidget()
        self.tabs.addWidget(preferences)
        self.preferences = Preferences(self, preferences, KINDS)
        self.preferences.apply()
        logs, bottom = card()
        bottom.addWidget(label('运行日志', 'heading'))
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setPlaceholderText('等待任务启动。采集进度、停止原因与错误会显示在这里。')
        self.ink = InkLine()
        bottom.addWidget(self.ink)
        bottom.addWidget(self.log)
        split.addWidget(logs, 6)
        self.grip = SlideGrip(self)
        self.row_layouts = [metrics, charts, split]
        self.controls = controls
        self.apply_theme(self.dark.isChecked())
        self.navigate(0)
        self.search.setFocus()
        self.grid.itemSelectionChanged.connect(self.describe)
        self.source.currentIndexChanged.connect(self.refresh)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.refresh()
        self.poll()
        if self.preferences.geometry.isChecked() and self.settings.contains('geometry'):
            self.restoreGeometry(self.settings.value('geometry'))

    def clear_search(self, text):
        if not text and self.query:
            self.query = ''
            self.pages = [None]
            self.load_page()

    def search_data(self):
        self.query = self.search.text().strip()
        self.navigate(2)
        self.source.setCurrentIndex(0)
        self.pages = [None]
        self.load_page()

    def toggle_sidebar(self):
        if self.width() < 768:
            self.drawer_open = not self.drawer_open
        else:
            compact = self.forced_rail if self.grip.snap.state() == QVariantAnimation.Running else self.sidebar.width() == 64
            self.grip.settle(not compact)
            return
        self.reflow()
        if self.drawer_open:
            self.grip.open_drawer()

    def dismiss_drawer(self):
        if self.drawer_open:
            self.drawer_open = False
            self.reflow()
            self.toggle.setFocus()

    def nativeEvent(self, event_type, message):
        if event_type == b'windows_generic_MSG' and not self.isMaximized() and not self.isFullScreen():
            hit = resize_hit(message, self.devicePixelRatioF())
            if hit is not None:
                return True, hit
        return super().nativeEvent(event_type, message)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'row_layouts'):
            self.grip.snap.stop()
            if event.oldSize().width() != event.size().width():
                self.forced_rail = None
            self.reflow()

    def set_rail(self, width):
        self.sidebar.setFixedWidth(width)
        self.grip.setGeometry(width-4,0,8,self.height())
        self.grip.raise_()
        compact = width < 192
        self.rail.setContentsMargins(8 if compact else 16,16,8 if compact else 16,16)
        for widget in self.rail_extras:
            widget.setVisible(not compact)
        for item in self.nav:
            item.compact(compact)

    def apply_theme(self, dark):
        QApplication.styleHints().setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
        self.setProperty('dark', dark)
        paper = self.paper.isChecked()
        self.setProperty('paper', paper)
        self.settings.setValue('paper',paper)
        self.setWindowIcon(logo(paper))
        if hasattr(self, 'feature'):
            if hasattr(self.brand_icon, 'setPixmap'):
                self.brand_icon.setPixmap(self.windowIcon().pixmap(32,32))
            self.feature.setProperty('featured',paper)
            self.moth.setVisible(paper and len(self.metrics[0].text()) < 6)
            self.toggle.setIcon(nav_icon(7,paper,dark))
            self.search_icon.setIcon(nav_icon(6,paper,dark))
            self.navigation.update()
            for item in self.nav:
                item.update()
            for frame in self.findChildren(Lift):
                frame.shadow.setEnabled(not paper)
                frame.animation.stop()
                frame.draw(0)
        self.setStyleSheet(paper_style(dark) if paper else theme(dark))
        self.settings.setValue('dark', dark)

    def reflow(self):
        self.grip.drawer.stop()
        drawer = self.width() < 768
        if not drawer:
            self.drawer_open = False
        override = getattr(self, 'forced_rail', None)
        compact = not drawer and (self.width() < 1024 if override is None else override)
        self.scrim.setGeometry(self.centralWidget().rect())
        self.scrim.setVisible(drawer and self.drawer_open)
        if self.drawer_open:
            self.frost.setGeometry(0, 0, 252, self.height())
            self.frost.setPixmap(self.area.grab(self.frost.geometry()))
            self.frost.show()
            self.frost.raise_()
            self.scrim.raise_()
        else:
            self.frost.hide()
        self.grip.setVisible(not drawer)
        self.set_rail(64 if compact else 240)
        if drawer:
            self.shell.removeWidget(self.sidebar)
            self.sidebar.setGeometry(0,0,240,self.height())
            self.sidebar.setVisible(self.drawer_open)
            self.sidebar.raise_()
        else:
            if self.shell.indexOf(self.sidebar) < 0:
                self.shell.insertWidget(0,self.sidebar)
            self.sidebar.show()
        self.crumb.setVisible(self.width() >= 660)
        width = self.width() - (0 if drawer else self.sidebar.width())
        narrow = width < 844
        direction = QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight
        self.preferences.columns.setDirection(direction)
        if self.row_layouts[0].direction() != direction:
            # Hidden stacked pages otherwise keep their previous minimum width.
            for layout in self.row_layouts:
                layout.setDirection(direction)
                layout.parentWidget().layout().invalidate()
            self.tabs.layout().invalidate()
            self.tabs.updateGeometry()
        settings_height = self.preferences.columns.sizeHint().height()
        heights = [1140, 970, 620, 500, 500] if narrow else [616, 592, 500, 500, 500]
        self.tabs.setMinimumHeight((heights + [settings_height])[self.tabs.currentIndex()])
        self.controls.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
        self.history.setColumnWidth(3, 174 if narrow else 245)
        self.recent_table.setColumnWidth(3, 174 if narrow else 216)
        self.grid.setColumnHidden(4, narrow)
        self.grid.setColumnWidth(1,100 if narrow else 158)

    def motion_changed(self, checked):
        QApplication.instance().setProperty('reduceMotion', checked)
        self.activity.sync()
        if checked and hasattr(self,'ink'):
            self.tabs.clear_cover()
            self.grip.snap.stop()
            self.reflow()
            for animation in self.findChildren(QVariantAnimation):
                if animation.state() == QVariantAnimation.Running and animation.loopCount() == 1:
                    animation.setCurrentTime(animation.duration())
            self.ink.animation.stop()
            self.ink.frame(100000)
            self.extra.animation.stop()
            self.extra.finish()
            for widget in self.findChildren(Lift):
                widget.animation.stop()
                widget.draw(0)
        self.settings.setValue('reduceMotion', checked)

    def navigate(self, index):
        self.tabs.switch(index)
        self.create_action.setVisible(index not in (1,5))
        self.refresh_button.setVisible(index != 5)
        self.title.setText(self.nav[index].accessibleName())
        self.crumb.setText('工作台   /   ' + self.title.text())
        self.drawer_open = False
        self.reflow()
        self.viewport.verticalScrollBar().setValue(0)
        self.navigation.select(index)
        for i, item in enumerate(self.nav):
            item.setChecked(i == index)

    def update_overview(self):
        try:
            totals = overview(self.output)
        except (sqlite3.Error, OSError) as exc:
            self.log.appendPlainText(str(exc))
            for value in self.metrics:
                value.setText('—')
            self.bars.values = self.ring.values = []
        else:
            counts = [sum(n for (_, key), n in totals.items() if key == i) for i in range(3)]
            self.moth.setVisible(self.paper.isChecked() and sum(counts) < 10000)
            for value, n in zip(self.metrics, (sum(counts), counts[2], counts[1])):
                value.setText(f'{n:,}')
                value.setStyleSheet('font-size:32px' if n >= 100000 else '')
            self.bars.values = [(text, sum(n for (key, _), n in totals.items() if kind == key))
                                for kind,text in KINDS.items()]
            self.ring.values = [('已展开',counts[2]), ('待复查',counts[1])]
        self.bars.update()
        self.ring.update()

    def update_batch_count(self):
        count = sum(self.hotels.item(i).checkState() == Qt.Checked for i in range(self.hotels.count()))
        self.batch_file.setText(f'已选 {count} / {self.hotels.count()} 家 · 更换报告')

    def reset_batch(self):
        self.source_report = self.batch_id = None
        self.hotels.clear()
        self.batch_file.setText('选择酒店列表或已有批次')
        self.batch_file.setToolTip('')

    def choose_batch_file(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择当前输出目录中的报告', str(self.output),
                                               '酒店报告 (app-hotel-list-*.json hotel-detail-batch-*.json)')
        if path:
            try:
                self.set_batch_file(Path(path))
            except (OSError, ValueError) as error:
                self.reset_batch()
                self.options()
                QMessageBox.warning(self, '无法读取酒店报告', str(error))

    def set_batch_file(self, path):
        if path.parent.resolve() != self.output or path.suffix != '.json':
            raise ValueError('请选择当前输出目录中的酒店列表或详情批次')
        self.reset_batch()
        if path.name.startswith('hotel-detail-batch-'):
            batch_id = path.stem.removeprefix('hotel-detail-batch-')
            batch = load_batch(self.output, batch_id)
            self.batch_id = batch_id
            self.batch_file.setText(f"继续原批次 · {len(batch['items'])} 家")
            for row in batch['items']:
                self.hotels.addItem(row['name'])
        else:
            report = read_batch_source(self.output, path.name)
            if not isinstance(report.get('hotels'), list) or not report['hotels']:
                raise ValueError('该列表没有酒店卡片')
            for i in range(len(report['hotels'])):
                try:
                    target = hotel_list_target(report, path.name, i)
                except ValueError:
                    continue
                item = QListWidgetItem(target['name'])
                item.setData(Qt.UserRole, target)
                item.setCheckState(Qt.Unchecked)
                item.setToolTip(target['name'] + ' · ' + ' / '.join(target['location_labels'].values()))
                self.hotels.addItem(item)
            if not self.hotels.count():
                raise ValueError('没有位置和查询条件可核对的酒店，请重新采集列表')
            self.source_report = path.name
            self.update_batch_count()
        self.batch_file.setToolTip(path.name)
        self.options()

    def load_archives(self):
        if self.mode.currentData() != 'app_page_fields':
            return
        selected = self.page_run.currentData()
        self.page_run.blockSignals(True)
        try:
            while self.page_run.count() > 1:
                self.page_run.removeItem(1)
            for run in list_raw_page_runs(self.output):
                self.page_run.addItem(run['name'], run['name'])
        except OSError as error:
            self.log.appendPlainText(f'无法列出存档：{error}')
        finally:
            if selected and self.page_run.findData(selected) < 0:
                self.page_run.addItem('存档不可用 · ' + selected, selected)
            self.page_run.setCurrentIndex(self.page_run.findData(selected))
            self.page_run.blockSignals(False)

    def options(self):
        mode = self.mode.currentData()
        reviews = mode == 'app_reviews'
        hotel = reviews and self.kind.currentData() == 'hotel'
        from_hotel = hotel and self.review_start.currentData() == 'detail'
        advanced = self.advanced.isChecked()
        catalog = mode == 'catalog'
        batch = mode == 'app_hotel_batch'
        entry = self.catalog.currentData()
        page = mode == 'app_page_fields'
        archived = page and bool(self.page_run.currentData())
        text = self.page_format.currentData() == 'text'
        device = catalog or batch or mode in ('app_reviews', 'app_ai', 'app_gallery') or (page and not archived)
        for widget, visible in (
            (self.catalog, catalog), (self.batch_file, batch), (self.hotels, batch and bool(self.hotels.count())),
            (self.catalog_count, (catalog and bool(CATALOG[entry][1])) or (batch and not self.batch_id)),
            (self.kind, reviews), (self.name, (device or page) and not batch), (self.code, device and not (page or catalog or batch)), (self.url, mode == 'reviews'),
            (self.limit, reviews or mode == 'reviews'), (self.gallery, mode == 'app_gallery'),
            (self.page_run, page), (self.page_format, page), (self.labels, page and not text),
            (self.page_start, archived and text), (self.page_count, page and (text or not archived)),
            (self.review_start, hotel), (self.hotel_address, from_hotel),
            (self.ai, hotel), (self.expand, reviews), (self.advanced, not archived and mode != 'app_review_replay'),
        ):
            self.form.setRowVisible(widget, visible)
        for widget, visible in (
            (self.dishes, catalog and entry == 'app_restaurant_detail'),
            (self.reuse, reviews and self.expand.isChecked()),
            (self.reread, (reviews or mode == 'reviews')),
            (self.images, reviews), (self.swipes, reviews),
            (self.more_ai, hotel and self.ai.isChecked()),
            (self.adb, device), (self.serial, device)
        ):
            self.details.setRowVisible(widget, visible)
        self.extra.display(advanced and not archived and mode != 'app_review_replay')
        self.start.setText('开始重读    F9' if archived or mode == 'app_review_replay' else '开始采集    F9')
        self.form.labelForField(self.catalog_count).setText('每家上限' if batch else '最多读取')
        settings = self.request() if reviews else {}
        fresh = any(settings.get(key) for key in (
            'refresh', 'save_review_thumbnails', 'reuse_expansions', 'save_visible_ai'))
        scope = '本次目标按本次去重数计算。' if fresh else '累计目标包含已入库的点评。'
        self.tip.setText({
            'catalog': CATALOG[entry][2],
            'app_hotel_batch': '保持原酒店列表的地区、日期和人数不变。新批次勾选 1 至 20 家，续跑沿用原设置。',
            'app_page_fields': ('从选定存档按屏号读取可见文字。' if text else '核对所选存档的全部页面，每行填写一个标签。')
                               if archived else '打开携程公开页面，填写与页面一致的标题。默认只读当前屏。',
            'app_reviews': ('请停在酒店详情页，保持名称、地址和点评入口可见。' if from_hotel
                            else '请打开对应点评列表。') + scope + '达到目标不代表已采完。',
            'app_ai': '请打开酒店点评页，停在 AI 总结可见的位置。',
            'app_gallery': '请打开酒店 AI 图集，停在第一张图片。',
            'app_review_replay': '从本地归档重读四类 App 点评，生成独立 CSV。无需连接设备。',
            'reviews': '读取详情链接中的公开点评。需要验证时，请按运行提示操作。'
        }[mode])

    def request(self):
        mode = self.mode.currentData()
        advanced = self.advanced.isChecked()
        if mode == 'catalog':
            entry = self.catalog.currentData()
            req = dict(mode=entry, name=self.name.text().strip())
            if setting := CATALOG[entry][1]:
                req[setting] = self.catalog_count.value()
            if entry == 'app_restaurant_detail':
                req['scan_recommended_dishes'] = advanced and self.dishes.isChecked()
            return req
        if mode == 'app_hotel_batch':
            if self.batch_id:
                return dict(mode=mode, batch_id=self.batch_id)
            selected = [item.data(Qt.UserRole) for i in range(self.hotels.count())
                    if (item := self.hotels.item(i)).checkState() == Qt.Checked]
            return dict(mode=mode, source_report=self.source_report,
                        rows=[target['row'] for target in selected], selection_digest=selection_digest(selected),
                        hotel_max_pages=self.catalog_count.value())
        if mode == 'app_page_fields':
            text = self.page_format.currentData() == 'text'
            run = self.page_run.currentData()
            return dict(mode=mode, name=self.name.text().strip(), field_capture_text=text,
                        field_labels=[] if text else self.labels.toPlainText().strip().splitlines(),
                        field_archive_run=run, field_archive_start=self.page_start.value() if run and text else 1,
                        field_max_pages=self.page_count.value() if text or not run else 1)
        if mode == 'app_review_replay':
            return dict(mode=mode, review_kinds=list(KINDS))
        if mode == 'reviews':
            return dict(mode=mode, urls=[self.url.text().strip()], limit=self.limit.value(),
                        refresh=advanced and self.reread.isChecked())
        kind = self.kind.currentData() if mode == 'app_reviews' else 'hotel'
        req = dict(mode=mode, kind=kind, name=self.name.text().strip(), resource_id=self.code.text().strip())
        if mode == 'app_reviews':
            if kind == 'hotel' and self.review_start.currentData() == 'detail':
                req.update(open_hotel_reviews=True, hotel_detail_address=self.hotel_address.text().strip())
            expand = self.expand.isChecked()
            ai = kind == 'hotel' and self.ai.isChecked()
            req.update(limit=self.limit.value(), refresh=advanced and self.reread.isChecked(),
                       expand_reviews=expand, reuse_expansions=expand and (not advanced or self.reuse.isChecked()),
                       save_review_thumbnails=advanced and self.images.isChecked(),
                       save_visible_ai=ai, expand_first_ai=advanced and ai and self.more_ai.isChecked())
            if advanced and self.swipes.value():
                req['max_swipes'] = self.swipes.value()
        if mode == 'app_gallery':
            req.update(max_pages=self.gallery.value())
        return req

    def new_task(self):
        self.navigate(1)
        if self.active:
            return
        self.mode.setCurrentIndex(0)
        self.reset_batch()
        self.catalog.setCurrentIndex(0)
        self.page_run.setCurrentIndex(0)
        self.page_format.setCurrentIndex(0)
        self.page_start.setValue(1)
        self.labels.clear()
        self.review_start.setCurrentIndex(0)
        for box in (self.name, self.code, self.url, self.hotel_address):
            box.clear()
        self.preferences.apply()
        self.name.setFocus()

    def export_pending(self):
        path, _ = QFileDialog.getSaveFileName(self, '导出全部待复查点评', str(self.output / 'pending-reviews.csv'),
                                              'CSV 文件 (*.csv)')
        if not path:
            return
        if Path(path).suffix.lower() != '.csv':
            QMessageBox.warning(self, '导出失败', '请选择 CSV 文件名')
            return
        try:
            with Path(path).open('w', encoding='utf-8-sig', newline='') as stream:
                write_pending_csv(self.output, None, stream)
            self.status.setText('已导出待复查清单')
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.warning(self, '导出失败', str(exc))

    def prepare(self):
        index = self.grid.currentRow()
        if self.active or index < 0:
            return
        row = self.items[index]
        self.new_task()
        self.kind.setCurrentIndex(self.kind.findData(row['kind']))
        self.name.setText(row['place'])
        self.code.setText(row['object_id'])
        for widget in (self.advanced, self.expand, self.reread):
            widget.setChecked(True)
        self.limit.setFocus()

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, '选择采集数据目录', str(self.output))
        if path and not self.active:
            self.manager.close()
            self.output = Path(path).resolve()
            self.reset_batch()
            self.options()
            self.path_label.setText(self.output.name or path)
            self.path_label.setToolTip(path)
            self.preferences.folder.setText(str(self.output))
            self.manager = TaskManager(self.output)
            self.show_report(None)
            self.log.clear()
            self.page_run.setCurrentIndex(0)
            self.refresh()
            self.poll()

    def run(self):
        if self.active:
            return
        req = self.request()
        try:
            job = make_job(req, self.output, self.adb.text().strip() or None, adb_serial=self.serial.text().strip() or None)
            self.manager.start(job, mode=req['mode'], request=req)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
            self.activity.change('error')
            self.status.setText('任务未启动')
            QMessageBox.warning(self, '任务未启动', str(error))
            return
        self.active = True
        self.navigate(1)
        self.show_report(None)
        self.timer.start(500)
        self.poll()

    def cancel(self):
        self.manager.cancel()
        self.stop.setEnabled(False)
        self.activity.change('waiting')
        self.status.setText('正在停止并保存…')

    def poll(self):
        state = self.manager.snapshot()
        status = state['status']
        running = status in ('running', 'stopping')
        ended = self.active and not running
        self.active = running
        self.config.setEnabled(not running)
        self.start.setEnabled(not running)
        self.folder_action.setEnabled(not running)
        self.preferences.choose.setEnabled(not running)
        self.from_detail.setEnabled(not running)
        self.stop.setEnabled(status == 'running' and not state.get('stop_requested') and not state.get('other_workbench'))
        self.backfill.setEnabled(not running and self.grid.currentRow() >= 0)
        messages = list(state['messages'])
        phase = {'running': 'running', 'stopping': 'waiting', 'finished': 'finished',
                 'error': 'error', 'interrupted': 'error'}.get(status, 'idle')
        caption = STATUS.get(status, status)
        if status == 'running' and not messages:
            phase, caption = 'thinking', '准备中'
        elif status == 'running' and messages[-1].startswith(('等待登录', '等待验证', '等待用户', '如浏览器提示登录')):
            phase, caption = 'waiting', '等待响应'
        self.activity.change(phase)
        self.status.setText(caption)
        if state.get('error'):
            messages.append(state['error'])
        if state.get('history_error'):
            messages.append(state['history_error'])
        text = '\n'.join(messages)
        if text != self.log.toPlainText():
            self.ink.show_message(messages[-1] if messages and not state.get('error') else '')
            self.log.setPlainText(text)
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        if running:
            if not self.timer.isActive():
                self.timer.start(750)
            return
        self.timer.stop()
        if state.get('result') is not None:
            self.show_report(state['result'])
        if ended:
            if self.mode.currentData() == 'reviews':
                self.source.setCurrentIndex(self.source.findData('network'))
            elif self.source.currentData() == 'network':
                self.source.setCurrentIndex(0)
            self.refresh()
            if self.closing:
                self.close()

    def prepare_detail_reviews(self):
        result = self.current_result or {}
        kind = DETAIL_KINDS.get(result.get('source_method'))
        if self.active or not kind:
            return
        self.new_task()
        self.kind.setCurrentIndex(self.kind.findData(kind))
        self.name.setText(result['name'])
        address = result.get('address_text')
        if kind == 'hotel' and isinstance(address, str) and address.strip():
            self.review_start.setCurrentIndex(self.review_start.findData('detail'))
            self.hotel_address.setText(address)
        self.code.setFocus()

    def show_report(self, result, saved=None):
        self.current_result = result if isinstance(result, dict) else None
        method = (self.current_result or {}).get('source_method')
        action = EXPORTS.get(method) if isinstance(method, str) else None
        report = self.current_result or {}
        self.from_detail.setVisible(isinstance(method, str) and method in DETAIL_KINDS
                                    and isinstance(report.get('name'), str) and bool(report['name'].strip()))
        progress = review_progress_text(report)
        self.review_progress.setText(progress)
        self.review_progress.setVisible(bool(progress))
        self.ai_counts.setVisible(is_ai_summary(report) and bool(report.get('display_count_observations')))
        if is_ai_summary(report):
            action = '导出 AI 总结 CSV'
        run_id = report.get('run_id')
        reviews = (isinstance(run_id, str) and bool(MOBILE_REVIEW_RUN_ID.fullmatch(run_id))
                   and report.get('kind') in KINDS and bool(report.get('object_id'))
                   and 'sample_csv_count' in report)
        self.review_csv.setVisible(reviews)
        self.review_zip.setVisible(reviews)
        self.export_report.setVisible(bool(action))
        self.export_report.setText(action or '')
        content = saved if saved is not None else result
        self.report.setPlainText('' if content is None else json.dumps(content, ensure_ascii=False, indent=2))

    def save_reviews(self, bundle):
        if self.review_export and self.review_export.isRunning():
            return
        run_id = self.current_result['run_id']
        folder = self.output
        ext = 'zip' if bundle else 'csv'
        default = folder / f'reviews-{run_id}.{ext}'
        path, _ = QFileDialog.getSaveFileName(self, '导出本次点评', str(default), f'{ext.upper()} (*.{ext})')
        if not path:
            return
        if Path(path).suffix.lower() != '.' + ext:
            QMessageBox.warning(self, '导出失败', f'请选择 .{ext} 文件名')
            return
        if self.review_export:
            self.review_export.deleteLater()
        self.review_csv.setEnabled(False)
        self.review_zip.setEnabled(False)
        self.status.setText('正在导出点评…')
        self.review_export = ReviewExport(self, folder, run_id, path, bundle)
        self.review_export.finished.connect(self.reviews_saved)
        self.review_export.start()

    def reviews_saved(self):
        self.review_csv.setEnabled(True)
        self.review_zip.setEnabled(True)
        if self.review_export.error:
            self.status.setText('导出失败')
            QMessageBox.warning(self, '导出失败', self.review_export.error)
        elif not self.active:
            self.status.setText('已导出点评')

    def save_report_csv(self, *, counts=False):
        result = self.current_result
        if not result:
            return
        try:
            if counts:
                data, rows = display_counts_csv(result)
                if not rows:
                    raise ValueError('当前总结中没有可见的计数或评分')
                stem = 'hotel-ai-counts'
            else:
                data = report_csv(self.output, result)
                stem = 'hotel-ai-summary' if is_ai_summary(result) else result['source_method']
            default = self.output / (stem + '.csv')
            path, _ = QFileDialog.getSaveFileName(self, '导出任务数据', str(default), 'CSV 文件 (*.csv)')
            if not path:
                return
            if Path(path).suffix.lower() != '.csv':
                raise ValueError('请选择 CSV 文件名')
            target = QSaveFile(path)
            if not target.open(QIODevice.WriteOnly):
                raise OSError(target.errorString())
            if target.write(data) != len(data) or not target.commit():
                raise OSError(target.errorString())
            self.status.setText('已导出任务数据')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, '导出失败', str(exc))

    def open_run(self, row, column):
        saved = self.manager.saved(int(self.history.item(row, 0).text()))
        self.show_report(saved.get('result') if saved else None, saved)
        self.navigate(4)

    def refresh(self):
        self.load_archives()
        self.update_overview()
        self.pages = [None]
        self.load_page()
        try:
            runs = self.manager.recent()
            rows = [(r['run_id'], MODES.get(r['mode'], CATALOG.get(r['mode'], (r['mode'],))[0]),
                     STATUS.get(r['status'], r['status']), r['started_at']) for r in runs]
            populate(self.history, rows, (0,))
            populate(self.recent_table, rows[:5], (0,))
            self.empty.setVisible(not rows)
            self.recent_table.setVisible(bool(rows))
        except (OSError, sqlite3.Error, RuntimeError, ValueError) as error:
            self.empty.setText('历史记录暂时无法读取，请查看运行日志。')
            self.empty.show()
            self.history.setRowCount(0)
            self.recent_table.setRowCount(0)
            self.log.appendPlainText(str(error))

    def previous(self):
        if len(self.pages) > 1:
            self.pages.pop()
            self.load_page()

    def forward(self):
        if self.cursor is not None:
            self.pages.append(self.cursor)
            self.load_page()

    def load_page(self):
        source = self.source.currentData()
        if source == 'network' and self.query:
            self.query = ''
            self.search.clear()
        try:
            data = (read_preview(self.output, self.pages[-1]) if source == 'network' else
                    read_scoped_mobile_preview(self.output, self.pages[-1], review_state=source, search=self.query))
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as error:
            self.log.appendPlainText(str(error))
            data = {'items': [], 'next_cursor': None}
        self.items = data['items']
        self.cursor = data['next_cursor']
        self.prev.setEnabled(len(self.pages) > 1)
        self.next.setEnabled(self.cursor is not None)
        self.download.setVisible(source == 'pending' and not self.query)
        self.download.setEnabled(bool(self.items))
        self.backfill.setVisible(source == 'pending')
        self.backfill.setEnabled(bool(self.items) and not self.active)
        if len(self.pages) == 1:
            counts = data.get('fold_counts')
            self.counts.setText('共 {total} 条    待复查 {pending}    已展开 {expanded}'.format(**counts)
                                if counts else f'本页 {len(self.items)} 条')
        elif source == 'network':
            self.counts.setText(f'本页 {len(self.items)} 条')
        self.copy.clear_tick()
        self.copy.setEnabled(False)
        self.body.clear()
        if not self.items:
            self.body.setPlaceholderText('没有匹配的点评。' if self.query else '当前范围暂无点评。')
        populate(self.grid, [(KINDS.get(r.get('kind'), '网页'), r.get('place') or r.get('object_key'),
                              r.get('score'), r.get('content'), r.get('fetched_at', '')[:19].replace('T', ' '))
                             for r in self.items], (2, 4))

    def copy_content(self):
        i = self.grid.currentRow()
        if 0 <= i < len(self.items):
            return self.items[i].get('content') or ''
        return ''

    def describe(self):
        self.copy.clear_tick()
        self.copy.setEnabled(bool(self.copy_content()))
        i = self.grid.currentRow()
        if not 0 <= i < len(self.items):
            return
        row = self.items[i]
        lines = [row.get('content') or '']
        if row.get('truncated'):
            lines.append('预览已截断，请查看导出文件。')
        if row.get('card_fields'):
            for field, value in row['card_fields'].items():
                if isinstance(value, bool):
                    value = '是' if value else '否'
                lines.append(f'{FIELD_NAMES.get(field, field)}    {value}')
        self.body.setPlainText('\n\n'.join(lines))

    def closeEvent(self, event):
        if self.review_export and self.review_export.isRunning():
            self.status.setText('正在导出，请完成后关闭')
            event.ignore()
            return
        if self.active and self.manager.worker and self.manager.worker.is_alive():
            event.ignore()
            if not self.closing and QMessageBox.question(self, '正在采集', '停止任务并在保存后退出？') == QMessageBox.Yes:
                self.closing = True
                self.cancel()
            return
        self.timer.stop()
        QApplication.instance().removeEventFilter(self.focus_ring)
        self.manager.close()
        if self.preferences.geometry.isChecked():
            self.settings.setValue('geometry', self.saveGeometry())
        event.accept()


def launch(output, adb=None, serial=None, smoke=False):
    app = QApplication.instance() or QApplication([])
    app.setStyle('Fusion')
    window = Desktop(output, adb, serial)
    window.show()
    if smoke:
        QTimer.singleShot(300, window.close)
    return app.exec()
