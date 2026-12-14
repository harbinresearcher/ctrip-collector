"""Local desktop preferences and the workbench mark."""
from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap, QIcon, QPen
from PySide6.QtWidgets import QCheckBox, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit
from desktop_effects import Number, Choice, MotionButton, tween, move_to, keyboard


def logo(paper=True):
    # A folded paper fan with a compass-shaped opening.
    tile = QPixmap(256, 256)
    tile.fill(Qt.transparent)
    with QPainter(tile) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(128, 128)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#ca6747' if paper else '#398780'))
        blade = QPainterPath()
        blade.moveTo(19, -32)
        blade.lineTo(81, -88)
        blade.quadTo(86, -92, 91, -86)
        blade.lineTo(112, -57)
        blade.quadTo(117, -50, 108, -47)
        blade.lineTo(32, -13)
        blade.closeSubpath()
        for _ in range(9):
            p.drawPath(blade)
            p.rotate(40)
        p.setBrush(QColor('#df936e' if paper else '#e8b86d'))
        p.rotate(16)
        p.drawRoundedRect(QRectF(-19,-19,38,38), 9, 9)
    return QIcon(tile)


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
