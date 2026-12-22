"""A tiny Qt that keeps the state of widgets but draws nothing. A method that is missing here stops the test, so a typing
mistake in view.py is found. It can't show whether the real panel looks right: test_panel_qt.py does that where PySide6 is installed."""
import types
import urllib.error
import urllib.request

waiting = []           # network answers and timers that are due


class Signal:
    def __init__(self): self.slots = []
    def connect(self, f): self.slots.append(f)

    def emit(self, *a):
        for f in list(self.slots):
            f(*a)


class Object:
    def __init__(self, *a): self._blocked = False
    def setObjectName(self, n): self.name = n
    def blockSignals(self, on): self._blocked = on
    def deleteLater(self): self.deleted = True


class Widget(Object):
    def __init__(self, *a):
        super().__init__()
        self._shown, self._enabled, self._focus = True, True, False

    def setStyleSheet(self, s): assert s.count("{") == s.count("}")
    def setVisible(self, on): self._shown = bool(on)
    def isVisible(self): return self._shown
    def showEvent(self, e): pass
    def resizeEvent(self, e): pass

    def show(self):
        self._shown = True
        self.showEvent(None)
    def raise_(self): pass
    def resize(self, w, h): self.resizeEvent(None)
    def setEnabled(self, on): self._enabled = bool(on)
    def isEnabled(self): return self._enabled
    def hasFocus(self): return self._focus
    def setToolTip(self, t): self.tip = t
    def setMinimumWidth(self, n): pass
    def setMinimumHeight(self, n): pass
    def setMaximumHeight(self, n): pass
    def setFixedHeight(self, n): pass
    def setMouseTracking(self, on): pass
    def update(self): pass
    def width(self): return 360
    def height(self): return 700
    def heightForWidth(self, w): return 40
    def sizeHint(self): return names(height=lambda: 40)
    def fontMetrics(self): return names(height=lambda: 14, elidedText=lambda text, mode, width: text)
    def layout(self): return self._layout
    def setAttribute(self, a): pass
    def enterEvent(self, e): pass
    def closeEvent(self, e): pass


class Label(Widget):
    def __init__(self, text=""):
        super().__init__()
        self._text = text

    def setText(self, t):
        assert isinstance(t, str), t
        self._text = t

    def text(self): return self._text
    def setWordWrap(self, on): pass
    def setTextFormat(self, f): pass


class Button(Label):
    def __init__(self, text=""):
        super().__init__(text)
        self.clicked, self._checked, self._checkable = Signal(), False, False

    def setCheckable(self, on): self._checkable = on
    def setAutoDefault(self, on): pass
    def setChecked(self, on): self._checked = bool(on)
    def isChecked(self): return self._checked

    def click(self):
        assert self._enabled and self._shown, "can't click " + self._text
        if self._checkable:
            self._checked = not self._checked
        self.clicked.emit(self._checked)


class LineEdit(Label):
    def __init__(self, text=""):
        super().__init__(text)
        self.textChanged, self.textEdited = Signal(), Signal()

    def setText(self, t):
        super().setText(t)
        self.textChanged.emit(t)

    def type(self, t):
        self.setText(t)
        self.textEdited.emit(t)

    def clear(self): self.setText("")
    def setPlaceholderText(self, t): self.hint = t
    def setClearButtonEnabled(self, on): pass


class ListItem:
    def __init__(self, text): self._text, self._state, self._hidden, self.list = text, 0, False, None
    def text(self): return self._text
    def setFlags(self, f): pass
    def checkState(self): return self._state
    def setHidden(self, on): self._hidden = on
    def isHidden(self): return self._hidden
    def setSizeHint(self, s): pass
    def setToolTip(self, t): self.tip = t

    def setCheckState(self, s):
        if s != self._state:
            self._state = s
            self.list.itemChanged.emit(self)


class ListWidget(Widget):
    def __init__(self):
        super().__init__()
        self.items, self.itemChanged, self.itemClicked = [], Signal(), Signal()

    def setHorizontalScrollBarPolicy(self, p): pass
    def count(self): return len(self.items)
    def item(self, i): return self.items[i]
    def clear(self): self.items = []

    def addItem(self, i):
        i.list = self
        self.items.append(i)


class SpinBox(Widget):
    def __init__(self):
        super().__init__()
        self._value, self.valueChanged = 0, Signal()

    def setRange(self, a, b): self.low, self.high = a, b
    def setSpecialValueText(self, t): pass
    def value(self): return self._value

    def setValue(self, v):
        assert self.low <= v <= self.high
        self._value = v
        if not self._blocked:
            self.valueChanged.emit(v)


class ComboBox(Widget):
    AdjustToMinimumContentsLengthWithIcon = 2

    def __init__(self):
        super().__init__()
        self.texts, self.index, self.activated = [], 0, Signal()

    def addItem(self, t): self.texts.append(t)
    def setSizeAdjustPolicy(self, p): pass
    def setMinimumContentsLength(self, n): pass
    def setItemDelegate(self, d): pass
    def setCurrentIndex(self, i): self.index = i


