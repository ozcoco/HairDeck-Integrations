"""HairDeck Hair Cards - a Blender extension.

Generate stylized hair-card meshes from a character image with the locally
installed HairDeck CLI and import the resulting GLB files into the scene.

Blender API calls (including GLB import) only happen on the main thread. A
worker thread in hairdeck_runtime.py runs the external CLI, and bpy.app.timers
polls its job snapshot and performs completion handling on the main thread.
"""
import json
import os
import re
import time

import bpy
from bpy.props import BoolProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import AddonPreferences, Operator, Panel, PropertyGroup

from . import hairdeck_runtime as rt

_MANAGER = rt.JobManager()


# --------------------------------------------------------------------------
# Preferences and properties
# --------------------------------------------------------------------------
class HAIRDECK_AP_preferences(AddonPreferences):
    bl_idname = __package__

    repo_root: StringProperty(
        name="HairDeck 仓库路径",
        description="HairDeck 源码目录；留空则使用 HAIRDECK_REPO 环境变量，再回退到 D:\\AI\\HairDeck",
        default="",
        subtype="DIR_PATH",
    )
    python_exe: StringProperty(
        name="Python 可执行文件",
        description="HairDeck 独立环境 Python；留空 = <仓库>\\.venv\\Scripts\\python.exe（Windows）或 <仓库>/.venv/bin/python",
        default="",
    )
    blender_exe: StringProperty(
        name="受管 Blender（仅 VRM，可选）",
        description="仅用于环境体检提示；本扩展生成和导入 GLB 不需要 Blender。留空自动发现在 workspace/third_party/blender",
        default="",
    )
    output_root: StringProperty(
        name="任务输出目录",
        description="后台任务与 GLB 输出根目录；留空 = <仓库>\\plugin_data\\blender_jobs",
        default="",
        subtype="DIR_PATH",
    )

    def draw(self, context):
        layout = self.layout
        layout.label(text="路径留空即使用默认值。修改后点击 HairDeck 面板里的检查环境。", icon="INFO")
        col = layout.column(align=True)
        col.prop(self, "repo_root")
        col.prop(self, "python_exe")
        col.prop(self, "blender_exe")
        col.prop(self, "output_root")
        layout.label(text="当前默认仓库：" + rt.default_repo_root())
        layout.label(text="独立环境是 D:\\AI\\HairDeck\\.venv；不依赖 ComfyUI，也不要同时运行两个 HairDeck 任务。", icon="INFO")


class HAIRDECK_PG_properties(PropertyGroup):
    # --- inputs ---
    image_path: StringProperty(name="人物图片", description="人物输入图路径（png/jpg/webp 等）", subtype="FILE_PATH", default="")
    seed: IntProperty(name="Seed", description="基础随机种子；变体依次使用 seed..seed+variations-1", default=0, min=0, max=rt.MAX_SEED)
    variations: IntProperty(name="变体数", description="1–4 个变体", default=1, min=1, max=4)
    steps: IntProperty(name="采样步数", default=50, min=1, max=200)
    cfg: FloatProperty(name="CFG", default=2.0, min=1.0, max=10.0, precision=1)
    chains: BoolProperty(name="生成发束骨链", description="生成 chains JSON 与带骨链 GLB（供 Rigged/VRM 等后续使用）", default=True)
    colors: BoolProperty(name="给发卡上色", description="为发卡生成颜色", default=True)
    fast_sampler: BoolProperty(name="快速采样（试验）", description="给子进程设 HAIRDECK_FAST=1，质量较低", default=False)
    # --- import options ---
    include_head_proxy: BoolProperty(name="包含头部代理", description="导入含头部代理的 GLB（否则导入 *_nohead.glb，推荐）", default=False)
    include_chains: BoolProperty(name="导入带骨链的 GLB", description="导入带发束骨链的变体，方便检查/后续绑定（需要生成时开启骨链）", default=True)
    auto_import: BoolProperty(name="完成后自动导入", description="生成结束后在主线程自动导入 GLB 到场景集合", default=True)
    # --- runtime (read-only in UI) ---
    job_id: StringProperty(default="")
    state: StringProperty(default="IDLE")
    message: StringProperty(name="状态", default="就绪：选择人物图片后点击 Generate Hair。")
    progress: StringProperty(default="")
    log_path: StringProperty(default="", subtype="FILE_PATH")
    result_dir: StringProperty(default="", subtype="DIR_PATH")
    result_files: StringProperty(default="")
    imported: BoolProperty(default=False)
    check_report: StringProperty(default="")
    outputs_json: StringProperty(default="", options={"HIDDEN"})


