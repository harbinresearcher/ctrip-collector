"""Local desktop preferences and the workbench mark."""
import sys

from PySide6.QtCore import Qt, QRectF, QPointF, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPixmap, QIcon, QPen
from PySide6.QtWidgets import QCheckBox, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QWidget
from desktop_effects import Number, Choice, MotionButton, tween, move_to, keyboard
from PySide6.QtCore import QThread, Signal

from environment_check import check_environment, install_missing

REPO_URL = 'https://github.com/harbinresearcher/ctrip-collector'

# GitHub 官方 16x16 标记：圆底镂空八爪猫，转成绝对坐标的三次贝塞尔。
GITHUB_MARK = (
    ((8.0, 0.0), (3.58, 0.0), (0.0, 3.58), (0.0, 8.0)),
    ((0.0, 8.0), (0.0, 11.54), (2.29, 14.53), (5.47, 15.59)),
    ((5.47, 15.59), (5.87, 15.66), (6.02, 15.42), (6.02, 15.21)),
    ((6.02, 15.21), (6.02, 15.02), (6.01, 14.39), (6.01, 13.72)),
    ((6.01, 13.72), (4.0, 14.09), (3.48, 13.23), (3.32, 12.78)),
    ((3.32, 12.78), (3.23, 12.55), (2.84, 11.84), (2.5, 11.65)),
    ((2.5, 11.65), (2.22, 11.5), (1.82, 11.13), (2.49, 11.12)),
    ((2.49, 11.12), (3.12, 11.11), (3.57, 11.7), (3.72, 11.94)),
    ((3.72, 11.94), (4.44, 13.15), (5.59, 12.81), (6.05, 12.6)),
    ((6.05, 12.6), (6.12, 12.08), (6.33, 11.73), (6.56, 11.53)),
    ((6.56, 11.53), (4.78, 11.33), (2.92, 10.64), (2.92, 7.58)),
    ((2.92, 7.58), (2.92, 6.71), (3.23, 5.99), (3.74, 5.43)),
    ((3.74, 5.43), (3.66, 5.23), (3.38, 4.41), (3.82, 3.31)),
    ((3.82, 3.31), (3.82, 3.31), (4.49, 3.1), (6.02, 4.13)),
    ((6.02, 4.13), (6.66, 3.95), (7.34, 3.86), (8.02, 3.86)),
    ((8.02, 3.86), (8.7, 3.86), (9.38, 3.95), (10.02, 4.13)),
    ((10.02, 4.13), (11.55, 3.09), (12.22, 3.31), (12.22, 3.31)),
    ((12.22, 3.31), (12.66, 4.41), (12.38, 5.23), (12.3, 5.43)),
    ((12.3, 5.43), (12.81, 5.99), (13.12, 6.7), (13.12, 7.58)),
    ((13.12, 7.58), (13.12, 10.65), (11.25, 11.33), (9.47, 11.53)),
    ((9.47, 11.53), (9.76, 11.78), (10.01, 12.26), (10.01, 13.01)),
    ((10.01, 13.01), (10.01, 14.08), (10.0, 14.94), (10.0, 15.21)),
    ((10.0, 15.21), (10.0, 15.42), (10.15, 15.67), (10.55, 15.59)),
    ((10.55, 15.59), (13.8124, 14.4939), (16.0, 11.4416), (16.0, 8.0)),
    ((16.0, 8.0), (16.0, 3.58), (12.42, 0.0), (8.0, 0.0)),
)


def github_path():
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    for index, (start, control1, control2, end) in enumerate(GITHUB_MARK):
        if index == 0:
            path.moveTo(*start)
        path.cubicTo(*control1, *control2, *end)
    path.closeSubpath()
    return path


MARK = 32
PAD = 4


PIXEL = (
    '.......ll...',
    '......llll..',
    '.....slll...',
    '.....s......',
    '...oooooo...',
    '..oooooooo..',
    '.oooOOooooo.',
    '.oooOOooooo.',
    '.oooooooooo.',
    '.oooooooooo.',
    '..oooooooo..',
    '...oooooo...',
    '....oooo....',
)
PIXEL_COLORS = {'o': '#ee7a2e', 'O': '#f8ae66', 'l': '#5f9440', 's': '#7a5230'}


