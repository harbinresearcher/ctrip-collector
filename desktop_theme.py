"""Qt widgets for the warm desktop dashboard."""
import sqlite3
from contextlib import closing
from pathlib import Path
from PySide6.QtCore import Qt, QRectF, QEasingCurve, QVariantAnimation
from PySide6.QtGui import QPainterPath, QColor, QPainter, QPixmap, QIcon, QPen, QFont, QFontDatabase
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QGraphicsDropShadowEffect, QFrame,
                               QApplication)
from workbench_preview import fold_state_sql
from desktop_paper import SERIES, DARK_SERIES

PALETTE = ('#4a9d9a', '#e8b86d', '#c17767', '#6b8e8e')
STYLE = """
QLabel#ink {color:#3d8380}
QWidget {color:#3a3330; font-size:13px;font-weight:400; selection-background-color:#4a9d9a; selection-color:white}
QMainWindow, QWidget#canvas {background:#d4a088}
QFrame#toolbar {background:#faf8f5;border:none}
QPushButton#toggle {padding:0;background:transparent}
QLineEdit#search {padding:0 12px}
QFrame#sidebar {background:rgba(255,255,255,204);border-right:1px solid rgba(212,160,136,51)}
QFrame#cream {background:#faf8f5; border-radius:24px}
QFrame#cream:hover {border:1px solid rgba(212,160,136,38)}
QLabel#heading {font-size:18px;font-weight:600}
QLabel#title {font-size:24px;font-weight:600}
QLabel#metric {font-size:32px;font-weight:700;letter-spacing:-0.32px}
QLabel#hint {color:#6b8e8e;font-size:12px;font-weight:500;letter-spacing:0.48px}
QPushButton,QToolButton {background:rgba(255,255,255,204);border:none;border-radius:12px;padding:10px 16px;font-weight:500}
QPushButton:hover {background:rgba(74,157,154,30);color:#3d8380}
QPushButton:focus,QCheckBox:focus {border:1px solid rgba(74,157,154,100)}
QPushButton#primary {background:#4a9d9a;color:white;font-size:15px;font-weight:500;padding:12px 24px}
QPushButton#primary:hover {background:#3d8380}
QPushButton:disabled,QPushButton#primary:disabled {color:#938681;background:#eee8e2}
QLineEdit,QComboBox,QSpinBox,QPlainTextEdit#pageLabels {background:rgba(255,255,255,204);border:1px solid rgba(212,160,136,64);border-radius:12px;padding:10px 16px}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QPlainTextEdit#pageLabels:focus {border-color:rgba(74,157,154,88)}
QComboBox::drop-down {width:26px;border:0;background:transparent}
QSpinBox::up-button,QSpinBox::down-button {border:0;background:transparent;width:22px}
QComboBox QAbstractItemView {background:#faf8f5;selection-background-color:#4a9d9a}
QCheckBox {padding:4px 0;spacing:8px}
QCheckBox::indicator {width:14px;height:14px;border-radius:5px;border:1px solid rgba(107,142,142,110);background:rgba(107,142,142,12)}
QCheckBox::indicator:checked {background:#4a9d9a;border-color:#4a9d9a}
QTableWidget,QPlainTextEdit,QScrollArea,QScrollArea>QWidget>QWidget,QSplitter {border:none;background:transparent}
QHeaderView::section {background:#f4f0eb;color:#6b8e8e;padding:8px;border:none;text-align:left}
QTableWidget {alternate-background-color:#f6f1eb;selection-background-color:#dcebe6;selection-color:#3a3330}
QTableWidget::item {padding:0 8px;border-bottom:none}
QSplitter::handle {background:rgba(212,160,136,38)}
QScrollBar:horizontal {height:8px;background:transparent;margin:0 4px}
    QScrollBar::handle:horizontal {background:#d9c6bb;min-width:36px;border-radius:4px}
    QScrollBar::handle:horizontal:hover {background:#938681}
    QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {width:0;background:transparent;border:none}
    QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal,
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent}
    QScrollBar:vertical {width:6px;background:transparent}
QScrollBar::handle:vertical {background:#d9c6bb;min-height:30px;border-radius:3px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0}
"""