# --------------------------------------------------------------------------
# Helpers (main thread only for bpy access)
# --------------------------------------------------------------------------
def _pref_values(context):
    try:
        entry = context.preferences.addons.get(__package__)
        p = entry.preferences if entry else None
    except Exception:
        p = None
    return {
        "repo_root": getattr(p, "repo_root", "") or rt.default_repo_root(),
        "python_exe": getattr(p, "python_exe", "") or "",
        "blender_exe": getattr(p, "blender_exe", "") or "",
        "output_root": getattr(p, "output_root", "") or "",
    }


def _tag_redraw():
    try:
        wm = bpy.context.window_manager
        if not wm:
            return
        for window in wm.windows:
            for area in window.screen.areas:
                if area.type in {"VIEW_3D", "IMAGE_EDITOR"}:
                    area.tag_redraw()
    except Exception:
        pass


def _ensure_timer():
    try:
        if not bpy.app.timers.is_registered(_hairdeck_tick):
            bpy.app.timers.register(_hairdeck_tick, first_interval=0.2, persistent=True)
    except Exception:
        pass


def _set_prop(props, name, value):
    try:
        if getattr(props, name) != value:
            setattr(props, name, value)
    except Exception:
        pass


def _job_to_scene_props(s, job):
    _set_prop(s, "job_id", job.get("jobId", ""))
    state = str(job.get("state", "")).upper()
    _set_prop(s, "state", state)
    message = job.get("message", "") or ""
    if job.get("state") == "failed":
        tail_lines = [x.strip() for x in (job.get("logTail") or "").splitlines() if x.strip()]
        if tail_lines:
            message = (message + " | " + tail_lines[-1])[:800]
    _set_prop(s, "message", message)
    _set_prop(s, "progress", job.get("progress", "") or "")
    _set_prop(s, "log_path", job.get("logPath", "") or "")
    _set_prop(s, "result_dir", job.get("resultDir", "") or job.get("jobDir", ""))
    _set_prop(s, "imported", False if job.get("state") == "running" else s.imported)


def _find_active_image(context):
    candidates = []
    try:
        img = getattr(context, "edit_image", None)
        if img is not None:
            candidates.append(img)
    except Exception:
        pass
    try:
        wm = context.window_manager
        for window in wm.windows:
            for area in window.screen.areas:
                if area.type == "IMAGE_EDITOR":
                    for space in area.spaces:
                        if space.type == "IMAGE_EDITOR" and space.image is not None:
                            candidates.append(space.image)
    except Exception:
        pass
    # Fallback: an Image Texture node on the active object's material.
    try:
        obj = context.active_object
        materials = []
        if obj is not None:
            data = getattr(obj, "data", None)
            materials = list(getattr(data, "materials", []) or [])
            if getattr(obj, "active_material", None) is not None:
                materials.insert(0, obj.active_material)
        for mat in materials:
            if mat is None or not getattr(mat, "use_nodes", False) or mat.node_tree is None:
                continue
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image is not None:
                    candidates.append(node.image)
    except Exception:
        pass
    for img in candidates:
        try:
            if img is not None and img.name not in {"Render Result", "Viewer Node"} and img.has_data:
                return img
        except Exception:
            continue
    try:
        rr = bpy.data.images.get("Render Result")
        if rr is not None and rr.has_data:
            return rr
    except Exception:
        pass
    return None