def orange_pixels():
    """逐像素摆出来的小橘子；放大时用最近邻，边缘保持方块。"""
    pixmap = QPixmap(12, 13)
    pixmap.fill(Qt.transparent)
    with QPainter(pixmap) as p:
        for y, row in enumerate(PIXEL):
            for x, key in enumerate(row):
                if key in PIXEL_COLORS:
                    p.fillRect(x, y, 1, 1, QColor(PIXEL_COLORS[key]))
    return pixmap


def pixel_orange(size):
    """按整数倍放大，保持像素边缘干净。"""
    master = orange_pixels()
    factor = max(1, size // 13)
    return master.scaled(12 * factor, 14 * factor, Qt.IgnoreAspectRatio, Qt.FastTransformation)


def orange_icon():
    icon = QIcon()
    for size in (28, 42, 56, 84, 168):
        icon.addPixmap(pixel_orange(size))
    return icon


def logo(paper=True):
    # 窗口、任务栏和后台都用同一个小橘子。
    return orange_icon()


class Switch(QCheckBox):
    def __init__(self, title):
        super().__init__(title)
        self.setFixedHeight(32)
        self.setCursor(Qt.PointingHandCursor)
        self.level = 0.
        self.transition = tween(self, 180, self.draw_level)
        self.toggled.connect(self.toggle_level)

    def toggle_level(self, checked):
        if not self.isVisible():
            self.transition.stop()
            self.draw_level(float(checked))
        else:
            move_to(self.transition, self.level, int(checked))

    def draw_level(self, level):
        self.level = level
        self.update()

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, event):
        dark = self.window().property('dark')
        on = QColor('#cc7353' if self.window().property('paper') else '#438e87')
        off = QColor('#55534f' if dark else '#d6d4ca')
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setOpacity(1 if self.isEnabled() else .5)
            p.setPen(self.palette().windowText().color())
            p.drawText(self.rect().adjusted(0,0,-50,0), Qt.AlignVCenter | Qt.AlignLeft, self.text())
            p.translate(0, -2)
            x = self.width() - 41
            p.setPen(Qt.NoPen)
            p.setBrush(QColor.fromRgbF(*(a+(b-a)*self.level for a,b in zip(off.getRgbF()[:3],on.getRgbF()[:3]))))
            p.drawRoundedRect(QRectF(x,7,38,22),11,11)
            p.setBrush(QColor('#fffdf9'))
            p.drawEllipse(QPointF(x+11+16*self.level,18),8,8)
            if self.hasFocus() and keyboard():
                p.setPen(QPen(on,1))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(x-2,5,42,26),13,13)


def section(column, title):
    frame = QFrame()
    frame.setObjectName('cream')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(22,16,22,16)
    layout.setSpacing(4)
    heading = QLabel(title)
    heading.setObjectName('heading')
    layout.addWidget(heading)
    layout.addSpacing(6)
    column.addWidget(frame)
    return layout


class EnvProbe(QThread):
    """在后台跑环境检查；补齐也在这里做，避免卡住界面。"""
    done = Signal(object)

    def __init__(self, folder, install=False, parent=None):
        super().__init__(parent)
        self.folder = folder
        self.install = install

    def run(self):
        try:
            report = check_environment(self.folder)
            if self.install and report['missing']:
                report['installed'] = install_missing(
                    report, self.folder, frozen=bool(getattr(sys, 'frozen', False)))
                report = {**check_environment(self.folder), 'installed': report['installed']}
        except Exception as error:  # noqa: BLE001 - 线程里不能把异常抛给 Qt
            report = {'error': str(error) or type(error).__name__}
        self.done.emit(report)


