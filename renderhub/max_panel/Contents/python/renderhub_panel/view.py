"""The panel itself. It only shows what brain.py says and passes clicks on."""
import time

try:
    from PySide6 import QtCore, QtNetwork, QtWidgets        # 3ds Max 2025 and newer
except ImportError:
    from PySide2 import QtCore, QtNetwork, QtWidgets        # 3ds Max 2023 and 2024

import pymxs
import qtmax

from . import disk
from .brain import FORMATS, Brain, job_line
from .client import Client, PanelError, config
from .place import LOOK, Place, Title, load_fonts
from .scene import Scene

Qt = QtCore.Qt
EVENTS = ("filePostOpen", "systemPostNew", "systemPostReset", "filePostMerge", "nodeCreated", "nodePostDelete", "nodeRenamed", "nodeNameSet")
EVENT_ID = "renderHubPanel"
SHOWN_JOBS = 5
ROWS_IN_VIEW = 3                # of the renders under the button; the rest can be scrolled to
GOOD, BAD = "", "color: #ff9c8a;"
STYLE = """
QWidget { font-family: "Instrument Sans", "Segoe UI"; }
QWidget#page { background: #1b1d26; }
QWidget#page QLabel { color: #f3f1f0; background: transparent; }
QWidget#page QLabel#quiet { color: #b4b6c1; }
QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QLabel#section { font-size: 16px; }

QListWidget { background: transparent; border: none; border-top: 1px solid #3a3d4a; outline: 0; }
QListWidget::item { padding: 0 4px; border: none; border-bottom: 1px solid #3a3d4a; color: #f3f1f0; }
QListWidget::item:hover { background: #262935; }
QListWidget::item:selected { background: #2f3341; color: #ffffff; }
QListWidget::indicator { width: 14px; height: 14px; border: 1px solid #b4b6c1; border-radius: 3px; background: transparent; }
QListWidget::indicator:hover { border-color: #ffffff; background: #3a3d4a; }
QListWidget::indicator:checked { border-color: #ffffff; background: #ffffff; image: url("LOOK/tick.png"); }

QLineEdit, QSpinBox, QComboBox { background: transparent; color: #ffffff; border: none; border-bottom: 1px solid #6b6e7c; padding: 6px 2px;
    selection-background-color: #ffd7a1; selection-color: #1f2126; }
QLineEdit:hover, QSpinBox:hover, QComboBox:hover { border-bottom-color: #b4b6c1; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border-bottom: 2px solid #ffd7a1; padding-bottom: 5px; }
QComboBox::drop-down, QSpinBox::up-button, QSpinBox::down-button { border: none; background: transparent; width: 20px; }
QComboBox::down-arrow, QSpinBox::down-arrow { image: url("LOOK/down.png"); width: 10px; height: 6px; }
QSpinBox::up-arrow { image: url("LOOK/up.png"); width: 10px; height: 6px; }
QComboBox:disabled, QSpinBox:disabled { color: #858793; border-color: #3a3d4a; }
QComboBox QAbstractItemView { background: #f3f1f0; color: #1f2126; border: none; outline: 0; padding: 4px; selection-background-color: #1f2126; selection-color: #ffffff; }
QComboBox QAbstractItemView::item { min-height: 28px; padding-left: 7px; }
QComboBox { combobox-popup: 0; }

QPushButton { background: transparent; color: #ffffff; border: 1px solid #8f919d; border-radius: 14px; min-height: 16px; padding: 6px 14px; }
QPushButton:hover { background: #ffffff; color: #1f2126; border-color: #ffffff; }
QPushButton:pressed { background: #dcdad9; }
QPushButton:focus { border-color: #ffd7a1; }
QPushButton:disabled { color: #858793; border-color: #3a3d4a; background: transparent; }
QPushButton#left, QPushButton#right { color: #d6d7dd; border: 1px solid #6b6e7c; padding: 6px 4px; }
QPushButton#left { border-top-right-radius: 0; border-bottom-right-radius: 0; border-right: none; }
QPushButton#right { border-top-left-radius: 0; border-bottom-left-radius: 0; }
QPushButton#left:hover, QPushButton#right:hover { background: #2f3341; color: #ffffff; }
QPushButton#left:checked, QPushButton#right:checked { background: #ffffff; color: #1f2126; border-color: #ffffff; }
QPushButton#left:focus, QPushButton#right:focus { border-color: #ffd7a1; text-decoration: underline; }
QPushButton#left:disabled, QPushButton#right:disabled { color: #858793; background: transparent; }

QPushButton#go { background-color: #ffffff; text-align: left; color: #1f2126; border: none; border-radius: 21px; font-size: 16px; min-height: 20px; padding: 11px 20px; }
QPushButton#go:enabled { background-image: url("LOOK/arrow.png"); background-repeat: no-repeat; background-position: center right; background-origin: content; }
QPushButton#go:hover { background-color: #ffd7a1; padding-right: 16px; }
QPushButton#go:pressed { background-color: #eec38a; }
QPushButton#go:focus { border: 2px solid #ffd7a1; padding: 9px 18px; }
QPushButton#go:disabled { background-color: #2f3341; color: #a5a7b3; }

QPushButton#link { background: transparent; border: none; color: #ffd7a1; padding: 3px 0; }
QPushButton#link:hover, QPushButton#link:focus { color: #ffffff; text-decoration: underline; }
QFrame#ask { background: #2b2a31; border: 1px solid #a48c6d; border-radius: 12px; }
QFrame#line { background: #3a3d4a; border: none; }
QProgressBar { background: #3a3d4a; border: none; max-height: 3px; min-height: 3px; }
QProgressBar::chunk { background: #ffd7a1; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 0; border: none; }
QScrollBar::handle:vertical { background: #4b4f5e; border-radius: 3px; min-height: 28px; margin: 2px; }
QScrollBar::handle:vertical:hover { background: #6b6e7c; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
""".replace("LOOK", LOOK)


