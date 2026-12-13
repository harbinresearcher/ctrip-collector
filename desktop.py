"""Native Qt workbench. Tasks run directly in the shared collection engine."""
import json
import sqlite3
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, QSettings
from PySide6.QtGui import QDesktopServices, QIcon, QPainter, QPixmap, QColor, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLineEdit, QComboBox, QCheckBox, QSpinBox, QPushButton, QLabel, QPlainTextEdit,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QSplitter,
    QTabWidget, QScrollArea, QFileDialog, QMessageBox, QToolBar,
)
from workbench_jobs import make_job
from workbench_tasks import TaskManager
from workbench_preview import read_scoped_mobile_preview, read_preview, write_pending_csv

KINDS = {'hotel': '酒店', 'sight': '景点', 'restaurant': '餐饮', 'shopping': '购物'}
MODES = {'app_reviews': 'App 点评', 'app_ai': '酒店 AI 总结', 'app_gallery': '酒店 AI 图集',
         'app_review_replay': '离线重读点评', 'reviews': '网页点评'}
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
STYLE = """
QWidget {font:12px "Microsoft YaHei UI"; color:#1e293b}
QMainWindow,QWidget#panel,QTabWidget::pane,QTableWidget,QPlainTextEdit,QScrollArea {background:#fff}
QToolBar, QToolBar * {background:#f8fafc; border:0; spacing:6px; padding:4px}
QToolButton:hover, QPushButton:hover, QHeaderView::section:hover {background:#eaf2ff}
QLabel#heading {font-size:14px; font-weight:600}
QLabel#hint {color:#52657e; padding:4px 0}
QLineEdit,QSpinBox,QComboBox,QPushButton {background:#fff; border:1px solid #dbe3ee; border-radius:4px; padding:3px 7px; min-height:21px}
QLineEdit:focus,QSpinBox:focus,QComboBox:focus {border-color:#6695dc; background:#f7fbff}
QPushButton#primary {background:#245ed2; color:white; border:0; font-weight:600; padding:6px}
QPushButton#primary:hover {background:#194cab}
QPushButton:disabled,QPushButton#primary:disabled {color:#8896aa; background:#eef2f7}
QCheckBox {padding:3px 0; spacing:7px}
QTabWidget::pane,QPlainTextEdit,QTableWidget,QScrollArea {border:0}
QTabBar::tab {padding:8px 16px; border-bottom:2px solid #e2e8f0; color:#52657e}
QTabBar::tab:selected {color:#245ed2; border-bottom:2px solid #245ed2; font-weight:600}
QHeaderView::section {background:#f1f5f9; padding:6px; border:0; border-right:1px solid #e2e8f0; color:#475569}
QTableWidget {alternate-background-color:#f8fafc; selection-background-color:#dfecff; selection-color:#173c80}
QTableWidget::item {padding:0 5px; border-bottom:1px solid #edf1f5}
QSplitter::handle {background:#e2e8f0}
QStatusBar,QStatusBar * {background:#f1f5f9; color:#455970}
QStatusBar::item {border:0}
QPlainTextEdit {padding:6px; selection-background-color:#245ed2}
"""


def combo(mapping):
    box = QComboBox()
    for value, title in mapping.items():
        box.addItem(title, value)
    return box


def label(text, name='hint'):
    item = QLabel(text)
    item.setObjectName(name)
    item.setWordWrap(True)
    return item


def button(title, action):
    item = QPushButton(title)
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
    grid.verticalHeader().hide()
    grid.verticalHeader().setDefaultSectionSize(28)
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
                font.setFamily('Consolas')
                cell.setFont(font)
            grid.setItem(i, j, cell)
    if grid.rowCount():
        grid.selectRow(0)


def logo():
    tile = QPixmap(64, 64)
    tile.fill(Qt.transparent)
    with QPainter(tile) as paint:
        paint.setRenderHint(QPainter.Antialiasing)
        paint.setPen(Qt.NoPen)
        paint.setBrush(QColor('#245ed2'))
        paint.drawRoundedRect(0, 0, 64, 64, 13, 13)
        for x, height in ((13, 18), (27, 32), (41, 40)):
            paint.setBrush(QColor('#a2d9ff' if x == 13 else '#ffffff'))
            paint.drawRoundedRect(x, 51-height, 10, height, 3, 3)
    return QIcon(tile)


