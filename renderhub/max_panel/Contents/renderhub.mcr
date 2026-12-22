macroScript RenderHub_Open
category:"Render Hub"
buttonText:"Render Hub"
toolTip:"Render the cameras of this scene with Render Hub"
(
    on execute do
    (
        python.Execute "import os, sys; p = os.path.join(os.environ['APPDATA'], 'Autodesk', 'ApplicationPlugins', 'RenderHub', 'Contents', 'python'); p in sys.path or sys.path.insert(0, p); import renderhub_panel; renderhub_panel.show()"
    )
)
