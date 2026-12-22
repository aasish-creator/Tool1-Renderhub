-- The menu in 3ds Max 2023 and 2024. It is added once and then belongs to the person's own menus.
if menuMan.registerMenuContext 0x4f7a1c63 do
(
    local bar = menuMan.getMainMenuBar()
    local hub = menuMan.createMenu "Render Hub"
    hub.addItem (menuMan.createActionItem "RenderHub_Open" "Render Hub") -1
    bar.addItem (menuMan.createSubMenuItem "Render Hub" hub) (bar.numItems() - 1)
    menuMan.updateMenuBar()
)
