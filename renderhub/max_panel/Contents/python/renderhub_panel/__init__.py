"""The Render Hub panel in 3ds Max. show() is called by the menu entry."""


def show():
    from . import view
    return view.show()
