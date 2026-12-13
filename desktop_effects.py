"""Small native interactions for the desktop workbench."""
from math import exp
from PySide6.QtCore import Qt, QTimer, QVariantAnimation, QEasingCurve, QRectF, QPointF, QEvent, QObject, QTextBoundaryFinder
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QWidget, QLabel, QPushButton, QCheckBox,
                               QComboBox, QSpinBox, QLineEdit)


def reduced():
    return bool(QApplication.instance().property('reduceMotion'))


class Halo(QWidget):
    def __init__(self, field):
        super().__init__(field.parentWidget())
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            for inset, alpha in ((1, 22), (2, 36), (3, 55), (4, 85)):
                p.setPen(QPen(QColor(135,134,127,alpha) if self.window().property('paper') else QColor(74,157,154,alpha),1))
                p.drawRoundedRect(QRectF(self.rect()).adjusted(inset,inset,-inset,-inset),16-inset,16-inset)


class FocusRing(QObject):
    def eventFilter(self, field, event):
        if isinstance(field,(QLineEdit,QSpinBox,QComboBox)) and not isinstance(field.parent(),QSpinBox):
            halo = getattr(field,'_halo',None)
            if event.type() == QEvent.FocusIn and field.window() == self.parent():
                if halo is None:
                    field._halo = halo = Halo(field)
                halo.setGeometry(field.geometry().adjusted(-4,-4,4,4))
                halo.show()
                halo.raise_()
            elif halo is not None:
                if event.type() in (QEvent.FocusOut,QEvent.Hide):
                    halo.hide()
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
        self.origin = self.host.sidebar.width()
        self.host.forced_rail = self.origin < 152
        self.target = 64 if self.host.forced_rail else 240
        if reduced():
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
        self.animation.setDuration(180)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.valueChanged.connect(self.setMaximumHeight)
        self.animation.finished.connect(self.finish)

    def display(self, show):
        self.animation.stop()
        self.expanded = show
        if not self.isVisible() or reduced():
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


class CopyButton(QPushButton):
    def __init__(self, source):
        super().__init__('复制正文')
        self.source = source
        self.setFixedWidth(112)
        self.clicked.connect(self.copy_text)
        self.pulse = QVariantAnimation(self)
        self.pulse.setStartValue(.3)
        self.pulse.setEndValue(1.)
        self.pulse.setDuration(320)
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


class Choice(QComboBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        chevron(self, self.height()/2, 1)


class Number(QSpinBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        chevron(self, self.height()/2-6, -1)
        chevron(self, self.height()/2+6, 1)