class Sender(QtCore.QObject):
    """Client.send without making 3ds Max wait for the network."""

    def __init__(self, client, parent):
        super().__init__(parent)
        self.client = client
        self.net = QtNetwork.QNetworkAccessManager(self)
        self.net.setProxy(QtNetwork.QNetworkProxy(QtNetwork.QNetworkProxy.NoProxy))      # office network only

    def send(self, action, data, ok, bad):
        url, headers, body, nonce = self.client.pack(action, data)
        request = QtNetwork.QNetworkRequest(QtCore.QUrl(url))
        for k, v in headers.items():
            request.setRawHeader(QtCore.QByteArray(k.encode()), QtCore.QByteArray(v.encode()))
        request.setTransferTimeout(15000)
        reply = self.net.post(request, QtCore.QByteArray(body))

        def finished():
            status = reply.attribute(QtNetwork.QNetworkRequest.HttpStatusCodeAttribute)
            answer = bytes(reply.readAll())
            sign = next((bytes(v).decode("ascii", "replace") for k, v in reply.rawHeaderPairs() if bytes(k).lower() == b"x-hub-sign"), "")
            reply.deleteLater()
            try:
                good = self.client.unpack(status, sign, answer, nonce)
            except PanelError as e:
                return bad(str(e))
            ok(good)
        reply.finished.connect(finished)


def label(text="", name="", wrap=True):
    w = QtWidgets.QLabel(text)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    w.setTextFormat(Qt.PlainText)
    return w


