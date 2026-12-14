"""Small native interactions for the desktop workbench."""
from math import exp, pi, sin
from PySide6.QtCore import Qt, QTimer, QVariantAnimation, QEasingCurve, QRectF, QPointF, QEvent, QObject, QTextBoundaryFinder
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QWidget, QLabel, QPushButton, QCheckBox,
                               QComboBox, QSpinBox, QLineEdit, QStackedWidget, QGraphicsOpacityEffect, QMessageBox)


def reduced():
    return bool(QApplication.instance().property('reduceMotion'))


def keyboard():
    return bool(QApplication.instance().property('keyboardAction'))


def ease_out():
    curve = QEasingCurve(QEasingCurve.BezierSpline)
    curve.addCubicBezierSegment(QPointF(.23, 1), QPointF(.32, 1), QPointF(1, 1))
    return curve


def tween(owner, duration, frame):
    anim = QVariantAnimation(owner)
    anim.setDuration(duration)
    anim.setEasingCurve(ease_out())
    anim.valueChanged.connect(frame)
    return anim


def move_to(anim, start, end):
    anim.stop()
    anim.setStartValue(float(start))
    anim.setEndValue(float(end))
    anim.start()
    if reduced() or keyboard():
        anim.setCurrentTime(anim.duration())


class MotionButton(QPushButton):
    def __init__(self, title):
        super().__init__(title)
        self.tint = 0.
        self.feedback = tween(self, 150, self.paint_tint)
        self.pressed.connect(lambda: self.target(.18))
        self.released.connect(lambda: self.target(.09 if self.underMouse() else 0))

    def paint_tint(self, amount):
        self.tint = amount
        self.update()

    def target(self, amount):
        move_to(self.feedback, self.tint, amount)

    def enterEvent(self, event):
        super().enterEvent(event)
        if not self.isDown() and not keyboard() and self.underMouse():
            self.target(.09)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.target(0)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.tint and self.isEnabled():
            with QPainter(self) as p:
                p.setRenderHint(QPainter.Antialiasing)
                p.setOpacity(self.tint)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor('#f6dfcf' if self.window().property('dark') else '#954326'))
                p.drawRoundedRect(self.rect(), 8, 8)


class Pages(QStackedWidget):
    def __init__(self):
        super().__init__()
        self.cover = QLabel(self)
        self.cover.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.cover.hide()
        self.fade = QGraphicsOpacityEffect(self.cover)
        self.cover.setGraphicsEffect(self.fade)
        self.transition = tween(self, 240, self.fade.setOpacity)
        self.transition.finished.connect(self.clear_cover)

    def sizeHint(self):
        page = self.currentWidget()
        return page.sizeHint() if page is not None else super().sizeHint()

    def minimumSizeHint(self):
        # Settings can be taller than the dashboard. Only size the visible page.
        page = self.currentWidget()
        return page.minimumSizeHint() if page is not None else super().minimumSizeHint()

    def clear_cover(self):
        self.transition.stop()
        self.cover.hide()
        self.cover.clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.cover.isVisible() and event.oldSize().width() != event.size().width():
            self.clear_cover()

    def switch(self, index):
        # A neutral veil avoids drawing two sets of text over each other.
        changed = index != self.currentIndex()
        self.setCurrentIndex(index)
        self.updateGeometry()
        if not changed:
            return
        if keyboard() or reduced() or not self.isVisible():
            self.clear_cover()
            return
        color = self.window().palette().window().color().name()
        self.cover.setStyleSheet(f'background-color:{color}; border:none')
        self.cover.setGeometry(self.rect())
        self.cover.raise_()
        opacity = self.fade.opacity() if self.cover.isVisible() else .48
        self.cover.show()
        move_to(self.transition, opacity, 0)


