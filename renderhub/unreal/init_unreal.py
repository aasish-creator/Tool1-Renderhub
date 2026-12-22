# Unreal runs this file by itself because the folder is on UE_PYTHONPATH. The project is not changed.
import os

if os.environ.get("RENDERHUB_TASK"):
    import renderhub_executor  # noqa: F401
