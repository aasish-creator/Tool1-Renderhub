"""The top of the panel: the same place as on the dashboard, with the name of the scene on its wall. The water ripples when it is touched.
It is one picture. Something only moves for a moment after a touch, so it takes nothing away from 3ds Max."""
import os
import time

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    from PySide2 import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt
LOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "look").replace("\\", "/")
SANS, SERIF = "Instrument Sans", "Instrument Serif"
INK, DEEP = "#1f2126", "#1b1d26"
WIDE, HIGH, SHORE, NARROW = 1280, 550, 412, 360       # place.png: its size, its waterline, and how small it may get
WATER = 56                      # height of the water under the wall
LASTS = 1.7                     # seconds until a ring is gone
_fonts = []


def load_fonts():
    if not _fonts:
        _fonts.extend(QtGui.QFontDatabase.addApplicationFont(LOOK + "/" + f) for f in ("InstrumentSans-Regular.ttf", "InstrumentSerif-Italic.ttf"))


def voices(name):
    """The two halves of a name, "Tower," and "Entrance". The dashboard splits names the same way."""
    name = name.strip()
    comma, low = name.rfind(", "), name.rfind("_") + 1
    at = comma + 1 if comma > 0 else name.rfind(" ")
    if at <= 0 and 1 < low < len(name):
        at = low
    return (name[:at], name[at:].strip()) if at > 0 else (name, "")


class Title(QtWidgets.QLabel):
    """The name of the scene in two lines. A line ends in … when there is no room."""

    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setMinimumWidth(1)
        self.say("")

    def say(self, name):
        self.parts = voices(name)
        self.setText(name)
        self.setToolTip(name)
        self.setFixedHeight(61 if self.parts[1] else 33)
        self.update()

    def sizeHint(self):
        return QtCore.QSize(120, 33)

    minimumSizeHint = sizeHint

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setPen(QtGui.QColor(INK))
        for text, family, size, slanted, base in ((self.parts[0], SANS, 26, False, 25), (self.parts[1], SERIF, 30, True, 53)):
            font = QtGui.QFont(family)
            font.setPixelSize(size)
            font.setItalic(slanted)
            font.setLetterSpacing(QtGui.QFont.PercentageSpacing, 97)
            p.setFont(font)
            p.drawText(QtCore.QPointF(0, base), QtGui.QFontMetrics(font).elidedText(text, Qt.ElideRight, self.width() - 4))
        p.end()


class Place(QtWidgets.QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("head")
        self.setMouseTracking(True)
        self.picture, self.rings, self.last = QtGui.QPixmap(LOOK + "/place.png"), [], None
        self.clock = QtCore.QTimer(self)
        self.clock.setInterval(30)
        self.clock.timeout.connect(self.ripple)

    def tall(self, window):
        """How high the picture is in a window of that height."""
        return 84 + WATER + int(max(0, min(40, (window - 640) * .35)))

    def drop(self, x=None, y=None, power=1.0):
        """A drop falls into the water, at x from 0 to 1 when only that is known."""
        if self.isVisible():
            y = self.height() - WATER * .62 if y is None else y
            x = self.width() * (.64 if x is None else x) if x is None or x <= 1 else x
            self.rings = self.rings[-14:] + [(x, y, power, time.time())]
            self.clock.start()

    def ripple(self):
        self.rings = [r for r in self.rings if time.time() - r[3] < LASTS]
        if not self.rings:
            self.clock.stop()
        self.update()

    def touch(self, event, power):
        at = event.position() if hasattr(event, "position") else event.localPos()
        if at.y() < self.height() - WATER:
            self.last = None
        elif power == 1 or self.last is None or abs(at.x() - self.last) > 16:
            self.last = at.x()
            self.drop(max(at.x(), 1.01), at.y(), power)

    def mousePressEvent(self, event):
        self.touch(event, 1)

    def mouseMoveEvent(self, event):
        self.touch(event, .4)

    def paintEvent(self, event):
        p, w, h = QtGui.QPainter(self), self.width(), self.height()
        p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
        shore = h - WATER
        size = max(max(w, NARROW) / WIDE, shore / SHORE)
        p.fillRect(self.rect(), QtGui.QColor(DEEP))
        p.drawPixmap(QtCore.QRectF((w - WIDE * size) * .7, shore - SHORE * size, WIDE * size, HIGH * size), self.picture, QtCore.QRectF(self.picture.rect()))
        dusk, clear = QtGui.QLinearGradient(0, shore, 0, shore + 34), QtGui.QColor(DEEP)
        clear.setAlpha(0)
        dusk.setColorAt(0, clear)
        dusk.setColorAt(1, QtGui.QColor(DEEP))
        p.fillRect(QtCore.QRectF(0, shore, w, WATER + 4), dusk)
        p.setClipRect(QtCore.QRectF(0, shore + 1, w, WATER))
        for x, y, power, born in self.rings:
            t = min(1, (time.time() - born) / LASTS)
            for lag, strong in ((0, 190), (.16, 110), (.3, 60)):
                far = t - lag
                if far > 0:
                    colour = QtGui.QColor(255, 246, 234, int(strong * (1 - t) ** 1.6 * min(1, .35 + power)))
                    p.setPen(QtGui.QPen(colour, 1.5))
                    p.drawEllipse(QtCore.QPointF(x, y), 6 + 150 * power * far, 1.5 + 21 * power * far)
        p.end()