class Activity(QWidget):
    # Three strokes interpolate between silhouettes. Only active work keeps a clock.
    shapes = {'idle': (3, 3, 3), 'thinking': (5, 9, 5), 'running': (8, 16, 11),
              'waiting': (12, 3, 12), 'finished': (4, 8, 15), 'error': (4, 17, 4)}
    colors = {'finished': '#56896d', 'error': '#c45140', 'waiting': '#bf9148', 'idle': '#969188'}

    def __init__(self):
        super().__init__()
        self.setFixedSize(26, 26)
        self.state = 'idle'
        self.bars = self.shapes[self.state]
        self.blend = tween(self, 200, self.interpolate)
        self.breath = QVariantAnimation(self)
        self.breath.setDuration(1800)
        self.breath.setLoopCount(-1)
        self.breath.setStartValue(0.)
        self.breath.setEndValue(2*pi)
        self.breath.valueChanged.connect(self.pulse)
        self.blend.finished.connect(self.sync)

    def change(self, state):
        if state == self.state:
            return
        self.breath.stop()
        self.origin = self.bars
        self.state = state
        self.update()
        move_to(self.blend, 0, 1)

    def interpolate(self, t):
        self.bars = tuple(a+(b-a)*t for a,b in zip(self.origin, self.shapes[self.state]))
        self.update()

    def pulse(self, phase):
        shift = .95 if self.state == 'running' else .35
        self.bars = tuple(h*(1+.28*sin(phase-i*shift)) for i,h in enumerate(self.shapes[self.state]))
        self.update()

    def sync(self):
        self.breath.stop()
        if reduced():
            self.blend.stop()
        if self.blend.state() != QVariantAnimation.Running:
            self.bars = self.shapes[self.state]
            self.update()
            if self.isVisible() and not reduced() and self.state in ('thinking','running','waiting'):
                self.breath.start()

    def showEvent(self, event):
        self.sync()

    def hideEvent(self, event):
        self.breath.stop()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(self.colors.get(self.state, '#cc785c')), 3.5, Qt.SolidLine, Qt.RoundCap))
            for i,h in enumerate(self.bars):
                x = 6+i*7
                p.drawLine(QPointF(x, 14.5-h/2), QPointF(x, 11.5+h/2))


class Halo(QWidget):
    def __init__(self, field):
        super().__init__(field.parentWidget())
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.strength = 0.
        self.fade = tween(self, 150, self.frame)

    def frame(self, value):
        self.strength = value
        self.update()
        if not value:
            self.hide()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setOpacity(self.strength)
            for inset, alpha in ((1, 22), (2, 36), (3, 55), (4, 85)):
                p.setPen(QPen(QColor(135,134,127,alpha) if self.window().property('paper') else QColor(74,157,154,alpha),1))
                p.drawRoundedRect(QRectF(self.rect()).adjusted(inset,inset,-inset,-inset),16-inset,16-inset)


class FocusRing(QObject):
    def eventFilter(self, field, event):
        if event.type() in (QEvent.KeyPress, QEvent.Shortcut, QEvent.MouseButtonPress, QEvent.MouseMove):
            QApplication.instance().setProperty('keyboardAction', event.type() in (QEvent.KeyPress, QEvent.Shortcut))
        if event.type() == QEvent.Show and isinstance(field, QMessageBox) and field.parentWidget() == self.parent():
            popup_fade(field, 220)
        if isinstance(field,(QLineEdit,QSpinBox,QComboBox)) and not isinstance(field.parent(),QSpinBox):
            halo = getattr(field,'_halo',None)
            if event.type() == QEvent.FocusIn and field.window() == self.parent():
                if halo is None:
                    field._halo = halo = Halo(field)
                halo.setGeometry(field.geometry().adjusted(-4,-4,4,4))
                move_to(halo.fade, halo.strength, 1)
                halo.show()
                halo.raise_()
            elif halo is not None:
                if event.type() in (QEvent.FocusOut,QEvent.Hide):
                    move_to(halo.fade, halo.strength, 0)
                elif event.type() in (QEvent.Move,QEvent.Resize):
                    halo.setGeometry(field.geometry().adjusted(-4,-4,4,4))
        return False