class EnvCard(QWidget):
    """首次使用检查：先说结论，只把需要动手的项目列出来。"""

    ORDER = ('python', 'packages', 'adb', 'browser', 'ocr', 'output', 'device')
    MARK = {'missing': '×', 'warn': '!'}

    def __init__(self, host, layout):
        super().__init__()
        self.host = host
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(6)
        self.summary = QLabel('还没检查过本机环境。')
        self.summary.setWordWrap(True)
        self.column.addWidget(self.summary)
        self.details = QVBoxLayout()
        self.details.setContentsMargins(0, 2, 0, 0)
        self.details.setSpacing(4)
        self.column.addLayout(self.details)
        self.column.addSpacing(2)
        self.action = MotionButton('检查环境')
        self.action.clicked.connect(self.start)
        self.column.addWidget(self.action, 0, Qt.AlignLeft)
        layout.addWidget(self)
        self.rows = []
        self.probe = None
        self.report = None
        self.install = False
        if not host.settings.value('envChecked', False, type=bool):
            self.start(install=False)

    def clear_rows(self):
        while self.details.count():
            item = self.details.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.rows = []

    def add_row(self, text):
        row = QLabel(text)
        row.setObjectName('hint')
        row.setWordWrap(True)
        self.details.addWidget(row)
        self.rows.append(row)

    def primary(self, on):
        # 只有需要动手时才用陶色主按钮，其余保持象牙底色按钮。
        self.action.setObjectName('primary' if on else '')
        self.action.style().unpolish(self.action)
        self.action.style().polish(self.action)

    def start(self, install=None):
        if install is None:
            install = self.install
        if self.probe and self.probe.isRunning():
            return
        self.install = False
        self.clear_rows()
        self.action.setEnabled(False)
        self.action.setText('正在修复…' if install else '正在检查…')
        self.summary.setText('正在检查运行库、ADB、浏览器和输出目录…' if not install
                             else '正在安装缺失的组件，请稍候…')
        self.probe = EnvProbe(self.host.output, install=install, parent=self)
        self.probe.done.connect(self.finish)
        self.probe.start()

    def finish(self, report):
        self.action.setEnabled(True)
        self.report = report
        self.clear_rows()
        if report.get('error'):
            self.summary.setText('检查没能完成：' + report['error'])
            self.action.setText('重新检查')
            self.primary(False)
            return
        checks = {item['id']: item for item in report['checks']}
        missing = [checks[key] for key in self.ORDER
                   if key in checks and checks[key]['required'] and checks[key]['state'] == 'missing']
        warnings = [checks[key] for key in self.ORDER
                    if key in checks and checks[key]['state'] == 'warn']
        fixed = [item for item in report.get('installed', []) if item['ok']]
        for item in missing + warnings:
            self.add_row(f'{self.MARK.get(item["state"], "·")} {item["title"]}：{item["detail"]}')
        if not missing:
            self.summary.setText('环境就绪，可以开始采集。' if not warnings
                                 else '环境可用；下面几项不影响网页采集。')
            self.action.setText('重新检查')
            self.install = False
            self.primary(False)
        else:
            head = '缺少 ' + '、'.join(item['title'] for item in missing) + '。'
            if fixed:
                head += ' 已补上 ' + '、'.join(item['title'] for item in fixed) + '。'
            self.summary.setText(head)
            fixable = bool(report['fixable'])
            self.action.setText(f'修复 {len(missing)} 项' if fixable else '重新检查')
            self.install = fixable
            self.primary(fixable)
        self.host.settings.setValue('envChecked', True)


