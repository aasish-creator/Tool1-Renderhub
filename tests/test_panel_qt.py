"""The panel with real Qt: does it look right, and does it react to a real mouse? Needs PySide6, which 3ds Max 2025 and newer contain.
Without it these tests are skipped.   python3 tests/test_panel_qt.py"""
import json
import os
import sys
import time
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")          # draws into memory, so no window appears
try:
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
except ImportError:
    QtCore = None
import fake_max
import test_panel

MANY = ["Camera%d" % n for n in range(1, 17)] + ["Pool from the sky lounge at sunset, seen through a very wide lens"]


@unittest.skipUnless(QtCore, "PySide6 is not installed")
class RealQt(test_panel.PanelCase):
    def start(self, cameras=("Entrance", "Pool", "Lobby")):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.app.setStyle("Fusion")
        self.said = []
        QtCore.qInstallMessageHandler(lambda kind, where, text: self.said.append(text) if kind != QtCore.QtMsgType.QtInfoMsg else None)
        self.addCleanup(QtCore.qInstallMessageHandler, None)
        self.rt.cameras = [fake_max.Node(c) for c in cameras]
        self.pcs("A")
        home = os.path.join(self.f.dir, "home")
        os.makedirs(os.path.join(home, "RenderHub"))
        with open(os.path.join(home, "RenderHub", "panel.json"), "w") as fh:
            json.dump({"controller": self.f.url, "key": self.f.server.hub.panel_key}, fh)
        os.environ["LOCALAPPDATA"] = home
        self.addCleanup(os.environ.pop, "LOCALAPPDATA")
        self.main = QtWidgets.QMainWindow()
        for name, items in (("pymxs", {"runtime": self.rt}), ("qtmax", {"GetQMaxMainWindow": lambda: self.main, "DisableMaxAcceleratorsOnFocus": lambda w, on: None})):
            sys.modules[name] = types.ModuleType(name)
            sys.modules[name].__dict__.update(items)
        import renderhub_panel
        self.p = renderhub_panel.show()
        self.addCleanup(self.p.close)
        self.until(lambda: self.p.brain.farm)
        return self.p

    def until(self, ready=lambda: False, seconds=30, enough=None):
        """Lets Qt work until something is true. Returns the longest time in which it could not react."""
        end, longest = time.time() + (enough or seconds), 0
        while time.time() < end and not ready():
            t = time.time()
            self.app.processEvents(QtCore.QEventLoop.AllEvents, 10)
            longest = max(longest, time.time() - t)
            time.sleep(.005)
        self.assertTrue(enough or ready(), "waited too long")
        return longest

    def size(self, w, h):
        self.p.resize(w, h)
        self.until(enough=.15)

    def click(self, widget, *where):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, *where)

    def test_everything_fits(self):
        p = self.start(MANY)
        p.brain.output = self.f.out
        p.brain.tick("Camera3", True)
        p.go.click()
        self.until(lambda: p.brain.jobs and not p.brain.working())
        p.all.click()
        p.brain.jobs = [dict(p.brain.jobs[0], id=900 + n, name="Tower, " + MANY[-1]) for n in range(5)]
        for more in (False, True):
            if more:
                p.animation.click(), p.more.click()
            for size in ((300, 640), (360, 700), (420, 1000), (700, 760)):
                p.clock.stop()
                p.draw()
                self.size(*size)
                page, say = p.widget(), "%s %s" % (size, more)
                self.assertLessEqual(p.width(), size[0], say)
                for area in (p.top, p.sent):
                    self.assertLessEqual(area.widget().width(), area.viewport().width(), say)
                    for w in area.widget().findChildren(QtWidgets.QWidget):
                        if w.isVisible() and isinstance(w, (QtWidgets.QPushButton, QtWidgets.QLineEdit, QtWidgets.QComboBox, QtWidgets.QListWidget)):
                            right = w.mapTo(page, QtCore.QPoint(w.width(), 0)).x()
                            self.assertLessEqual(right, p.go.mapTo(page, QtCore.QPoint(p.go.width(), 0)).x(), "%s %s" % (say, w))
                box = QtCore.QRect(p.go.mapTo(page, QtCore.QPoint(0, 0)), p.go.size())
                self.assertTrue(page.rect().contains(box), say)                             # the Render button never scrolls away
                self.assertGreaterEqual(p.sent.height(), 60, say)
        self.size(360, 700)
        name = list(p.rows.values())[0].name
        self.assertTrue(name.full.endswith("wide lens") and name.text().endswith("\u2026"), name.text())

    def test_boxes_can_be_seen(self):
        p = self.start()
        for name in ("arrow", "tick", "down", "up"):
            for end in (".png", "@2x.png"):
                self.assertFalse(QtGui.QImage(os.path.join(test_panel.PANEL, "Contents", "python", "renderhub_panel", "look", name + end)).isNull(), name)
        for colour in ("#444444", "#f0f0f0"):                                               # the dark and the light look of 3ds Max
            palette = QtGui.QPalette(QtGui.QColor(colour))
            self.app.setPalette(palette)
            self.size(360, 700)
            look = {}
            for ticked in (False, True):
                p.brain.tick("Entrance", ticked)
                self.until(enough=.1)
                picture, row = p.list.viewport().grab().toImage(), p.list.visualItemRect(p.list.item(0))
                grey = [[QtGui.qGray(picture.pixel(x, y)) for x in range(row.x(), row.x() + 24)] for y in range(row.y(), row.bottom())]
                look[ticked] = max(map(max, grey)) - min(map(min, grey))
                self.assertGreater(look[ticked], 90, (colour, ticked))                      # an empty box needs a visible outline
            self.assertLess(QtGui.qGray(p.widget().grab().toImage().pixel(4, p.widget().height() // 2)), 60, colour)

    def test_water(self):
        p = self.start()
        from renderhub_panel import place
        for name, halves in (("Tower, Entrance", ("Tower,", "Entrance")), ("AIRA Tower", ("AIRA", "Tower")), ("Tower_Pool_v04", ("Tower_Pool_", "v04")), ("Tower", ("Tower", "")),
                             ("_x", ("_x", "")), ("Tower_", ("Tower_", "")), ("", ("", ""))):
            self.assertEqual(place.voices(name), halves)
        self.assertGreater(min(place._fonts), -1)                                           # both fonts could be read
        self.assertFalse(p.head.picture.isNull())
        self.until(lambda: not p.head.clock.isActive())
        still = p.head.grab().toImage()
        self.click(p.head, QtCore.QPoint(60, 40))                                           # the wall doesn't move
        self.assertEqual(p.head.rings, [])
        self.click(p.head, QtCore.QPoint(200, p.head.height() - place.WATER // 2))
        self.until(enough=.4)
        self.assertNotEqual(p.head.grab().toImage(), still)
        self.until(lambda: not p.head.clock.isActive(), 5)                                  # and then it is quiet again
        self.assertEqual(p.head.grab().toImage(), still)

    def test_mouse(self):
        p = self.start()
        view, row = p.list.viewport(), p.list.visualItemRect(p.list.item(2))
        self.click(view, QtCore.QPoint(row.x() + 13, row.center().y()))                     # the box
        self.assertEqual((p.brain.ticked, self.rt.viewport.camera), (["Pool"], None))
        self.click(view, QtCore.QPoint(row.x() + 60, row.center().y()))                     # the name
        self.assertEqual((p.brain.ticked, self.rt.viewport.camera.name), (["Pool"], "Pool"))
        self.assertEqual(p.go.text(), "Render 1 camera")
        self.click(p.go)
        self.assertIn("Choose an output folder", p.message.text())
        p.output.setFocus()
        QtTest.QTest.keyClicks(p.output, self.f.out)
        self.click(p.go)
        self.until(lambda: p.message.text().startswith("Sent as Tower_Pool"))
        self.until(lambda: p.brain.jobs)
        self.assertLessEqual(p.clock.remainingTime(), 4000)                                 # the first progress comes soon
        self.until(lambda: p.brain.jobs and not p.brain.working())
        line = p.rows[p.brain.jobs[0]["id"]]
        self.assertEqual((line.text.text(), line.bar.value()), ("Finished", 1000))
        self.assertEqual(os.listdir(self.f.out), ["Tower_Pool.png"])
        self.click(line.clear)
        self.assertEqual(p.rows, {})
        self.assertTrue(p.sent.isHidden())
        self.rt.cameras.append(fake_max.Node("Roof"))
        [fn for event, fn, _ in self.rt.callbacks.scripts if event == "nodeCreated"][0]()
        self.until(lambda: p.list.count() == 4)
        self.f.server.shutdown()                                                            # the controller goes away
        self.f.server.server_close()
        p.brain.send.__self__.net.clearConnectionCache()
        p.clock.start(1)
        self.assertLess(self.until(lambda: "not answering" in p.hub.text()), .5)            # and 3ds Max must not hang because of it
        p.close()
        self.assertEqual(self.rt.callbacks.scripts, [])
        self.assertEqual([t for t in self.said if "stylesheet" in t.lower() or "layout" in t.lower() or "pixmap" in t.lower()], [])


if __name__ == "__main__":
    unittest.main()