class SlideGrip(QWidget):
    def __init__(self, host):
        super().__init__(host.centralWidget())
        self.host = host
        self.setCursor(Qt.SplitHCursor)
        self.setToolTip('拖动调整侧栏，松开后吸附')
        self.dragging = False
        self.drawer = tween(self, 240, lambda x: self.host.sidebar.move(round(x), 0))
        curve = QEasingCurve(QEasingCurve.BezierSpline)
        curve.addCubicBezierSegment(QPointF(.32, .72), QPointF(0, 1), QPointF(1, 1))
        self.drawer.setEasingCurve(curve)
        self.snap = QVariantAnimation(self)
        self.snap.setDuration(240)
        self.snap.valueChanged.connect(self.frame)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.snap.stop()
            self.dragging = True

    def mouseMoveEvent(self, event):
        if self.dragging:
            x = self.host.mapFromGlobal(event.globalPosition().toPoint()).x()
            self.host.set_rail(max(64,min(240,x)))

    def mouseReleaseEvent(self, event):
        if not self.dragging:
            return
        self.dragging = False
        self.settle(self.host.sidebar.width() < 152)

    def open_drawer(self):
        move_to(self.drawer, -self.host.sidebar.width(), 0)

    def settle(self, compact):
        self.snap.stop()
        self.origin = self.host.sidebar.width()
        self.host.forced_rail = compact
        self.target = 64 if self.host.forced_rail else 240
        if reduced() or keyboard():
            self.host.reflow()
            return
        self.snap.setStartValue(0.)
        self.snap.setEndValue(.24)
        self.snap.start()

    def frame(self, t):
        # Unit mass, k=1200 and c=80. The two real roots are -20 and -60.
        ratio = 1.5*exp(-20*t)-.5*exp(-60*t)
        size = self.target if t >= .24 else round(self.target+(self.origin-self.target)*ratio)
        self.host.set_rail(size)
        if t >= .24:
            self.host.reflow()


class Reveal(QWidget):
    def __init__(self):
        super().__init__()
        self.setMaximumHeight(0)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(240)
        self.animation.setEasingCurve(ease_out())
        self.animation.valueChanged.connect(self.setMaximumHeight)
        self.animation.finished.connect(self.finish)

    def display(self, show):
        if getattr(self, "expanded", None) == show:
            return
        self.animation.stop()
        self.expanded = show
        if not self.isVisible() or reduced() or keyboard():
            self.finish()
            return
        self.animation.setStartValue(self.height())
        self.animation.setEndValue(self.layout().sizeHint().height() if show else 0)
        self.animation.start()

    def finish(self):
        self.setMaximumHeight(16777215 if self.expanded else 0)
        self.setEnabled(self.expanded)


class InkLine(QWidget):
    """Paint a Gaussian-weighted glyph at a fixed advance, without moving the text baseline."""
    def __init__(self):
        super().__init__()
        self.setFixedHeight(32)
        self.glyphs = []
        self.time = 0
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0)
        self.animation.valueChanged.connect(self.frame)

    def show_message(self, message):
        self.animation.stop()
        self.glyphs.clear()
        metrics = self.fontMetrics()
        text = metrics.elidedText(message.replace('\n',' '),Qt.ElideRight,max(0,self.width()-8))
        self.setToolTip(message)
        finder = QTextBoundaryFinder(QTextBoundaryFinder.Grapheme,text)
        encoded = text.encode('utf-16-le')
        position, left = 0, 4
        while (end := finder.toNextBoundary()) != -1:
            glyph = encoded[2*position:2*end].decode('utf-16-le')
            position = end
            self.glyphs.append((left,glyph))
            left += metrics.horizontalAdvance(glyph)
        duration = len(self.glyphs)*22+115
        if reduced() or not self.isVisible():
            self.frame(duration)
        else:
            self.frame(0)
            self.animation.setEndValue(duration)
            self.animation.setDuration(duration)
            self.animation.start()

    def frame(self, time):
        self.time = time
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setPen(self.palette().windowText().color())
            y = (self.height()+self.fontMetrics().ascent()-self.fontMetrics().descent())/2
            for i,(x,glyph) in enumerate(self.glyphs):
                age = self.time-i*22
                if age < 0:
                    break
                if age >= 95:
                    p.drawText(QPointF(x,y),glyph)
                    continue
                radius = 2.5*(1-age/115)**2
                p.save()
                for dx,dy,weight in KERNEL:
                    p.setOpacity(weight)
                    p.drawText(QPointF(x+dx*radius,y+dy*radius),glyph)
                p.restore()


