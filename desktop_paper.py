"""Paper palette for the native desktop, adapted from the supplied design tokens."""
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

# Light values from tokens.json, checked against theme.css and variables.css.
COLORS = {
    "slate-dark": "#141413",
    "ivory-medium": "#f0eee6",
    "ivory-light": "#faf9f5",
    "cloud-medium": "#b0aea5",
    "cloud-dark": "#87867f",
    "stone": "#cccbc8",
    "slate-medium": "#3d3d3a",
    "oat-warm": "#e3dacc",
    "manilla": "#f5e3c7",
    "clay": "#d97757",
    "clay-deep": "#c6613f"
}
DARK = dict(COLORS, **{
    'slate-dark': '#e9e7df', 'ivory-medium': '#232321', 'ivory-light': '#2b2b28',
    'cloud-medium': '#777771', 'cloud-dark': '#afaea5', 'stone': '#44443f',
    'slate-medium': '#d1cfc6', 'oat-warm': '#3a3833', 'manilla': '#443c30',
})
SERIES = ('#3d3d3a', '#87867f', '#b0aea5', '#cccbc8')
DARK_SERIES = ('#e3dacc', '#b0aea5', '#87867f', '#696761')


def paper_style(dark):
    colors = DARK if dark else COLORS
    sheet = """
    QWidget {font-size:14px;font-weight:400;color:@slate-dark;selection-color:@ivory-light;selection-background-color:@slate-medium}
    QMainWindow,QWidget#canvas,QFrame#toolbar {background:@ivory-medium}
    QFrame#toolbar {border:none}
    QFrame#sidebar {background:@ivory-medium;border-right:1px solid @stone}
    QFrame#cream {background:@ivory-light;border-radius:24px}
    QFrame#cream[featured="true"] {background:@manilla}
    QLabel#heading {font-family:"Georgia","STSong","SimSun";font-size:20px;font-weight:600}
    QLabel#title {font-family:"Georgia","STSong","SimSun";font-size:44px;font-weight:400}
    QLabel#metric {font-family:"Georgia","STSong","SimSun";font-size:54px;font-weight:400}
    QLabel#hint {color:@slate-medium;font-size:12px;letter-spacing:-0.24px}
    QLabel#ink {color:@slate-medium}
    QPushButton {background:@ivory-light;border:none;border-bottom-left-radius:8px;border-bottom-right-radius:8px;padding:10px 16px;font-size:14px;font-weight:500}
    QPushButton:hover {background:@oat-warm}
    QPushButton:focus,QCheckBox:focus {border:1px solid @cloud-dark}
    QPushButton#toggle {padding:0;background:transparent}
    QPushButton#primary {background:@clay;color:#ffffff;font-size:15px;font-weight:500;padding:12px 24px;border-radius:8px}
    QPushButton#primary:hover {background:@clay-deep}
    QPushButton:disabled,QPushButton#primary:disabled {color:@cloud-dark;background:@ivory-medium}
    QLineEdit,QComboBox,QSpinBox,QPlainTextEdit#pageLabels {background:@ivory-light;border:1px solid @stone;border-radius:12px;padding:10px 16px}
    QLineEdit#search {padding:0 12px}
    QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QPlainTextEdit#pageLabels:focus {border-color:@cloud-medium}
    QComboBox::drop-down {border:0;width:26px}
    QSpinBox::up-button,QSpinBox::down-button {border:0;width:22px}
    QComboBox QAbstractItemView {background:@ivory-light;color:@slate-dark}
    QCheckBox {padding:4px 0;spacing:8px}
    QCheckBox::indicator {width:14px;height:14px;border-radius:4px;border:1px solid @cloud-medium;background:@ivory-light}
    QCheckBox::indicator:checked {background:#3d3d3a;border-color:@cloud-dark}
    QTableWidget,QPlainTextEdit,QScrollArea,QScrollArea>QWidget>QWidget,QSplitter {border:none;background:transparent}
    QPlainTextEdit#reader {font-family:"Georgia","STSong","SimSun";font-size:20px}
    QHeaderView::section {background:@ivory-medium;color:@slate-medium;padding:8px;border:none}
    QTableWidget {alternate-background-color:@ivory-medium;selection-background-color:@oat-warm;selection-color:@slate-dark}
    QTableWidget::item {padding:0 8px}
    QListWidget {background:@ivory-medium;border:none;border-radius:10px;padding:4px}
    QListWidget::item {padding:7px 5px;border-radius:6px}
    QListWidget::item:selected {background:@oat-warm;color:@slate-dark}
    QSplitter::handle {background:@stone}
    QScrollBar:horizontal {height:8px;background:transparent;margin:0 4px}
    QScrollBar::handle:horizontal {background:@stone;min-width:36px;border-radius:4px}
    QScrollBar::handle:horizontal:hover {background:@cloud-dark}
    QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {width:0;background:transparent;border:none}
    QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal,
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent}
    QScrollBar:vertical {width:6px;background:transparent}
    QScrollBar::handle:vertical {background:@stone;min-height:30px;border-radius:3px}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0}
    """
    for name in sorted(colors,key=len,reverse=True):
        sheet = sheet.replace('@'+name,colors[name])
    if dark:
        for weight in (400,500,600):
            sheet = sheet.replace(f'weight:{weight}',f'weight:{round(weight*.92)}')
    return sheet


class Specimen(QWidget):
    """A small pen-and-ink moth beside the leading metric."""
    def __init__(self):
        super().__init__()
        self.setFixedSize(86,70)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self,event):
        color = QColor('#e3dacc' if self.window().property('dark') else '#3d3d3a')
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.translate(43,35)
            p.rotate(-13)
            p.setPen(QPen(color,1.1))
            p.setBrush(color)
            p.drawEllipse(QRectF(-1.6,-12,3.2,30))
            p.drawEllipse(QPointF(0,-12),2.2,2.2)
            for side in (-1,1):
                p.save()
                p.scale(side,1)
                p.setBrush(Qt.NoBrush)
                wing = QPainterPath(QPointF(2,-6))
                wing.cubicTo(12,-19,29,-25,39,-23)
                wing.cubicTo(39,-13,34,-2,25,3)
                wing.cubicTo(30,10,24,24,15,23)
                wing.cubicTo(7,22,3,11,2,4)
                wing.closeSubpath()
                p.drawPath(wing)
                p.setPen(QPen(color,.65))
                for x,y in ((38,-22),(37,-18),(35,-12),(32,-7),(28,-2),(25,3),(26,9),(23,16),(18,21),(13,22),(8,18)):
                    line = QPainterPath(QPointF(2,-3))
                    line.quadTo(x*.68,y*.48-3,x,y)
                    p.drawPath(line)
                p.save()
                p.setClipPath(wing)
                p.setPen(QPen(color,.35))
                for i in range(50):
                    p.drawLine(QPointF(4+i*.8,-24),QPointF(-13+i*.8,26))
                p.restore()
                p.setPen(QPen(color,1))
                for x,y,r in ((25,-13,4),(16,12,5),(32,-18,1.4)):
                    p.drawEllipse(QPointF(x,y),r,r)
                    p.setBrush(color)
                    p.drawEllipse(QPointF(x,y),r*.55,r*.55)
                    p.setBrush(Qt.NoBrush)
                antenna = QPainterPath(QPointF(0,-12))
                antenna.quadTo(1,-20,9,-25)
                p.drawPath(antenna)
                p.drawEllipse(QPointF(9,-25),.9,.9)
                p.restore()