def theme(dark):
    if not dark:
        return STYLE
    result = STYLE
    for key, value in {
        '#d4a088':'#282423', '#faf8f5':'#302c2a', '#3a3330':'#ebe4dd',
        '#6b8e8e':'#a8c2bf', '#3d8380':'#89c9c3', '#938681':'#aa9e97',
        '#eee8e2':'#393332', '#dcebe6':'#354743', '#f6f1eb':'#342f2e',
        '#f4f0eb':'#373231', '#d9c6bb':'#6a5e58',
        'rgba(255,255,255,204)':'#36312f', 'rgba(255,255,255,153)':'#393532',
        'weight:400':'weight:360', 'weight:500':'weight:460',
        'weight:600':'weight:550', 'weight:700':'weight:640',
    }.items():
        result = result.replace(key,value)
    return result + '''
    QPushButton#primary:hover {background:#3d8380}
    QComboBox QAbstractItemView {background:#36312f;color:#ebe4dd}
    '''


def install_font():
    if 'Inter' not in QFontDatabase.families():
        fonts = Path.home() / 'AppData/Local/Programs'
        for path in fonts.glob('*/jbr/lib/fonts/Inter-*.otf'):
            if path.stem in ('Inter-Regular', 'Inter-SemiBold'):
                QFontDatabase.addApplicationFont(str(path))
    font = QFont()
    font.setFamilies(['Inter', 'Segoe UI', 'Microsoft YaHei UI'])
    font.setPixelSize(13)
    font.setFeature(QFont.Tag('tnum'), 1)
    QApplication.setFont(font)


class Lift(QWidget):
    """Animate the inner widget without moving siblings in the layout."""
    def __init__(self, child, primary=False):
        super().__init__()
        self.child = child
        child.setParent(self)
        self.primary = primary
        self.shadow = QGraphicsDropShadowEffect(child)
        self.setGraphicsEffect(self.shadow)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(150)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.valueChanged.connect(self.draw)
        if primary:
            self.setFixedHeight(52)
            child.pressed.connect(lambda: self.animate(-1))
            child.released.connect(lambda: self.animate(int(self.underMouse())))
        self.draw(0)

    def sizeHint(self):
        return self.child.sizeHint()

    def resizeEvent(self, event):
        self.draw(0)

    def draw(self, t):
        self.position = t
        press = max(0, -t)
        active = press > 0
        t = max(0, t)
        inset = round(min(3, self.width() * .01) * press)
        lift = round(t * (2 if self.primary or self.window().property('paper') else 4))
        self.child.setGeometry(inset, 4 - lift, self.width() - 2*inset, self.height()-4-round(press))
        self.shadow.setBlurRadius((12+8*t if self.primary else 24+16*t) if not active else 6)
        self.shadow.setOffset(0, 4 if self.primary else 8+8*t)
        self.shadow.setColor(QColor(74,157,154,51) if self.primary else QColor(0,0,0,round(10+10*t)))

    def animate(self, end):
        self.animation.stop()
        if QApplication.instance().property('reduceMotion') or QApplication.instance().property('keyboardAction'):
            self.draw(0)
            return
        self.animation.setStartValue(float(self.position))
        self.animation.setEndValue(float(end))
        self.animation.start()

    def enterEvent(self, event):
        self.animate(1)

    def leaveEvent(self, event):
        self.animate(0)


def card():
    panel = QFrame()
    panel.setObjectName('cream')
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(24,24,24,24)
    layout.setSpacing(16)
    shell = Lift(panel)
    return shell, layout


def overview(folder):
    path = Path(folder) / 'reviews.sqlite3'
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=1)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'reviews_scoped' not in tables:
            return {}
        cols = {r[1] for r in db.execute('PRAGMA table_info(reviews_scoped)')}
        state = fold_state_sql('reviews_scoped_observations' in tables,
                               'reviews_scoped_expansions' in tables, 'has_expand' in cols)
        return {(kind, status): n for kind, status, n in db.execute(
            f'SELECT kind, {state}, count(*) FROM reviews_scoped GROUP BY 1,2')}


