"""Window controls painted in the same coordinate space as the workbench."""
from PySide6.QtCore import Qt, QRectF, QPointF, QEvent
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QFrame

from desktop_effects import tween, move_to, keyboard


class WindowAction(QAbstractButton):
    def __init__(self, action, caption, callback):
        super().__init__()
        self.action = action
        self.setAccessibleName(caption)
        self.setFixedSize(36, 32)
        self.setFocusPolicy(Qt.TabFocus)
        self.clicked.connect(callback)
        self.opacity = 0.
        self.animation = tween(self, 150, self.set_opacity)
        self.pressed.connect(lambda: move_to(self.animation, self.opacity, 1))
        self.released.connect(lambda: move_to(self.animation, self.opacity, .72 if self.underMouse() else 0))

    def set_opacity(self, value):
        self.opacity = value
        self.update()

    def enterEvent(self, event):
        move_to(self.animation, self.opacity, .72)

    def leaveEvent(self, event):
        move_to(self.animation, self.opacity, 0)

    def paintEvent(self, event):
        dark = self.window().property('dark')
        ink = QColor('#dedad2' if dark else '#534f48')
        close = self.action == 'close'
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor('#c86647') if close else ink)
            hover = max(self.opacity, .65 if self.hasFocus() and keyboard() else 0)
            p.setOpacity(hover * (.28 if close else .16))
            p.drawRoundedRect(QRectF(self.rect()), 9, 9)
            p.setOpacity(1)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(ink, 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.translate(18,16)
            if close:
                p.drawLine(-5,-5,5,5)
                p.drawLine(-5,5,5,-5)
            elif self.action == 'minimize':
                p.drawLine(-5,0,5,0)
            elif self.window().isMaximized():
                p.drawRoundedRect(QRectF(-5,-3,8,8),1.5,1.5)
                p.drawPolyline([QPointF(-3,-5.5), QPointF(5.5,-5.5), QPointF(5.5,3)])
            else:
                p.drawRoundedRect(QRectF(-5,-5,10,10),2,2)


class TitleBar(QFrame):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setObjectName('toolbar')
        self.setFixedHeight(56)
        self.minimize = WindowAction('minimize', '最小化', host.showMinimized)
        self.maximize = WindowAction('maximize', '最大化', self.toggle_size)
        self.close_button = WindowAction('close', '关闭', host.close)
        host.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.host and event.type() == QEvent.WindowStateChange:
            self.maximize.setAccessibleName('还原' if obj.isMaximized() else '最大化')
            self.maximize.update()
        return False

    def toggle_size(self):
        if self.host.isMaximized():
            self.host.showNormal()
        else:
            self.host.showMaximized()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.toggle_size()
        else:
            super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.host.windowHandle():
            self.host.windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)


def resize_hit(message, scale):
    # Windows sends screen coordinates in physical pixels, including negative monitors.
    import ctypes
    from ctypes import wintypes
    msg = wintypes.MSG.from_address(int(message))
    if msg.message != 0x0084:  # WM_NCHITTEST
        return None
    bounds = wintypes.RECT()
    if not ctypes.windll.user32.GetWindowRect(wintypes.HWND(msg.hWnd), ctypes.byref(bounds)):
        return None
    x = ctypes.c_short(msg.lParam & 0xffff).value
    y = ctypes.c_short((msg.lParam >> 16) & 0xffff).value
    edge = round(6 * scale)
    col = 0 if x < bounds.left + edge else 2 if x >= bounds.right - edge else 1
    row = 0 if y < bounds.top + edge else 2 if y >= bounds.bottom - edge else 1
    # HTTOPLEFT, HTTOP, HTTOPRIGHT / HTLEFT, client, HTRIGHT / bottom edge.
    return ((13, 12, 14), (10, None, 11), (16, 15, 17))[row][col]