def _image_to_file(img, context, pv):
    """Return a usable on-disk image path, saving generated/packed images if needed."""
    try:
        fp = img.filepath
        if img.source == "FILE" and fp and not getattr(img, "packed_file", None) and not img.packed_files:
            abs_fp = bpy.path.abspath(fp)
            if os.path.isfile(abs_fp):
                return os.path.abspath(abs_fp)
    except Exception:
        pass
    paths = rt.normalize_paths(pv["repo_root"], pv["python_exe"], pv["blender_exe"], pv["output_root"])
    inputs_dir = os.path.join(paths["outputRoot"], "inputs")
    os.makedirs(inputs_dir, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(img.name)[0]).strip("._") or "active"
    dest = os.path.join(inputs_dir, "%s_%d.png" % (stem[:48], int(time.time())))
    try:
        if img.type == "RENDER_RESULT":
            img.save_render(dest, scene=context.scene)
        else:
            img.save(filepath=dest)
    except Exception:
        try:
            if not os.path.isfile(dest):
                img.save_render(dest, scene=context.scene)
        except Exception:
            pass
    if os.path.isfile(dest):
        return os.path.abspath(dest)
    return ""


def _import_files(scene, files):
    """Import selected GLBs on the main thread; returns a dict result."""
    s = scene.hairdeck
    result = {"ok": False, "objects": 0, "materials": 0, "collections": [], "files": list(files), "error": ""}
    if not files:
        s.state = "IMPORT_FAILED"
        s.message = "没有可导入的 GLB。请先生成，并检查 chains/include_chains 等选项。"
        _tag_redraw()
        result["error"] = s.message
        return result
    try:
        s.state = "IMPORTING"
        s.message = "正在导入 %d 个 GLB…" % len(files)
        s.imported = False
        _tag_redraw()
        before_mats = set(bpy.data.materials)
        imported_objects = []
        collections = []
        for file_path in files:
            if not os.path.isfile(file_path):
                raise RuntimeError("找不到要导入的 GLB：" + file_path)
            seed = rt.seed_from_filename(file_path)
            before_objects = set(bpy.data.objects)
            status = bpy.ops.import_scene.gltf(filepath=file_path)
            if "FINISHED" not in status:
                raise RuntimeError("glTF 导入器返回 %s：%s" % (status, file_path))
            new_objects = [o for o in bpy.data.objects if o not in before_objects]
            if not new_objects:
                raise RuntimeError("没有从 GLB 导入任何对象：" + file_path)
            col_name = ("HairDeck_seed%d" % seed) if seed is not None else "HairDeck_import"
            col = bpy.data.collections.get(col_name)
            if col is None:
                col = bpy.data.collections.new(col_name)
                scene.collection.children.link(col)
            for obj in new_objects:
                for old_col in list(obj.users_collection):
                    old_col.objects.unlink(obj)
                col.objects.link(obj)
            imported_objects.extend(new_objects)
            if col not in collections:
                collections.append(col)
        new_mats = [m for m in bpy.data.materials if m not in before_mats]
        result.update({"ok": True, "objects": len(imported_objects), "materials": len(new_mats),
                       "collections": [c.name for c in collections]})
        s.imported = True
        s.state = "SUCCEEDED"
        extra = ("；未找到带骨链的 GLB，已回退到可用的 GLB 变体" if any("_chains" not in f for f in files) and s.include_chains else "")
        s.message = ("完成：已导入 %d 个对象、%d 个新材质到 %d 个集合（%s）。%s" %
                     (len(imported_objects), len(new_mats), len(collections), ", ".join(c.name for c in collections), extra))
        try:
            bpy.context.view_layer.update()
        except Exception:
            pass
        _tag_redraw()
        return result
    except Exception as exc:  # noqa: BLE001 - surface the failure in the panel
        s.imported = False
        s.state = "IMPORT_FAILED"
        s.message = "导入失败：" + str(exc)
        _tag_redraw()
        result["error"] = str(exc)
        return result