class Series(QWidget):
    def __init__(self, ring=False):
        super().__init__()
        self.ring = ring
        self.values = []
        self.setMinimumHeight(152)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            width, height = self.width(), self.height()
            dark = self.window().property('dark')
            paper = self.window().property('paper')
            colors = (DARK_SERIES if dark else SERIES) if paper else PALETTE
            ink = '#ebe4dd' if dark else '#141413' if paper else '#3a3330'
            muted = ('#b0aea5' if dark else '#3d3d3a') if paper else '#a8c2bf' if dark else '#6b8e8e'
            track = QColor(135,134,127,42) if paper else QColor(212,160,136,38)
            total = sum(n for _, n in self.values)
            if self.ring:
                d = min(height-24, width*.44)
                rect = QRectF(12,(height-d)/2,d,d)
                p.setPen(QPen(track,16))
                p.drawEllipse(rect)
                angle = 90*16
                for i, (_, n) in enumerate(self.values):
                    span = round(5760*n/total) if total else 0
                    p.setPen(QPen(QColor(colors[i]),16))
                    p.drawArc(rect,angle,-span)
                    angle -= span
                p.setPen(QColor(ink))
                p.drawText(rect, Qt.AlignCenter, f'{total:,} 条' if total else '暂无数据')
            for i,(name,n) in enumerate(self.values):
                y = int((i+.5)*height/len(self.values))
                left = int(d)+40 if self.ring else 0
                p.setPen(QColor(muted))
                p.drawText(left+16,y+5,name)
                p.setPen(QColor(ink))
                p.drawText(QRectF(width-80,y-12,80,24),Qt.AlignRight|Qt.AlignVCenter,f'{n:,}')
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(colors[i]))
                p.drawEllipse(left,y-4,8,8)
                if not self.ring:
                    length = max(0,width-136)
                    p.setBrush(track)
                    p.drawRoundedRect(QRectF(64,y-5,length,10),5,5)
                    if n:
                        p.setBrush(QColor(colors[i]))
                        p.drawRoundedRect(QRectF(64,y-5,length*n/max(v for _,v in self.values),10),5,5)

def nav_icon(index, paper=False, dark=False):
    tile = QPixmap(40,40)
    tile.fill(Qt.transparent)
    with QPainter(tile) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(('#b0aea5' if dark else '#3d3d3a') if paper else '#6b8e8e'),3,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        paint_symbol(p, index)
    return QIcon(tile)


def paint_symbol(p, index):
    if index == 5:
        p.drawEllipse(14,14,12,12)
        p.translate(20,20)
        for _ in range(8):
            p.drawLine(-3,-17,3,-17)
            p.drawLine(3,-17,5,-13)
            p.drawLine(5,-13,8,-11)
            p.drawLine(8,-11,10,-14)
            p.rotate(45)
    elif index == 7:
        for y in (9,20,31):
            p.drawLine(5,y,35,y)
    elif index == 6:
        p.drawEllipse(4,4,22,22)
        p.drawLine(24,24,35,35)
    elif index == 0:
        for x, y, h in ((4,4,18), (4,28,8), (23,4,8), (23,18,18)):
            p.drawRoundedRect(x, y, 13, h, 3, 3)
    elif index == 1:
        p.drawRoundedRect(4, 4, 32, 32, 9, 9)
        p.drawLine(13,20,27,20)
        p.drawLine(20,13,20,27)
    elif index == 2:
        bubble = QPainterPath()
        bubble.moveTo(11, 5)
        bubble.lineTo(29, 5)
        bubble.quadTo(36, 5, 36, 12)
        bubble.lineTo(36, 23)
        bubble.quadTo(36, 30, 29, 30)
        bubble.lineTo(18, 30)
        bubble.lineTo(9, 36)
        bubble.lineTo(9, 30)
        bubble.quadTo(4, 29, 4, 23)
        bubble.lineTo(4, 12)
        bubble.quadTo(4, 5, 11, 5)
        p.drawPath(bubble)
        p.drawLine(13,14,27,14)
        p.drawLine(13,21,21,21)
    elif index == 3:
        p.drawArc(4,4,32,32,195*16,322*16)
        p.drawLine(4,7,4,15)
        p.drawLine(4,15,12,15)
        p.drawLine(20,11,20,20)
        p.drawLine(20,20,27,24)
    else:
        p.drawRoundedRect(5,3,30,34,6,6)
        for x, y in ((13,22), (20,12), (27,17)):
            p.drawLine(x,y,x,28)