KERNEL = [(x,y,exp(-(x*x+y*y)/2)) for x in range(-2,3) for y in range(-2,3)]
TOTAL = sum(w for _,_,w in KERNEL)
KERNEL = [(x,y,w/TOTAL) for x,y,w in KERNEL]


class Check(QCheckBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        if self.isChecked():
            with QPainter(self) as p:
                p.setRenderHint(QPainter.Antialiasing)
                p.translate(8,self.height()/2)
                p.setPen(QPen(QColor('#faf8f5'),1.8,Qt.SolidLine,Qt.RoundCap))
                p.drawLine(-4,0,-1,3)
                p.drawLine(-1,3,4,-3)


class PrettyLabel(QLabel):
    def setText(self,text):
        # Keep the last two Chinese characters together without changing copied data.
        if len(text)>3 and not text.isascii() and text[-1] in '。！？':
            text = text[:-2]+'\u2060'+text[-2:]
        super().setText(text)


class CopyButton(MotionButton):
    def __init__(self, source):
        super().__init__('复制正文')
        self.source = source
        self.setFixedWidth(112)
        self.clicked.connect(self.copy_text)
        self.pulse = QVariantAnimation(self)
        self.pulse.setStartValue(.3)
        self.pulse.setEndValue(1.)
        self.pulse.setDuration(200)
        self.pulse.setEasingCurve(QEasingCurve.OutBack)
        self.pulse.valueChanged.connect(self.scale_tick)
        self.reset = QTimer(self)
        self.reset.setSingleShot(True)
        self.reset.timeout.connect(self.clear_tick)
        self.scale = 0.

    def copy_text(self):
        value = self.source()
        if not value:
            return
        QApplication.clipboard().setText(value)
        self.setText('   已复制')
        self.reset.start(2500)
        if reduced():
            self.scale_tick(1.)
        else:
            self.pulse.start()

    def clear_tick(self):
        self.pulse.stop()
        self.reset.stop()
        self.setText('复制正文')
        self.scale_tick(0.)

    def scale_tick(self, scale):
        self.scale = scale
        self.update()

    def paintEvent(self,event):
        super().paintEvent(event)
        if self.scale:
            with QPainter(self) as p:
                p.setRenderHint(QPainter.Antialiasing)
                p.translate(22,self.height()/2+self.fontMetrics().height()/8)
                p.scale(self.scale,self.scale)
                p.setPen(QPen(self.palette().windowText().color(),1.8,Qt.SolidLine,Qt.RoundCap))
                p.drawLine(-5,0,-2,3)
                p.drawLine(-2,3,5,-5)


def chevron(widget, y, direction):
    with QPainter(widget) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor('#87867f' if widget.window().property('paper') else '#6b8e8e'),1.5,Qt.SolidLine,Qt.RoundCap))
        p.translate(widget.width()-15, y)
        p.drawLine(-4,-direction*2,0,direction*2)
        p.drawLine(0,direction*2,4,-direction*2)


def popup_fade(window, duration):
    if not reduced() and not keyboard():
        if not hasattr(window, '_appearance'):
            window._appearance = tween(window, duration, window.setWindowOpacity)
        move_to(window._appearance, .72, 1)


class Choice(QComboBox):
    def showPopup(self):
        super().showPopup()
        popup_fade(self.view().window(), 180)


    def paintEvent(self,event):
        super().paintEvent(event)
        chevron(self, self.height()/2, 1)


class Number(QSpinBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        chevron(self, self.height()/2-6, -1)
        chevron(self, self.height()/2+6, 1)