class RepoLink(QWidget):
    """页脚的仓库入口：只有一个图标，点它打开仓库。"""
    LABEL = 'GitHub 仓库'

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(self.LABEL)
        self.setAccessibleDescription('在浏览器打开 GitHub 仓库')
        self.setFixedSize(MARK + 2 * PAD, MARK + 2 * PAD)
        self.ink = 0.
        self.flow = tween(self, 160, self.drip)
        self.mark = github_path()

    def drip(self, level):
        self.ink = level
        self.update()

    def tone(self):
        paper = self.window().property('paper')
        dark = self.window().property('dark')
        if paper:
            return QColor('#afaea5' if dark else '#b0aea5'), QColor('#e9e7df' if dark else '#141413')
        return QColor('#a8c2bf' if dark else '#6b8e8e'), QColor('#89c9c3' if dark else '#3d8380')

    def blend(self, quiet, loud):
        level = self.ink
        return QColor.fromRgbF(*(a + (b - a) * level for a, b in zip(quiet.getRgbF()[:3], loud.getRgbF()[:3])))

    def open(self):
        QDesktopServices.openUrl(QUrl(REPO_URL))

    def paintEvent(self, event):
        quiet, loud = self.tone()
        color = self.blend(quiet, loud)
        box = min(self.width(), self.height()) - 2 * PAD
        left = (self.width() - box) / 2
        top = (self.height() - box) / 2
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            if self.hasFocus() and keyboard():
                p.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 110), 1))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 8, 8)
            p.save()
            p.translate(left, top)
            p.scale(box / 16, box / 16)
            p.fillPath(self.mark, color)
            p.restore()

    def enterEvent(self, event):
        super().enterEvent(event)
        move_to(self.flow, self.ink, 1)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        move_to(self.flow, self.ink, 0)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.open()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.open()
            return
        super().keyPressEvent(event)


def row(layout, text, field):
    line = QHBoxLayout()
    title = QLabel(text)
    title.setBuddy(field)
    field.setAccessibleName(text)
    line.addWidget(title)
    line.addStretch()
    field.setFixedWidth(156)
    field.setFixedHeight(36)
    line.addWidget(field)
    layout.addLayout(line)