class ProgressBar(Widget):
    def setRange(self, a, b): self.low, self.high = a, b
    def setTextVisible(self, on): pass
    def setValue(self, v): self.now = v


class ScrollArea(Widget):
    def __init__(self):
        super().__init__()
        self.bar = names(rangeChanged=Signal())

    def verticalScrollBar(self): return self.bar
    def widget(self): return self.inner
    def setWidgetResizable(self, on): pass
    def setFrameShape(self, s): pass
    def setHorizontalScrollBarPolicy(self, p): pass
    def setWidget(self, w): self.inner = w


class DockWidget(ScrollArea):
    def __init__(self, title, parent): super().__init__()
    def setFloating(self, on): pass


class Layout:
    def __init__(self, parent=None):
        self.widgets = []
        if parent:
            parent._layout = self

    def contentsMargins(self): return names(**{side: (lambda: 14) for side in ("left", "top", "right", "bottom")})
    def addStretch(self, n): pass
    def setSpacing(self, n): pass
    def setContentsMargins(self, *a): pass
    def addSpacing(self, n): pass
    def addWidget(self, w, stretch=0, align=None): self.widgets.append(w)
    def insertWidget(self, i, w): self.widgets.insert(i, w)
    def removeWidget(self, w): self.widgets.remove(w)
    def addLayout(self, l): self.widgets.append(l)
    def addRow(self, a, b): self.widgets += [a, b]


class ButtonGroup(Object):
    def setExclusive(self, on): pass
    def addButton(self, b): pass


class Timer(Object):
    def __init__(self, *a):
        super().__init__()
        self.timeout, self.active = Signal(), False

    def setSingleShot(self, on): pass
    def setInterval(self, n): pass
    def start(self, n=0): self.active, self.wait = True, n
    def remainingTime(self): return self.wait if self.active else -1
    def stop(self): self.active = False

    def fire(self):
        if self.active:
            self.active = False
            self.timeout.emit()


class Request:
    HttpStatusCodeAttribute = "status"

    def __init__(self, url): self.url, self.headers = url, {}
    def setRawHeader(self, k, v): self.headers[bytes(k).decode()] = bytes(v).decode()
    def setTransferTimeout(self, n): pass


class Reply(Object):
    def __init__(self, status, headers, body):
        super().__init__()
        self.finished, self.status, self.headers, self.body = Signal(), status, headers, body

    def attribute(self, a): return self.status
    def rawHeaderPairs(self): return [(k.encode(), v.encode()) for k, v in self.headers]
    def readAll(self): return self.body


class Network(Object):
    def setProxy(self, p): pass

    def post(self, request, body):
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    urllib.request.Request(request.url, bytes(body), request.headers), timeout=10) as r:
                reply = Reply(r.status, r.headers.items(), r.read())
        except urllib.error.HTTPError as e:
            reply = Reply(e.code, e.headers.items(), e.read())
        except OSError:
            reply = Reply(None, [], b"")
        waiting.append(reply)
        return reply


def answers():
    """Delivers what the network has sent, like Qt does between two clicks."""
    while waiting:
        waiting.pop(0).finished.emit()


class Application:
    @staticmethod
    def processEvents(flags): pass


def names(**k):
    return types.SimpleNamespace(**k)


QtCore = names(QObject=Object, QTimer=Timer, QByteArray=bytes, QUrl=str, QSize=lambda w, h: (w, h), QEventLoop=names(ExcludeUserInputEvents=1),
               Qt=names(WA_DeleteOnClose=1, PlainText=0, AlignLeft=1, ItemIsEnabled=1, ItemIsSelectable=2, ItemIsUserCheckable=4, Checked=2, Unchecked=0,
                        ScrollBarAlwaysOff=1, ElideRight=1, WA_TransparentForMouseEvents=51))
QtGui = names(QPixmap=str, QFontDatabase=names(addApplicationFont=lambda path: 0))
QtNetwork = names(QNetworkAccessManager=Network, QNetworkRequest=Request, QNetworkProxy=type("Proxy", (), {"NoProxy": 2, "__init__": lambda s, k: None}))
QtWidgets = names(QWidget=Widget, QLabel=Label, QPushButton=Button, QLineEdit=LineEdit, QListWidget=ListWidget, QListWidgetItem=ListItem, QSpinBox=SpinBox,
                  QComboBox=ComboBox, QStyledItemDelegate=Object, QProgressBar=ProgressBar, QScrollArea=ScrollArea, QDockWidget=DockWidget, QFrame=type("Frame", (Widget,), {"NoFrame": 0}),
                  QHBoxLayout=Layout, QVBoxLayout=Layout, QFormLayout=Layout, QButtonGroup=ButtonGroup, QApplication=Application, QFileDialog=names())