# --------------------------------------------------------------------------
# Timer poll: keeps the scene status fresh; imports on the main thread only
# --------------------------------------------------------------------------
def _hairdeck_tick():
    try:
        job = _MANAGER.snapshot()
        if not job:
            return None
        scene = bpy.data.scenes.get(job.get("sceneName", "")) if job.get("sceneName") else None
        if scene is None:
            scene = getattr(bpy.context, "scene", None)
        if scene is None or not hasattr(scene, "hairdeck"):
            return None
        s = scene.hairdeck
        if s.job_id != job.get("jobId"):
            return 0.5 if job.get("state") == "running" else None
        state = job.get("state")
        if state == "running":
            _job_to_scene_props(s, job)
            _tag_redraw()
            return 0.5
        if state == "succeeded":
            params = job.get("params") or {}
            outputs = job.get("outputs") or []
            try:
                _set_prop(s, "outputs_json", json.dumps(outputs, ensure_ascii=False))
            except Exception:
                pass
            files = rt.selected_glbs(job, bool(params.get("includeHeadProxy", False)), bool(params.get("includeChains", True)))
            _set_prop(s, "result_files", "\n".join(files))
            _set_prop(s, "state", "SUCCEEDED")
            _set_prop(s, "message", job.get("message", "") or "生成完成。")
            _set_prop(s, "progress", "")
            if params.get("autoImport") and not s.imported:
                d = _import_files(scene, files)
                if not d.get("ok"):
                    print("[HairDeck] import failed: " + d.get("error", ""))
            else:
                _tag_redraw()
            return None
        _job_to_scene_props(s, job)
        _tag_redraw()
        return None
    except Exception as exc:  # noqa: BLE001 - timer must never crash the UI
        print("[HairDeck] timer error: " + repr(exc))
        return None


# --------------------------------------------------------------------------
# Operators
# --------------------------------------------------------------------------
class HAIRDECK_OT_generate(Operator):
    bl_idname = "hairdeck.generate"
    bl_label = "Generate Hair"
    bl_description = "调用本地 HairDeck 把人物图片生成发丝卡片 GLB（后台运行，不阻塞 Blender）"

    def execute(self, context):
        scene = context.scene
        s = scene.hairdeck
        if _MANAGER.is_running():
            self.report({"WARNING"}, "HairDeck 已在运行，请等待完成或先取消。")
            return {"CANCELLED"}
        raw_path = bpy.path.abspath(s.image_path) if s.image_path else ""
        raw_path = os.path.abspath(os.path.expandvars(os.path.expanduser(raw_path))) if raw_path else ""
        if not raw_path or not os.path.isfile(raw_path):
            s.state = "FAILED"
            s.message = "找不到输入图片，请选择有效的人物图（png/jpg/webp）。"
            self.report({"ERROR"}, s.message)
            return {"CANCELLED"}
        s.image_path = raw_path
        pv = _pref_values(context)
        report_text, env = rt.format_check_report(**pv)
        s.check_report = report_text
        if not env["ready"]:
            s.state = "FAILED"
            s.message = "HairDeck 环境未就绪，缺少：" + ", ".join(env["missingRequired"]) + "。详见检查报告/系统控制台。"
            self.report({"ERROR"}, s.message)
            return {"CANCELLED"}
        try:
            job = _MANAGER.start(
                repo_root=pv["repo_root"], python_exe=pv["python_exe"], blender_exe=pv["blender_exe"],
                output_root=pv["output_root"], image_path=raw_path,
                seed=s.seed, variations=s.variations, steps=s.steps, cfg=s.cfg,
                chains=bool(s.chains), colors=bool(s.colors), fast=bool(s.fast_sampler),
                include_head_proxy=bool(s.include_head_proxy), include_chains=bool(s.include_chains),
                auto_import=bool(s.auto_import), scene_name=scene.name,
            )
        except Exception as exc:  # noqa: BLE001
            s.state = "FAILED"
            s.message = str(exc)
            self.report({"ERROR"}, s.message)
            return {"CANCELLED"}
        s.job_id = job["jobId"]
        s.state = "RUNNING"
        s.message = job.get("message", "生成中…")
        s.progress = "生成中…（首次加载模型可能需要更久）"
        s.log_path = job["logPath"]
        s.result_dir = job["resultDir"]
        s.result_files = ""
        s.outputs_json = ""
        s.imported = False
        _ensure_timer()
        self.report({"INFO"}, "HairDeck 任务已启动：" + job["jobId"])
        return {"FINISHED"}


