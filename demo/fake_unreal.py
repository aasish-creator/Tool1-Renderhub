"""Stands in for UnrealEditor-Cmd.exe. It offers just enough of the `unreal` module to run our real executor code."""
import json
import os
import runpy
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import picture  # noqa: E402

conf = json.loads(os.environ.get("FAKE_RENDER") or "{}")
args = sys.argv[1:]
assert os.path.isfile(args[0]) and args[1].startswith("/Game/") and "-game" in args, args
switch = dict(a[1:].split("=", 1) for a in args if a.startswith("-") and "=" in a)
assert switch["MoviePipelineLocalExecutorClass"].endswith("MoviePipelinePythonHostExecutor")

u = types.ModuleType("unreal")
classes = {}


class Obj:
    def __init__(self, *a, **k):
        self.args = a

    def set_editor_property(self, k, v):
        self.__dict__[k] = v


class PrimaryConfig(Obj):
    def find_or_add_setting_by_class(self, c):
        self.__dict__.setdefault("settings", {})
        return self.settings.setdefault(c, c())

    def initialize_transient_settings(self):
        pass


class Job(Obj):
    def set_configuration(self, preset):
        assert isinstance(preset, PrimaryConfig)
        self.config = PrimaryConfig()

    def get_configuration(self):
        return self.config


class Queue(Obj):
    def allocate_new_job(self, c):
        return c()


class Delegate:
    def add_function_unique(self, obj, name):
        self.call = getattr(obj, name)


class Pipeline(Obj):
    def __init__(self):
        self.on_movie_pipeline_work_finished_delegate = Delegate()
        self.job, self.at = None, 0

    def initialize(self, job):
        self.job = job


class Host(Obj):
    target_pipeline_class = Pipeline

    def __init__(self):
        self.finished = False
        self._post_init()

    def on_begin_frame(self):
        pass

    def get_last_loaded_world(self):
        return "world"

    def on_executor_finished_impl(self):
        self.finished = True


def uclass():
    def deco(c):
        classes[c.__name__] = c
        return c
    return deco


def load_asset(path):
    return None if "Missing" in path else Obj() if "Graph" in path else PrimaryConfig()


u.uclass, u.uproperty, u.load_asset = uclass, lambda t: None, load_asset
u.ufunction = lambda **k: (lambda f: f)
u.MoviePipelinePythonHostExecutor, u.MoviePipeline, u.MoviePipelinePrimaryConfig = Host, Pipeline, PrimaryConfig
u.MoviePipelineQueue, u.MoviePipelineExecutorJob, u.MoviePipelineOutputData = Queue, Job, Obj
u.MoviePipelineOutputSetting = type("OutputSetting", (Obj,), {})
u.SoftObjectPath = u.DirectoryPath = lambda p: p
u.IntPoint = lambda x, y: (x, y)
u.new_object = lambda c, outer=None, base_type=None: c()
u.log_error = lambda t: print("LogPython: Error: " + t, flush=True)
u.MoviePipelineLibrary = types.SimpleNamespace(get_completion_percentage=lambda p: p.at)
sys.modules["unreal"] = u

print("LogInit: Loading project " + args[0], flush=True)
time.sleep(float(conf.get("seconds", 1)))
for folder in os.environ["UE_PYTHONPATH"].split(os.pathsep):
    sys.path.insert(0, folder)
    if os.path.isfile(os.path.join(folder, "init_unreal.py")):
        runpy.run_path(os.path.join(folder, "init_unreal.py"))
ex = classes[switch["ExecutorPythonClass"].rsplit(".", 1)[1]]()
ex.execute_delayed(None)
if not ex.finished:
    out = ex.pipeline.job.config.settings[u.MoviePipelineOutputSetting]
    assert out.use_custom_playback_range and out.override_existing_output
    first, last, pipe = out.custom_start_frame, out.custom_end_frame, ex.pipeline
    for f in range(first, last):
        time.sleep(float(conf.get("seconds", 1)) / 6)
        name = out.file_name_format.replace("{frame_number}", str(f).zfill(out.zero_pad_frame_numbers))
        path = os.path.join(out.output_directory, name + ".png")
        if conf.get("gallery"):
            with open(path, "wb") as shot:
                shot.write(picture.from_gallery(conf["gallery"], "garden", f % 240 / 240.0))
        else:
            picture.save(path, picture.tower(f % 240 / 240.0, 96, 54), 96)
        pipe.at = (f - first + 1) / (last - first)
        ex.on_begin_frame()
    pipe.on_movie_pipeline_work_finished_delegate.call(types.SimpleNamespace(success=True))
assert ex.finished