class Preferences:
    def __init__(self, host, panel, kinds):
        self.host = host
        self.settings = host.settings
        self.fields = {}
        self.device_defaults = {}
        self.columns = QHBoxLayout(panel)
        self.columns.setContentsMargins(0,0,0,0)
        self.columns.setSpacing(16)
        left, right = QVBoxLayout(), QVBoxLayout()
        for column in (left, right):
            column.setSpacing(14)
            self.columns.addLayout(column, 1)
        # 首次使用检查放在右栏最上面：第一次打开就能看到，缺东西时按钮变「一键修复」。
        environment = section(right, '环境')
        self.env = EnvCard(host, environment)
        appearance = section(left, '外观与交互')
        for field in (host.paper, host.dark, host.motion):
            appearance.addWidget(field)
        self.geometry = self.switch(appearance, 'rememberWindow', '记住窗口大小和位置', True)
        self.geometry.toggled.connect(self.change_geometry)
        scope = section(right, '点评采集')
        self.kind = Choice()
        for key, title in kinds.items():
            self.kind.addItem(title, key)
        self.kind.setCurrentIndex(max(0, self.kind.findData(self.settings.value('defaults/kind', 'hotel'))))
        self.kind.currentIndexChanged.connect(self.change_kind)
        row(scope, '默认对象', self.kind)
        self.number(scope, 'limit', '目标条数', 500)
        self.switch(scope, 'ai', '酒店首屏同时保存 AI 总结')
        self.switch(scope, 'expand', '展开长评并核对正文')
        self.switch(scope, 'reuse', '跳过已有展开正文', True)

        device = section(left, 'Android 设备')
        self.adb = self.path(device, 'adb', 'ADB 路径', '自动检测')
        self.serial = self.path(device, 'serial', '设备编号', '留空自动选择')
        storage = section(left, '数据存储')
        self.folder = QLabel(str(host.output))
        self.folder.setTextFormat(Qt.PlainText)
        self.folder.setObjectName('hint')
        self.folder.setWordWrap(True)
        self.folder.setTextInteractionFlags(Qt.TextSelectableByMouse)
        storage.addWidget(self.folder)
        storage.addSpacing(6)
        actions = QHBoxLayout()
        self.choose = MotionButton('切换目录')
        self.choose.clicked.connect(host.choose_folder)
        actions.addWidget(self.choose)
        show = MotionButton('打开目录')
        show.clicked.connect(host.open_folder.click)
        actions.addWidget(show)
        storage.addLayout(actions)

        limits = section(right, '读取范围')
        self.number(limits, 'gallery', '酒店图集', 10)
        self.number(limits, 'catalog_count', '列表与详情', 1)
        self.number(limits, 'page_count', '页面文字与字段', 1)
        advanced = section(right, '高级采集')
        enabled = self.switch(advanced, 'advanced', '新任务默认启用高级设置')
        self.number(advanced, 'swipes', '滑动上限', 0)
        self.switch(advanced, 'reread', '重新读取已达到目标的对象')
        self.switch(advanced, 'images', '保存点评图片裁图')
        self.switch(advanced, 'more_ai', '保存 AI 总结时尝试展开')
        self.switch(advanced, 'dishes', '餐厅详情继续读取推荐菜')
        for key in ('swipes', 'reread', 'images', 'more_ai', 'dishes'):
            control = self.fields[key][0]
            enabled.toggled.connect(control.setEnabled)
            control.setEnabled(enabled.isChecked())
        note = QLabel('采集偏好自动保存，点击「新建任务」应用。设备路径可在单次任务的高级设置中调整。')
        note.setWordWrap(True)
        note.setObjectName('hint')
        left.addWidget(note)
        reset = MotionButton('恢复采集默认值')
        reset.clicked.connect(self.reset)
        left.addWidget(reset, 0, Qt.AlignLeft)
        # 仓库入口紧贴默认值按钮，落在首屏可见的留白里，不用滚动才看得到。
        left.addSpacing(10)
        self.repo = RepoLink(host)
        left.addWidget(self.repo, 0, Qt.AlignLeft)
        left.addStretch()
        right.addStretch()

    def change_geometry(self, enabled):
        if not enabled:
            self.settings.remove('geometry')

    def change_kind(self):
        self.settings.setValue('defaults/kind', self.kind.currentData())

    def switch(self, layout, key, title, initial=False):
        widget = Switch(title)
        widget.setChecked(self.settings.value('defaults/'+key, initial, type=bool))
        widget.toggled.connect(lambda value: self.settings.setValue('defaults/'+key, value))
        layout.addWidget(widget)
        if key != 'rememberWindow':
            self.fields[key] = (widget, initial)
        return widget

    def number(self, layout, key, title, initial):
        target = getattr(self.host, key)
        field = Number()
        field.setRange(target.minimum(), target.maximum())
        field.setSuffix(target.suffix())
        field.setSpecialValueText(target.specialValueText())
        field.setValue(self.settings.value('defaults/'+key, initial, type=int))
        field.valueChanged.connect(lambda value: self.settings.setValue('defaults/'+key, value))
        self.fields[key] = (field, initial)
        row(layout, title, field)

    def path(self, layout, key, title, placeholder):
        target = getattr(self.host, key)
        original = target.text()
        self.device_defaults[key] = original
        field = QLineEdit(self.settings.value('defaults/'+key, original, type=str))
        field.setAccessibleName(title)
        field.setPlaceholderText(placeholder)
        field.setClearButtonEnabled(True)
        field.setFixedHeight(36)
        def update(value):
            self.settings.setValue('defaults/'+key, value)
            target.setText(value.strip() or original)
        field.textChanged.connect(update)
        target.setText(field.text().strip() or original)
        layout.addWidget(QLabel(title))
        layout.addWidget(field)
        return field

    def apply(self):
        for key, original in self.device_defaults.items():
            getattr(self.host, key).setText(getattr(self, key).text().strip() or original)
        self.host.kind.setCurrentIndex(self.kind.currentIndex())
        for key, (field, _) in self.fields.items():
            target = getattr(self.host, key)
            if isinstance(field, Number):
                target.setValue(field.value())
            else:
                target.setChecked(field.isChecked())

    def reset(self):
        self.kind.setCurrentIndex(0)
        for field, initial in self.fields.values():
            if isinstance(field, Number):
                field.setValue(initial)
            else:
                field.setChecked(initial)