class HAIRDECK_OT_check(Operator):
    bl_idname = "hairdeck.check"
    bl_label = "Check Environment"
    bl_description = "检查 HairDeck 仓库、独立 Python、权重文件与 GPU 相关工具是否就绪（不加载模型）"

    def execute(self, context):
        s = context.scene.hairdeck
        pv = _pref_values(context)
        report_text, env = rt.format_check_report(**pv)
        s.check_report = report_text
        try:
            print("\n" + report_text + "\n")
        except Exception:
            pass
        if env["ready"]:
            s.message = "环境就绪：Python、权重文件齐全（GPU 需生成时才会加载模型）。"
            self.report({"INFO"}, s.message)
        else:
            s.message = "环境未就绪，缺少：" + ", ".join(env["missingRequired"])
            self.report({"WARNING"}, s.message)
        _tag_redraw()
        return {"FINISHED"}


class HAIRDECK_OT_cancel(Operator):
    bl_idname = "hairdeck.cancel"
    bl_label = "Cancel"
    bl_description = "取消当前正在运行的 HairDeck 子进程树（taskkill /T /F）"

    def execute(self, context):
        s = context.scene.hairdeck
        if _MANAGER.cancel():
            s.message = "正在取消…"
            s.progress = "取消中…"
            _ensure_timer()
            self.report({"INFO"}, "已向 HairDeck 子进程树发送终止请求。")
            return {"FINISHED"}
        self.report({"WARNING"}, "当前没有正在运行的 HairDeck 任务。")
        return {"CANCELLED"}


class HAIRDECK_OT_import_last(Operator):
    bl_idname = "hairdeck.import_last"
    bl_label = "Import Last Result"
    bl_description = "按当前导入选项，把上次成功生成的 GLB 重新导入场景集合"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        s = scene.hairdeck
        if _MANAGER.is_running() and s.state in {"RUNNING", "IMPORTING"}:
            self.report({"WARNING"}, "任务正在运行，请等待完成或取消后再导入。")
            return {"CANCELLED"}
        files = []
        if s.outputs_json:
            try:
                outputs = json.loads(s.outputs_json) or []
                files = rt.selected_glbs({"outputs": outputs}, bool(s.include_head_proxy), bool(s.include_chains))
            except Exception:
                files = []
        if not files:
            files = [line.strip() for line in s.result_files.splitlines() if line.strip() and os.path.isfile(line.strip())]
        if not files:
            self.report({"WARNING"}, "还没有可导入的结果，请先生成 GLB。")
            return {"CANCELLED"}
        s.result_files = "\n".join(files)
        result = _import_files(scene, files)
        if result["ok"]:
            self.report({"INFO"}, "HairDeck 已导入 %d 个对象、%d 个材质。" % (result["objects"], result["materials"]))
            return {"FINISHED"}
        self.report({"ERROR"}, "导入失败：" + result["error"])
        return {"CANCELLED"}


class HAIRDECK_OT_use_active_image(Operator):
    bl_idname = "hairdeck.use_active_image"
    bl_label = "Use Active Image / Render"
    bl_description = "把当前图像编辑器里的图像（或活动的图像纹理、渲染结果）设为输入；非磁盘图像会保存到任务 inputs 目录"

    def execute(self, context):
        s = context.scene.hairdeck
        img = _find_active_image(context)
        if img is None:
            self.report({"WARNING"}, "没有找到活动图像：请在图像编辑器或材质图像纹理中选择一张图，或直接填写图片路径。")
            return {"CANCELLED"}
        pv = _pref_values(context)
        path = _image_to_file(img, context, pv)
        if not path:
            self.report({"ERROR"}, "无法把当前图像保存为磁盘文件：" + img.name)
            return {"CANCELLED"}
        s.image_path = path
        s.message = "已选择图片：" + os.path.basename(path) + "（%d x %d）" % (img.size[0], img.size[1])
        self.report({"INFO"}, s.message)
        _tag_redraw()
        return {"FINISHED"}