class Desktop(QMainWindow):
    def __init__(self, output, adb=None, serial=None):
        super().__init__()
        QApplication.styleHints().setColorScheme(Qt.ColorScheme.Light)
        self.setWindowTitle('携程采集工作台')
        self.setWindowIcon(logo())
        self.setStyleSheet(STYLE)
        self.resize(1180, 760)
        self.setMinimumSize(900, 580)
        self.settings = QSettings('CtripCollector', 'Desktop')
        self.output = Path(output).resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.manager = TaskManager(self.output)
        self.active = False
        self.closing = False
        self.pages = [None]
        self.items = []
        bar = QToolBar()
        bar.setMovable(False)
        self.addToolBar(bar)
        brand = QLabel()
        brand.setPixmap(self.windowIcon().pixmap(22, 22))
        bar.addWidget(brand)
        bar.addWidget(label('携程采集工作台  ', 'heading'))
        bar.addSeparator()
        bar.addAction('新建任务', self.new_task).setShortcut(QKeySequence.New)
        bar.addAction('刷新数据', self.refresh).setShortcut('F5')
        self.folder_action = bar.addAction('切换目录', self.choose_folder)
        bar.addAction('打开输出目录', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output))))
        self.status = QLabel('就绪')
        self.statusBar().addWidget(self.status)
        self.path_label = QLabel(str(self.output))
        self.statusBar().addPermanentWidget(self.path_label)
        self.split = QSplitter()
        self.split.setHandleWidth(2)
        self.setCentralWidget(self.split)
        left = QWidget()
        left.setObjectName('panel')
        layout = QVBoxLayout(left)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        layout.addWidget(label('采集任务', 'heading'))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.config = QWidget()
        self.config.setObjectName('panel')
        scroll.setWidget(self.config)
        layout.addWidget(scroll)
        form = self.form = QFormLayout(self.config)
        form.setContentsMargins(0, 4, 6, 4)
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.mode = combo(MODES)
        self.kind = combo(KINDS)
        self.name, self.code = QLineEdit(), QLineEdit()
        self.name.setPlaceholderText('与 App 标题保持一致')
        self.code.setPlaceholderText('详情链接中的数字 ID')
        self.url = QLineEdit()
        self.url.setPlaceholderText('粘贴携程详情链接')
        self.limit = QSpinBox()
        self.limit.setRange(1, 100000)
        self.limit.setValue(500)
        self.limit.setSuffix(' 条')
        self.gallery = QSpinBox()
        self.gallery.setRange(1, 500)
        self.gallery.setValue(10)
        self.gallery.setSuffix(' 页')
        for title, widget in [('采集方式', self.mode), ('对象类型', self.kind), ('对象名称', self.name),
                              ('对象编号', self.code), ('详情链接', self.url), ('目标数量', self.limit),
                              ('图集上限', self.gallery)]:
            form.addRow(title, widget)
        self.ai = QCheckBox('同时保存酒店首屏 AI 总结')
        self.expand = QCheckBox('展开长评并核对正文')
        self.advanced = QCheckBox('高级设置')
        self.reuse = QCheckBox('跳过已保存的展开正文')
        self.reuse.setChecked(True)
        self.reread = QCheckBox('重新读取已达到目标的对象')
        self.images = QCheckBox('保存点评图片裁图')
        self.more_ai = QCheckBox('尝试展开酒店 AI 总结')
        self.tip = label('')
        for field in (self.ai, self.expand, self.tip, self.advanced, self.reuse, self.reread, self.images, self.more_ai):
            form.addRow(field)
        self.swipes = QSpinBox()
        self.swipes.setRange(0, 800000)
        self.swipes.setSpecialValueText('自动')
        self.adb = QLineEdit(str(adb or ''))
        self.serial = QLineEdit(serial or '')
        self.serial.setPlaceholderText('留空自动选择')
        form.addRow('滑动上限', self.swipes)
        form.addRow('ADB 路径', self.adb)
        form.addRow('设备编号', self.serial)
        for field in (self.mode, self.kind):
            field.currentIndexChanged.connect(self.options)
        for field in (self.advanced, self.ai, self.expand):
            field.toggled.connect(self.options)
        self.start = button('开始采集    F9', self.run)
        self.options()
        self.start.setObjectName('primary')
        self.start.setShortcut('F9')
        self.stop = button('停止并保存', self.cancel)
        self.stop.setEnabled(False)
        layout.addWidget(self.start)
        layout.addWidget(self.stop)
        self.split.addWidget(left)
        right = QSplitter(Qt.Vertical)
        right.setHandleWidth(2)
        self.split.addWidget(right)
        self.split.setSizes([316, 864])
        self.split.setStretchFactor(1, 1)
        self.tabs = QTabWidget()
        right.addWidget(self.tabs)
        panel = QWidget()
        self.tabs.addTab(panel, '点评数据')
        data = QVBoxLayout(panel)
        data.setContentsMargins(8, 8, 8, 6)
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
        for index, width in ((0, 62), (1, 158), (2, 58), (4, 164)):
            self.grid.setColumnWidth(index, width)
        self.body = QPlainTextEdit(readOnly=True)
        self.body.setPlaceholderText('这里会显示选中点评的正文和字段。可按 Ctrl+C 复制选中内容。')
        body_split = QSplitter(Qt.Vertical)
        body_split.setHandleWidth(2)
        body_split.addWidget(self.grid)
        body_split.addWidget(self.body)
        body_split.setSizes([380, 130])
        data.addWidget(body_split)
        self.history = table(['任务号', '采集方式', '状态', '开始时间'], 1)
        self.history.setColumnWidth(3, 245)
        self.tabs.addTab(self.history, '任务历史')
        self.report = QPlainTextEdit(readOnly=True)
        self.tabs.addTab(self.report, '任务报告')
        self.history.cellDoubleClicked.connect(self.open_run)
        logs = QWidget()
        bottom = QVBoxLayout(logs)
        bottom.setContentsMargins(8, 4, 8, 4)
        bottom.addWidget(label('运行日志', 'heading'))
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setPlaceholderText('等待任务启动。采集进度、停止原因与错误会显示在这里。')
        bottom.addWidget(self.log)
        right.addWidget(logs)
        right.setSizes([550, 150])
        self.grid.itemSelectionChanged.connect(self.describe)
        self.source.currentIndexChanged.connect(self.refresh)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.refresh()
        self.poll()
        if self.settings.contains('geometry'):
            self.restoreGeometry(self.settings.value('geometry'))

    def options(self):
        mode = self.mode.currentData()
        reviews = mode == 'app_reviews'
        hotel = reviews and self.kind.currentData() == 'hotel'
        advanced = self.advanced.isChecked()
        device = mode in ('app_reviews', 'app_ai', 'app_gallery')
        for widget, visible in (
            (self.kind, reviews), (self.name, device), (self.code, device), (self.url, mode == 'reviews'),
            (self.limit, reviews or mode == 'reviews'), (self.gallery, mode == 'app_gallery'),
            (self.ai, hotel), (self.expand, reviews), (self.advanced, mode != 'app_review_replay'),
            (self.reuse, advanced and reviews and self.expand.isChecked()),
            (self.reread, advanced and (reviews or mode == 'reviews')),
            (self.images, advanced and reviews), (self.swipes, advanced and reviews),
            (self.more_ai, advanced and hotel and self.ai.isChecked()),
            (self.adb, advanced and device), (self.serial, advanced and device)
        ):
            self.form.setRowVisible(widget, visible)
        self.start.setText('开始重读    F9' if mode == 'app_review_replay' else '开始采集    F9')
        self.tip.setText({
            'app_reviews': '请在携程 App 打开对应点评列表。展开长评默认跳过已有展开正文，仍需逐屏查找。',
            'app_ai': '请打开酒店点评页，停在 AI 总结可见的位置。',
            'app_gallery': '请打开酒店 AI 图集，停在第一张图片。',
            'app_review_replay': '从本地归档重读四类 App 点评，生成独立 CSV。无需连接设备。',
            'reviews': '读取详情链接中的公开点评。需要验证时，请按运行提示操作。'
        }[mode])

    def request(self):
        mode = self.mode.currentData()
        advanced = self.advanced.isChecked()
        if mode == 'app_review_replay':
            return dict(mode=mode, review_kinds=list(KINDS))
        if mode == 'reviews':
            return dict(mode=mode, urls=[self.url.text().strip()], limit=self.limit.value(),
                        refresh=advanced and self.reread.isChecked())
        kind = self.kind.currentData() if mode == 'app_reviews' else 'hotel'
        req = dict(mode=mode, kind=kind, name=self.name.text().strip(), resource_id=self.code.text().strip())
        if mode == 'app_reviews':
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
        if self.active:
            return
        self.mode.setCurrentIndex(0)
        for box in (self.name, self.code, self.url):
            box.clear()
        for option in (self.advanced, self.expand, self.reread, self.ai, self.more_ai, self.images):
            option.setChecked(False)
        self.reuse.setChecked(True)
        self.swipes.setValue(0)
        self.limit.setValue(500)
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
            self.output = Path(path)
            self.path_label.setText(path)
            self.manager = TaskManager(self.output)
            self.report.clear()
            self.log.clear()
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
            QMessageBox.warning(self, '任务未启动', str(error))
            return
        self.active = True
        self.tabs.setCurrentIndex(0)
        self.report.clear()
        self.timer.start(500)
        self.poll()

    def cancel(self):
        self.manager.cancel()
        self.stop.setEnabled(False)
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
        self.stop.setEnabled(status == 'running' and not state.get('stop_requested') and not state.get('other_workbench'))
        self.backfill.setEnabled(not running and self.grid.currentRow() >= 0)
        self.status.setText(STATUS.get(status, status))
        messages = list(state['messages'])
        if state.get('error'):
            messages.append(state['error'])
        if state.get('history_error'):
            messages.append(state['history_error'])
        text = '\n'.join(messages)
        if text != self.log.toPlainText():
            self.log.setPlainText(text)
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        if running:
            if not self.timer.isActive():
                self.timer.start(750)
            return
        self.timer.stop()
        if state.get('result') is not None:
            self.report.setPlainText(json.dumps(state['result'], ensure_ascii=False, indent=2))
        if ended:
            if self.mode.currentData() == 'reviews':
                self.source.setCurrentIndex(self.source.findData('network'))
            elif self.source.currentData() == 'network':
                self.source.setCurrentIndex(0)
            self.refresh()
            if self.closing:
                self.close()

    def open_run(self, row, column):
        saved = self.manager.saved(int(self.history.item(row, 0).text()))
        self.report.setPlainText(json.dumps(saved, ensure_ascii=False, indent=2))
        self.tabs.setCurrentWidget(self.report)

    def refresh(self):
        self.pages = [None]
        self.load_page()
        try:
            runs = self.manager.recent()
            populate(self.history, [(r['run_id'], MODES.get(r['mode'], r['mode']),
                                     STATUS.get(r['status'], r['status']), r['started_at']) for r in runs], (0,))
        except (OSError, sqlite3.Error, RuntimeError, ValueError) as error:
            self.history.setRowCount(0)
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
        try:
            data = (read_preview(self.output, self.pages[-1]) if source == 'network' else
                    read_scoped_mobile_preview(self.output, self.pages[-1], review_state=source))
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as error:
            self.log.appendPlainText(str(error))
            data = {'items': [], 'next_cursor': None}
        self.items = data['items']
        self.cursor = data['next_cursor']
        self.prev.setEnabled(len(self.pages) > 1)
        self.next.setEnabled(self.cursor is not None)
        self.download.setVisible(source == 'pending')
        self.download.setEnabled(bool(self.items))
        self.backfill.setVisible(source == 'pending')
        self.backfill.setEnabled(bool(self.items) and not self.active)
        if len(self.pages) == 1:
            counts = data.get('fold_counts')
            self.counts.setText('共 {total} 条    待复查 {pending}    已展开 {expanded}'.format(**counts)
                                if counts else f'本页 {len(self.items)} 条')
        elif source == 'network':
            self.counts.setText(f'本页 {len(self.items)} 条')
        self.body.clear()
        populate(self.grid, [(KINDS.get(r.get('kind'), '网页'), r.get('place') or r.get('object_key'),
                              r.get('score'), r.get('content'), r.get('fetched_at', '')[:19].replace('T', ' '))
                             for r in self.items], (2, 4))

    def describe(self):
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
        if self.active and self.manager.worker and self.manager.worker.is_alive():
            event.ignore()
            if not self.closing and QMessageBox.question(self, '正在采集', '停止任务并在保存后退出？') == QMessageBox.Yes:
                self.closing = True
                self.cancel()
            return
        self.timer.stop()
        self.manager.close()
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
