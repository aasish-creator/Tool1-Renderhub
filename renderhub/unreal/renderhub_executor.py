"""Runs inside Unreal: renders one frame range of one Level Sequence with a Movie Render Queue preset."""
import json
import os
import time

import unreal

with open(os.environ["RENDERHUB_TASK"], encoding="utf-8") as task_file:
    TASK = json.load(task_file)
LAST_SAVED = [0.0]      # kept outside the object: Unreal may rebuild its Python wrapper at any time


def save(path, data):
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(temp, path)


@unreal.uclass()
class RenderHubExecutor(unreal.MoviePipelinePythonHostExecutor):
    pipeline = unreal.uproperty(unreal.MoviePipeline)

    def _post_init(self):
        self.pipeline = None

    @unreal.ufunction(override=True)
    def execute_delayed(self, queue):
        try:
            self.start()
        except Exception as e:
            unreal.log_error("Render Hub: %s" % e)
            save(TASK["result"], {"ok": False, "error": str(e)})
            self.pipeline = None
            self.on_executor_finished_impl()

    def start(self):
        preset = unreal.load_asset(TASK["preset"])
        if preset is None:
            raise RuntimeError("The Movie Render Queue preset was not found: " + TASK["preset"])
        config_class = getattr(unreal, "MoviePipelinePrimaryConfig", None) or unreal.MoviePipelineMasterConfig
        if not isinstance(preset, config_class):
            raise RuntimeError("The preset is not a Movie Render Queue preset. Movie Render Graph presets are not supported yet.")
        if unreal.load_asset(TASK["sequence"]) is None:
            raise RuntimeError("The Level Sequence was not found: " + TASK["sequence"])

        render_queue = unreal.new_object(unreal.MoviePipelineQueue, outer=self)
        job = render_queue.allocate_new_job(unreal.MoviePipelineExecutorJob)
        job.set_editor_property("job_name", TASK["name"])
        job.set_editor_property("sequence", unreal.SoftObjectPath(TASK["sequence"]))
        job.set_editor_property("map", unreal.SoftObjectPath(TASK["map"]))
        job.set_configuration(preset)       # copies the settings; the asset itself stays as it is
        config = job.get_configuration()

        out = config.find_or_add_setting_by_class(unreal.MoviePipelineOutputSetting)
        out.set_editor_property("output_directory", unreal.DirectoryPath(TASK["output"]))
        out.set_editor_property("file_name_format", TASK["name"] + ".{frame_number}")
        out.set_editor_property("zero_pad_frame_numbers", 4)
        out.set_editor_property("override_existing_output", True)
        out.set_editor_property("use_custom_playback_range", True)
        out.set_editor_property("custom_start_frame", TASK["first"])
        out.set_editor_property("custom_end_frame", TASK["last"] + 1)    # Unreal leaves out the end frame
        if TASK["width"]:
            out.set_editor_property("output_resolution", unreal.IntPoint(TASK["width"], TASK["height"]))
        config.initialize_transient_settings()

        self.pipeline = unreal.new_object(self.target_pipeline_class, outer=self.get_last_loaded_world(),
                                          base_type=unreal.MoviePipeline)
        self.pipeline.on_movie_pipeline_work_finished_delegate.add_function_unique(self, "on_render_finished")
        self.pipeline.initialize(job)

    @unreal.ufunction(override=True)
    def on_begin_frame(self):
        super(RenderHubExecutor, self).on_begin_frame()
        if self.pipeline and time.time() - LAST_SAVED[0] > 2:
            LAST_SAVED[0] = time.time()
            save(TASK["progress"], {"progress": unreal.MoviePipelineLibrary.get_completion_percentage(self.pipeline)})

    @unreal.ufunction(override=True)
    def is_rendering(self):
        return self.pipeline is not None

    @unreal.ufunction(ret=None, params=[unreal.MoviePipelineOutputData])
    def on_render_finished(self, results):
        ok = bool(results.success)
        save(TASK["result"], {"ok": ok, "error": "" if ok else "Unreal reported that the render failed."})
        self.pipeline = None
        self.on_executor_finished_impl()