# --------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------
class HAIRDECK_PT_main(Panel):
    bl_label = "HairDeck"
    bl_idname = "HAIRDECK_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "HairDeck"

    def draw(self, context):
        layout = self.layout
        s = context.scene.hairdeck

        box = layout.box()
        box.label(text="人物图 → 发丝卡片 3D 模型", icon="IMAGE_DATA")
        col = box.column(align=True)
        col.prop(s, "image_path", text="")
        col.operator("hairdeck.use_active_image", icon="IMPORT")

        box = layout.box()
        box.label(text="生成参数", icon="PREFERENCES")
        col = box.column(align=True)
        row = col.row(align=True)
        row.prop(s, "seed")
        row.prop(s, "variations")
        row = col.row(align=True)
        row.prop(s, "steps")
        row.prop(s, "cfg")
        col.prop(s, "chains", toggle=True)
        col.prop(s, "colors", toggle=True)
        col.prop(s, "fast_sampler", toggle=True)

        box = layout.box()
        box.label(text="导入选项", icon="IMPORT")
        col = box.column(align=True)
        col.prop(s, "include_head_proxy", toggle=True)
        col.prop(s, "include_chains", toggle=True)
        col.prop(s, "auto_import", toggle=True)

        box = layout.box()
        box.label(text="生成任务", icon="TIME")
        running = s.state in {"RUNNING", "IMPORTING"}
        row = box.row(align=True)
        sub = row.row(align=True)
        sub.enabled = not running
        sub.operator("hairdeck.generate", icon="PLAY")
        sub = row.row(align=True)
        sub.enabled = s.state == "RUNNING"
        sub.operator("hairdeck.cancel", icon="CANCEL")

        icon = {"SUCCEEDED": "CHECKMARK", "DONE": "CHECKMARK", "FAILED": "ERROR",
                "IMPORT_FAILED": "ERROR", "CANCELLED": "CANCEL"}.get(s.state, "TIME" if running else "INFO")
        box.label(text="状态：" + s.state, icon=icon)
        if s.progress:
            box.label(text=s.progress)
        for line in (s.message or "").splitlines():
            box.label(text=line[:160])
        if s.job_id:
            box.label(text="Job：" + s.job_id)
        if s.result_dir:
            box.label(text="结果：" + s.result_dir)
        if s.log_path:
            box.label(text="日志：" + s.log_path)
        if s.result_files:
            n = len([x for x in s.result_files.splitlines() if x.strip()])
            box.label(text="已选 GLB：%d 个" % n)
            box.operator("hairdeck.import_last", icon="IMPORT")

        if s.check_report:
            box = layout.box()
            box.label(text="环境检查", icon="CHECKMARK" if "RESULT: READY" in s.check_report else "INFO")
            for line in s.check_report.splitlines():
                if line.startswith("RESULT:") or line.startswith("Python:") or line.startswith("[MISS]") or line.startswith("[FAIL]"):
                    box.label(text=line[:140])
            if "RESULT: READY" not in s.check_report:
                for line in s.check_report.splitlines():
                    if line.startswith("[MISS]"):
                        continue
            box.operator("hairdeck.check", icon="CHECKMARK")
        else:
            layout.operator("hairdeck.check", icon="CHECKMARK")


# --------------------------------------------------------------------------
# Registration
# --------------------------------------------------------------------------
CLASSES = (
    HAIRDECK_AP_preferences,
    HAIRDECK_PG_properties,
    HAIRDECK_OT_generate,
    HAIRDECK_OT_check,
    HAIRDECK_OT_cancel,
    HAIRDECK_OT_import_last,
    HAIRDECK_OT_use_active_image,
    HAIRDECK_PT_main,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.hairdeck = PointerProperty(type=HAIRDECK_PG_properties)


def unregister():
    try:
        if bpy.app.timers.is_registered(_hairdeck_tick):
            bpy.app.timers.unregister(_hairdeck_tick)
    except Exception:
        pass
    if hasattr(bpy.types.Scene, "hairdeck"):
        del bpy.types.Scene.hairdeck
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