class Line(QtWidgets.QLabel):
    """One line of text. It ends in … when there is no room, instead of making the panel wider."""

    def __init__(self, name=""):
        super().__init__()
        self.full = ""
        self.setObjectName(name)
        self.setTextFormat(Qt.PlainText)
        self.setMinimumWidth(1)

    def say(self, text):
        self.full = text
        self.setToolTip(text)
        self.fit()

    def fit(self):
        self.setText(self.fontMetrics().elidedText(self.full, Qt.ElideRight, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


def button(text, name="", clicked=None, checkable=False):
    w = QtWidgets.QPushButton(text)
    w.setObjectName(name)
    w.setCheckable(checkable)
    w.setAutoDefault(False)
    if clicked:
        w.clicked.connect(lambda *_: clicked())
    return w


def row(*widgets, **opts):
    box = QtWidgets.QHBoxLayout()
    box.setSpacing(opts.get("spacing", 6))
    for w in widgets:
        box.addWidget(w, 1 if w in opts.get("wide", ()) else 0)
    return box


class JobRow(QtWidgets.QWidget):
    """One render that was sent from here."""

    def __init__(self, brain, job):
        super().__init__()
        self.brain, self.id, self.folder = brain, job["id"], job["folder"]
        self.name, self.text, self.bar = Line(), label("", "quiet"), QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.stop = button("Stop", "link", lambda: brain.stop(self.id))
        self.clear = button("Clear", "link", lambda: brain.forget(self.id))
        self.open = button("Open folder", "link", lambda: disk.open_folder(self.folder))
        box = QtWidgets.QVBoxLayout(self)
        box.setContentsMargins(0, 7, 0, 7)
        box.setSpacing(4)
        box.addLayout(row(self.name, self.open, self.stop, self.clear, wide=(self.name,), spacing=12))
        box.addWidget(self.bar)
        box.addWidget(self.text)

    def show_job(self, j):
        state, text, share = job_line(j)
        self.name.say(j["name"])
        self.text.setText(text)
        self.text.setStyleSheet(BAD if state == "failed" else GOOD)
        self.bar.setValue(int(share * 1000))
        live = state in ("running", "waiting", "paused")
        self.stop.setVisible(live)
        self.clear.setVisible(not live)
        self.open.setVisible(j["done"] > 0)


class Panel(QtWidgets.QDockWidget):
    def __init__(self, parent):
        super().__init__("Render Hub", parent)
        self.setObjectName("RenderHubPanel")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.rows, self.looked, self.ticking = {}, 0, False
        self.brain = Brain(Scene(pymxs.runtime), disk, self.not_connected)
        self.build()
        self.brain.changed = self.draw
        self.late = QtCore.QTimer(self)             # many scene events in a row lead to one look at the scene
        self.late.setSingleShot(True)
        self.late.setInterval(400)
        self.late.timeout.connect(self.look)
        self.clock = QtCore.QTimer(self)
        self.clock.setSingleShot(True)
        self.clock.timeout.connect(self.tick)
        self.listen()
        self.connect_hub()
        self.look()
        self.tick()

    # -- building it ----------------------------------------------------------
    def build(self):
        """From top to bottom: the scene, what to render (this part scrolls), the Render button, and the renders sent from here."""
        load_fonts()
        b, page = self.brain, QtWidgets.QWidget()
        page.setObjectName("page")
        page.setStyleSheet(STYLE)
        whole = QtWidgets.QVBoxLayout(page)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        self.head = Place()
        box = QtWidgets.QVBoxLayout(self.head)
        box.setContentsMargins(14, 12, 14, 3)
        box.setSpacing(0)
        self.scene_name, self.hub = Title(), label("", "quiet")
        self.hub.setAttribute(Qt.WA_TransparentForMouseEvents)      # so the water under it can be touched
        box.addWidget(self.scene_name)
        box.addStretch(1)
        box.addWidget(self.hub)
        whole.addWidget(self.head)

        self.form = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(self.form)
        box.setContentsMargins(14, 12, 14, 4)
        box.setSpacing(8)
        self.all = button("All", "link", lambda: b.tick_all(True, self.visible()))
        self.none = button("None", "link", lambda: b.tick_all(False, self.visible()))
        self.count = Line("section")
        box.addLayout(row(self.count, self.all, self.none, wide=(self.count,), spacing=12))
        self.find = QtWidgets.QLineEdit()
        self.find.setPlaceholderText("Find a camera")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(lambda *_: self.filter())
        box.addWidget(self.find)
        self.list = QtWidgets.QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setToolTip("Click a name to look through that camera. Tick it to render it.")
        self.list.itemChanged.connect(self.item_ticked)
        self.list.itemClicked.connect(self.item_clicked)
        box.addWidget(self.list, 1)
        box.addSpacing(2)

        self.still, self.animation = button("Still", "left", checkable=True), button("Animation", "right", checkable=True)
        self.scene_way, self.vantage_way = button("V-Ray", "left", checkable=True), button("Vantage", "right", checkable=True)
        self.groups = []
        for pair, act in (((self.still, self.animation), self.choose_kind), ((self.scene_way, self.vantage_way), self.choose_program)):
            group = QtWidgets.QButtonGroup(self)
            group.setExclusive(True)
            for w in pair:
                group.addButton(w)
                w.setMinimumWidth(1)
                w.clicked.connect(lambda *_, w=w, act=act: act(w))
            self.groups.append(group)
            box.addLayout(row(*pair, wide=pair, spacing=0))
        self.frames = QtWidgets.QLineEdit()
        self.frames.textEdited.connect(lambda t: setattr(b, "frames", t.strip()))
        self.frames.setToolTip("Leave this empty for the frames of the scene. Several ranges are fine: 0-99, 150, 200-299")
        box.addWidget(self.frames)

        self.output = QtWidgets.QLineEdit()
        self.output.setPlaceholderText("Output folder")
        self.output.textEdited.connect(lambda t: setattr(b, "output", t.strip()))
        box.addLayout(row(self.output, button("Browse", clicked=self.browse), wide=(self.output,)))

        self.more = button("More options", "link", self.show_more, checkable=True)
        box.addWidget(self.more, 0, Qt.AlignLeft)
        self.extra = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(self.extra)
        form.setContentsMargins(0, 0, 0, 6)
        self.width_box, self.height_box = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for w in (self.width_box, self.height_box):
            w.setRange(0, 32768)
            w.setSpecialValueText("Scene")
            w.setMinimumWidth(1)
            w.valueChanged.connect(lambda *_: self.sizes())
        form.addRow(label("Size", "", False), row(self.width_box, label("×", "", False), self.height_box, wide=(self.width_box, self.height_box)))
        self.format = self.combo(form, "Format", [(f.upper(), f) for f in FORMATS], "format")
        self.priority = self.combo(form, "Priority", [("High", 90), ("Normal", 50), ("Low", 10)], "priority")
        self.share = self.combo(form, "One camera", [("All PCs together, if set up", "auto"), ("On one PC", "one")], "share")
        self.processor = self.combo(form, "Too big for a card", [("Decide by the PC check", None), ("Use processor and RAM", True), ("Leave those PCs out", False)], "processor")
        self.extra.setVisible(False)
        box.addWidget(self.extra)
        self.top = self.scroller(self.form)
        whole.addWidget(self.top, 1)

        self.foot = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(self.foot)
        box.setContentsMargins(14, 8, 14, 14)
        box.setSpacing(8)
        self.who, self.go, self.message = label("", "quiet"), button("Render", "go", self.render_all), label("")
        box.addWidget(self.who)
        box.addWidget(self.go)
        box.addWidget(self.message)
        self.ask = QtWidgets.QFrame()
        self.ask.setObjectName("ask")
        ask = QtWidgets.QVBoxLayout(self.ask)
        ask.setContentsMargins(11, 10, 11, 11)
        ask.setSpacing(10)
        self.question = label("")
        ask.addWidget(self.question)
        ask.addLayout(row(button("Render anyway", clicked=lambda: b.render(anyway=True)), button("Go back", clicked=self.go_back)))
        box.addWidget(self.ask)
        whole.addWidget(self.foot)

        inner = QtWidgets.QWidget()
        self.jobs = QtWidgets.QVBoxLayout(inner)
        self.jobs.setContentsMargins(14, 5, 14, 5)
        self.jobs.setSpacing(0)
        self.line, self.sent = QtWidgets.QFrame(), self.scroller(inner)
        self.line.setObjectName("line")
        self.line.setFixedHeight(1)
        whole.addWidget(self.line)
        whole.addWidget(self.sent)
        whole.addStretch(0)
        self.setWidget(page)
        self.setMinimumWidth(300)

    @staticmethod
    def scroller(widget):
        w = QtWidgets.QScrollArea()
        w.setWidgetResizable(True)
        w.setFrameShape(QtWidgets.QFrame.NoFrame)
        w.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        w.setWidget(widget)
        left, top, right, bottom = [getattr(widget.layout().contentsMargins(), side)() for side in ("left", "top", "right", "bottom")]
        # the bar takes its 10 pixels from the margin, so everything stays in line with the Render button
        w.verticalScrollBar().rangeChanged.connect(lambda low, high: widget.layout().setContentsMargins(left, top, right - 10 if high else right, bottom))
        return w

    def show_more(self):
        self.extra.setVisible(self.more.isChecked())
        self.more.setText("Fewer options" if self.more.isChecked() else "More options")
        self.fit()

    def fit(self):
        """Shares out the height. The Render button follows right after the choices and always stays in view."""
        n = len([1 for i in range(self.list.count()) if not self.list.item(i).isHidden()])
        cams = max(n, 1) * self.row_height() + 8
        self.list.setMinimumHeight(min(cams, 4 * self.row_height() + 8))
        self.list.setMaximumHeight(cams)
        tall = self.form.sizeHint().height() + max(0, cams - self.list.sizeHint().height())
        self.top.setMaximumHeight(tall)
        self.top.setMinimumHeight(min(tall, 220))
        width, head = self.widget().width(), self.head.tall(self.widget().height())
        self.head.setFixedHeight(head)
        rows = sorted(w.heightForWidth(width - 28) for w in self.rows.values()) or [0]
        room = self.widget().height() - head - self.foot.heightForWidth(width) - min(tall, 330)
        self.line.setVisible(bool(self.rows))
        self.sent.setVisible(bool(self.rows))
        self.sent.setFixedHeight(max(rows[-1], min(sum(rows[-ROWS_IN_VIEW:]), room - 11)) + 10)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def row_height(self):
        return self.list.fontMetrics().height() + 12

    def showEvent(self, event):
        super().showEvent(event)
        self.fit()

    def combo(self, form, text, choices, key):
        w = QtWidgets.QComboBox()
        for title, _ in choices:
            w.addItem(title)
        w.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        w.setMinimumContentsLength(6)
        w.setItemDelegate(QtWidgets.QStyledItemDelegate(w))         # the usual one ignores the row height in STYLE
        w.choices = [value for _, value in choices]
        w.key = key
        w.activated.connect(lambda i, w=w: self.brain.options.__setitem__(w.key, w.choices[int(i)]) or self.draw())
        form.addRow(label(text, "", False), w)
        return w

    # -- showing what the brain knows ------------------------------------------
    def draw(self):
        b = self.brain
        cams, self.ticking = b.cameras(), True
        if [self.list.item(i).text() for i in range(self.list.count())] != cams:
            self.list.clear()
            for c in cams:
                item = QtWidgets.QListWidgetItem(c)
                item.setSizeHint(QtCore.QSize(1, self.row_height()))        # a narrow hint, so long names end in …
                item.setToolTip(c)
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                self.list.addItem(item)
            self.find.setVisible(len(cams) > 12)
            if len(cams) <= 12:
                self.find.clear()
            self.filter()
        ticked = set(b.ticked)
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setCheckState(Qt.Checked if item.text() in ticked else Qt.Unchecked)
        self.ticking = False
        self.scene_name.say(b.facts["name"] or "Render Hub")
        self.count.say("Cameras, %d of %d ticked" % (len(b.ticked), len(cams)) if cams else "This scene has no cameras yet")
        farm = b.farm
        self.hub.setText(b.offline or "Connecting to Render Hub…" if not farm else
                         "Renders on this PC" if farm["alone"] else ("%d PC online" if farm["pcs"] == 1 else "%%d of %d PCs online" % farm["pcs"]) % farm["online"])
        self.hub.setStyleSheet(BAD if b.offline else GOOD)
        self.still.setChecked(b.kind == "still")
        self.animation.setChecked(b.kind == "animation")
        self.scene_way.setText(b.renderer())
        why = b.vantage()
        self.vantage_way.setEnabled(not why)
        self.vantage_way.setToolTip(why or "Faster, and close to V-Ray. Compare one picture before you rely on it.")
        self.scene_way.setChecked(b.program != "vantage")
        self.vantage_way.setChecked(b.program == "vantage")
        self.frames.setVisible(b.kind == "animation")
        self.frames.setPlaceholderText("Frames %s, from the scene" % b.scene_frames())
        self.put(self.frames, b.frames)
        self.put(self.output, b.output)
        self.output.setToolTip(b.output)
        size = b.options["size"] or (0, 0)
        for w, v in ((self.width_box, size[0]), (self.height_box, size[1])):
            if not w.hasFocus() and w.value() != v:
                w.blockSignals(True)
                w.setValue(v)
                w.blockSignals(False)
        for w in (self.format, self.priority, self.share, self.processor):
            w.setCurrentIndex(w.choices.index(b.options[w.key]) if b.options[w.key] in w.choices else 0)
        self.processor.setEnabled(b.facts.get("renderer") == "vray_gpu")
        self.who.setText(b.sharing())
        self.go.setText(b.button())
        self.go.setEnabled(bool(b.ticked) and not b.busy and not b.questions)
        self.who.setVisible(bool(b.sharing()))
        self.message.setText(b.message)
        self.message.setStyleSheet(BAD if b.wrong else GOOD)
        self.message.setVisible(bool(b.message))
        self.question.setText("\n\n".join(b.questions))
        self.ask.setVisible(bool(b.questions))
        self.draw_jobs()
        self.fit()
        if b.working() and self.clock.remainingTime() > 4000:       # something was just sent, so look again soon. Qt's timers are up to 5% late
            self.clock.start(3000)
        if b.busy:                               # saving and exporting keep 3ds Max busy, so show the message before that starts
            QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ExcludeUserInputEvents)

    @staticmethod
    def put(edit, text):
        if edit.text() != text and not edit.hasFocus():
            edit.setText(text)

    def draw_jobs(self):
        jobs = self.brain.jobs[:SHOWN_JOBS]
        for jid in [j for j in self.rows if j not in [x["id"] for x in jobs]]:
            w = self.rows.pop(jid)
            self.jobs.removeWidget(w)
            w.setVisible(False)
            w.deleteLater()
        for n, j in enumerate(jobs):
            if j["id"] not in self.rows:
                self.rows[j["id"]] = JobRow(self.brain, j)
                self.jobs.insertWidget(n, self.rows[j["id"]])
            self.rows[j["id"]].show_job(j)

    # -- what the person does --------------------------------------------------
    def visible(self):
        return [self.list.item(i).text() for i in range(self.list.count()) if not self.list.item(i).isHidden()]

    def filter(self):
        text = self.find.text().lower()
        for i in range(self.list.count()):
            self.list.item(i).setHidden(text not in self.list.item(i).text().lower())
        self.fit()

    def item_ticked(self, item):
        if not self.ticking:
            self.just_ticked = item.text()
            self.head.drop((self.list_row(item) + .5) / self.list.count(), power=.7)
            self.brain.tick(item.text(), item.checkState() == Qt.Checked)

    def list_row(self, item):
        return next(i for i in range(self.list.count()) if self.list.item(i) is item)

    just_ticked = None

    def item_clicked(self, item):
        ticked, self.just_ticked = self.just_ticked, None
        if ticked != item.text() and not self.brain.busy:       # a click on the box only ticks
            self.brain.scene.look_through(item.text())

    def choose_kind(self, w):
        self.brain.kind = "still" if w is self.still else "animation"
        self.go_back()

    def choose_program(self, w):
        self.brain.program = "vantage" if w is self.vantage_way else "scene"
        self.go_back()

    def render_all(self):
        self.head.drop(power=1.6)
        self.brain.render()

    def sizes(self):
        w, h = self.width_box.value(), self.height_box.value()
        self.brain.options["size"] = [w, h] if w and h else None

    def browse(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Output folder", self.brain.output)
        if folder:
            self.brain.output = disk.full(folder.replace("/", "\\") if folder[1:2] == ":" or folder.startswith("//") else folder)
            self.output.setText(self.brain.output)
            self.go_back()

    def go_back(self):
        self.brain.questions, self.brain.message = [], ""
        self.draw()

    # -- staying up to date ------------------------------------------------------
    def not_connected(self, action, data, ok, bad):
        bad(self.why)

    def connect_hub(self):
        try:
            self.brain.send = Sender(Client(config()), self).send
        except PanelError as e:
            self.why = str(e)

    def look(self):
        if self.brain.busy:
            return self.late.start()
        self.looked = time.time()
        self.brain.refresh()

    def tick(self):
        """Asks the controller how things are going: often while something renders, seldom otherwise."""
        if self.brain.send == self.not_connected:
            self.connect_hub()
        if self.isVisible() and not self.brain.busy or not self.brain.farm:
            self.brain.status()
        self.clock.start(3000 if self.brain.working() else 10000 if self.brain.farm else 20000)

    def enterEvent(self, event):
        if time.time() - self.looked > 2:            # in case 3ds Max did not tell us about a change
            self.late.start()
        super().enterEvent(event)

    def listen(self):
        rt = pymxs.runtime
        self.heard = lambda: self.late.start()
        for event in EVENTS:
            try:
                rt.callbacks.addScript(rt.Name(event), self.heard, id=rt.Name(EVENT_ID))
            except Exception:                        # an event this version doesn't know; enterEvent covers it
                pass

    def closeEvent(self, event):
        global _panel
        self.clock.stop()
        self.late.stop()
        pymxs.runtime.callbacks.removeScripts(id=pymxs.runtime.Name(EVENT_ID))
        self.brain.changed = lambda: None
        _panel = None
        super().closeEvent(event)


_panel = None


def show():
    global _panel
    if _panel is None:
        _panel = Panel(qtmax.GetQMaxMainWindow())
        qtmax.DisableMaxAcceleratorsOnFocus(_panel, True)
        _panel.setFloating(True)
        _panel.resize(360, 700)
    _panel.show()
    _panel.raise_()
    return _panel
