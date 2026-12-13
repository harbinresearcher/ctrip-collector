"""Qt widgets for the warm desktop dashboard."""
import sqlite3
from contextlib import closing
from pathlib import Path
from PySide6.QtCore import Qt, QRectF, QEasingCurve, QVariantAnimation, QEvent, QObject
from PySide6.QtGui import QColor, QPainter, QPixmap, QIcon, QPen, QFont, QFontDatabase
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QGraphicsDropShadowEffect, QFrame,
                               QApplication, QLineEdit, QComboBox, QSpinBox)
from workbench_preview import fold_state_sql

PALETTE = ('#4a9d9a', '#e8b86d', '#c17767', '#6b8e8e')
STYLE = """
QWidget {color:#3a3330; font-size:13px; selection-background-color:#4a9d9a; selection-color:white}
QMainWindow, QWidget#canvas {background:#d4a088}
QFrame#toolbar {background:#faf8f5;border-bottom:1px solid rgba(212,160,136,51)}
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
QPushButton:focus,QCheckBox:focus {border:1px solid #4a9d9a}
QPushButton#nav {text-align:left;background:transparent;padding:0 16px;height:40px}
QPushButton#nav:hover {background:rgba(255,255,255,153)}
QPushButton#nav:checked {color:#3d8380;background:rgba(74,157,154,31);font-weight:600}
QPushButton#primary {background:#4a9d9a;color:white;font-size:15px;font-weight:500;padding:12px 24px}
QPushButton#primary:hover {background:#3d8380}
QPushButton:disabled,QPushButton#primary:disabled {color:#938681;background:#eee8e2}
QLineEdit,QComboBox,QSpinBox {background:rgba(255,255,255,204);border:1px solid rgba(212,160,136,64);border-radius:12px;padding:10px 16px}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus {border-color:#4a9d9a}
QComboBox::drop-down {width:26px;border:0;background:transparent}
QSpinBox::up-button,QSpinBox::down-button {border:0;background:transparent;width:22px}
QComboBox QAbstractItemView {background:#faf8f5;selection-background-color:#4a9d9a}
QCheckBox {padding:4px 0;spacing:8px}
QTableWidget,QPlainTextEdit,QScrollArea,QScrollArea>QWidget>QWidget,QSplitter {border:none;background:transparent}
QHeaderView::section {background:#f2ebe4;color:#6b8e8e;padding:8px;border:none;text-align:left}
QTableWidget {alternate-background-color:#f6f1eb;selection-background-color:#dcebe6;selection-color:#3a3330}
QTableWidget::item {padding:0 8px;border-bottom:1px solid rgba(212,160,136,38)}
QSplitter::handle {background:rgba(212,160,136,38)}
QScrollBar:vertical {width:10px;background:transparent}
QScrollBar::handle:vertical {background:#d9c6bb;min-height:24px;border-radius:5px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0}
"""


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
            child.pressed.connect(lambda: self.draw(-1))
            child.released.connect(lambda: self.draw(int(self.underMouse())))
        self.draw(0)

    def sizeHint(self):
        return self.child.sizeHint()

    def resizeEvent(self, event):
        self.draw(0)

    def draw(self, t):
        active = t < 0
        t = max(0, t)
        inset = round(self.width() * .01) if active else 0
        lift = round(t * (2 if self.primary else 4))
        self.child.setGeometry(inset, 4 - lift, self.width() - 2*inset, self.height()-4-int(active))
        self.shadow.setBlurRadius((12+8*t if self.primary else 24+16*t) if not active else 6)
        self.shadow.setOffset(0, 4 if self.primary else 8+8*t)
        self.shadow.setColor(QColor(74,157,154,51) if self.primary else QColor(0,0,0,round(10+10*t)))

    def animate(self, end):
        if QApplication.instance().property('reduceMotion'):
            return
        self.animation.stop()
        self.animation.setStartValue(float(self.animation.currentValue() or 0))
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


class FocusRing(QObject):
    def eventFilter(self, obj, event):
        if isinstance(obj, (QLineEdit, QSpinBox, QComboBox)) and not isinstance(obj.parent(), QSpinBox):
            if event.type() == QEvent.FocusIn:
                effect = QGraphicsDropShadowEffect(obj)
                effect.setOffset(0,0)
                effect.setBlurRadius(6)
                effect.setColor(QColor(74,157,154,100))
                obj.setGraphicsEffect(effect)
            elif event.type() == QEvent.FocusOut:
                obj.setGraphicsEffect(None)
        return False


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
            total = sum(n for _, n in self.values)
            if self.ring:
                d = min(height-24, width*.44)
                rect = QRectF(12,(height-d)/2,d,d)
                p.setPen(QPen(QColor(212,160,136,38),16))
                p.drawEllipse(rect)
                angle = 90*16
                for i, (_, n) in enumerate(self.values):
                    span = round(5760*n/total) if total else 0
                    p.setPen(QPen(QColor(PALETTE[i]),16))
                    p.drawArc(rect,angle,-span)
                    angle -= span
                p.setPen(QColor('#3a3330'))
                p.drawText(rect, Qt.AlignCenter, f'{total:,} 条' if total else '暂无数据')
            for i,(name,n) in enumerate(self.values):
                y = int((i+.5)*height/len(self.values))
                left = int(d)+40 if self.ring else 0
                p.setPen(QColor('#6b8e8e'))
                p.drawText(left+16,y+5,name)
                p.setPen(QColor('#3a3330'))
                p.drawText(QRectF(width-80,y-12,80,24),Qt.AlignRight|Qt.AlignVCenter,f'{n:,}')
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(PALETTE[i]))
                p.drawEllipse(left,y-4,8,8)
                if not self.ring:
                    length = max(0,width-136)
                    p.setBrush(QColor(212,160,136,38))
                    p.drawRoundedRect(QRectF(64,y-5,length,10),5,5)
                    if n:
                        p.setBrush(QColor(PALETTE[i]))
                        p.drawRoundedRect(QRectF(64,y-5,length*n/max(v for _,v in self.values),10),5,5)

def nav_icon(index):
    tile = QPixmap(40,40)
    tile.fill(Qt.transparent)
    with QPainter(tile) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor('#6b8e8e'),3,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        if index == 5:
            for y in (9,20,31):
                p.drawLine(5,y,35,y)
        elif index == 6:
            p.drawEllipse(4,4,22,22)
            p.drawLine(24,24,35,35)
        elif index == 0:
            for x in (4,23):
                for y in (4,23):
                    p.drawRoundedRect(x,y,13,13,3,3)
        elif index == 1:
            p.drawEllipse(4,4,32,32)
            p.drawLine(13,20,27,20)
            p.drawLine(20,13,20,27)
        elif index == 2:
            p.drawRoundedRect(3,6,34,28,4,4)
            p.drawLine(3,15,37,15)
            p.drawLine(15,15,15,34)
        elif index == 3:
            p.drawEllipse(4,4,32,32)
            p.drawLine(20,10,20,20)
            p.drawLine(20,20,28,25)
        else:
            p.drawRoundedRect(7,3,26,34,4,4)
            for y in (12,20,28):
                p.drawLine(14,y,26,y)
    return QIcon(tile)
