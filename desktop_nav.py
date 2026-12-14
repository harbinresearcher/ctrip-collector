"""Native navigation with one continuous selection highlight."""
from PySide6.QtCore import Qt, QPointF, QRectF, QEasingCurve
from PySide6.QtGui import QColor, QPainter, QPen, QFont
from PySide6.QtWidgets import QAbstractButton, QWidget, QVBoxLayout

from desktop_effects import tween, move_to, keyboard, reduced
from desktop_theme import paint_symbol


ROW_HEIGHT = 42


def selection(window):
    if window.property('paper'):
        return QColor('#403c36' if window.property('dark') else '#e5e1d7')
    return QColor('#4a9d9a30')


class NavGroup(QWidget):
    def __init__(self, rows):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.setFixedHeight(rows * ROW_HEIGHT + (rows - 1) * layout.spacing())
        self.position = 0.
        self.amount = 1.
        self.slide = tween(self, 260, self.place)
        curve = QEasingCurve(QEasingCurve.BezierSpline)
        curve.addCubicBezierSegment(QPointF(.32, .72), QPointF(0, 1), QPointF(1, 1))
        self.slide.setEasingCurve(curve)
        self.fade = tween(self, 160, self.shade)

    def place(self, position):
        self.position = position
        self.update()

    def shade(self, value):
        self.amount = value
        self.update()

    def select(self, index):
        # Settings is anchored separately. Don't sweep across the empty rail.
        inside = index < self.layout().count()
        if inside:
            if not self.isVisible() or self.amount == 0 or reduced() or keyboard():
                self.slide.stop()
                self.place(float(index))
            else:
                origin = self.position
                self.slide.stop()
                self.slide.setDuration(215 + round(25 * abs(index - origin)))
                move_to(self.slide, origin, index)
        else:
            self.slide.stop()
        move_to(self.fade, self.amount, int(inside))

    def paintEvent(self, event):
        if not self.amount:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setOpacity(self.amount)
            p.setPen(Qt.NoPen)
            p.setBrush(selection(self.window()))
            y = self.position * (ROW_HEIGHT + self.layout().spacing())
            p.drawRoundedRect(QRectF(0, y, self.width(), ROW_HEIGHT), 11, 11)


class NavItem(QAbstractButton):
    def __init__(self, title, index):
        super().__init__()
        self.index = index
        self.setAccessibleName(title)
        self.setText(title)
        self.setCheckable(True)
        self.setFixedHeight(ROW_HEIGHT)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.hover = self.active = self.press = 0.
        self.rollover = tween(self, 180, lambda v: self.frame('hover', v))
        self.emphasis = tween(self, 190, lambda v: self.frame('active', v))
        self.touch = tween(self, 130, lambda v: self.frame('press', v))
        self.pressed.connect(lambda: move_to(self.touch, self.press, 1))
        self.released.connect(lambda: move_to(self.touch, self.press, 0))
        self.toggled.connect(lambda on: move_to(self.emphasis, self.active, int(on)))

    def frame(self, key, value):
        setattr(self, key, value)
        self.update()

    def compact(self, on):
        self.setText('' if on else self.accessibleName())
        self.setToolTip(self.accessibleName() if on else '')

    def enterEvent(self, event):
        move_to(self.rollover, self.hover, 1)

    def leaveEvent(self, event):
        move_to(self.rollover, self.hover, 0)

    def paintEvent(self, event):
        dark = self.window().property('dark')
        paper = self.window().property('paper')
        accent = QColor(('#ebac8c' if dark else '#ad5133') if paper else ('#89ceca' if dark else '#347c78'))
        ink = QColor('#eeeae2' if dark else '#302e2a')
        box = QRectF(self.rect())
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(selection(self.window()))
            p.setOpacity(self.active if self.index == 5 else 0)
            p.drawRoundedRect(box, 11, 11)
            p.setBrush(ink)
            p.setOpacity((.08 if dark else .048) * self.hover * (1-self.active) + .05*self.press)
            p.drawRoundedRect(box, 11, 11)
            if self.hasFocus() and keyboard():
                p.setOpacity(.58)
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(accent, 1.4))
                p.drawRoundedRect(box.adjusted(1, 1, -1, -1), 10, 10)
            p.save()
            p.translate(23 if self.text() else box.center().x(), box.center().y())
            scale = .5 if reduced() else .5 + .016*self.hover - .026*self.press
            p.scale(scale, scale)
            p.translate(-20, -20)
            p.setBrush(Qt.NoBrush)
            mix = self.active
            color = QColor.fromRgbF(*(a+(b-a)*mix for a,b in zip(ink.getRgbF()[:3], accent.getRgbF()[:3])))
            p.setOpacity(.72 + .28*max(self.active, self.hover))
            p.setPen(QPen(color, 3 + .45*mix, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            paint_symbol(p, self.index)
            p.restore()
            if self.text():
                font = QFont(self.font())
                font.setFamilies(['Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI'])
                font.setStyleStrategy(QFont.PreferAntialias)
                font.setPixelSize(15)
                font.setWeight(QFont.Weight(420 if dark else 460))
                p.setFont(font)
                p.setPen(ink)
                p.setOpacity(.84 + .16*max(self.active, self.hover))
                p.drawText(box.adjusted(45, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text())
