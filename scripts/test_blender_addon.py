import bpy, sys, os, json, time, importlib, traceback
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Paths are overridable so the test works from any clone / install.
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MOD = os.environ.get("HAIRDECK_TEST_MODULE", "bl_ext.user_default.hairdeck_hair_cards")
OUT = os.environ.get("HAIRDECK_TEST_OUTPUT", os.path.join(REPO_DIR, "test-output"))
os.makedirs(OUT, exist_ok=True)
print("== HairDeck Blender extension e2e ==", flush=True)
try:
    r = bpy.ops.preferences.addon_enable(module=MOD)
    print("addon_enable:", r, flush=True)
except Exception as e:
    print("addon_enable exception:", repr(e), flush=True)
import addon_utils
print("addon_utils.check:", addon_utils.check(MOD), flush=True)
print("in prefs:", MOD in bpy.context.preferences.addons, flush=True)
hd = importlib.import_module(MOD)
print("loaded module:", hd.__file__, flush=True)
scene = bpy.context.scene
s = scene.hairdeck
print("operator names:", [x for x in dir(bpy.ops.hairdeck) if not x.startswith("_")], flush=True)
s.image_path = os.environ.get(
    "HAIRDECK_TEST_IMAGE",
    os.path.join(os.environ.get("HAIRDECK_REPO", r"D:\AI\HairDeck"), "workspace", "data", "demo_examples", "ex01.png"),
)
s.seed = 12345
s.variations = 1
s.steps = 50
s.cfg = 2.0
s.chains = True
s.colors = True
s.fast_sampler = False
s.include_head_proxy = False
s.include_chains = True
s.auto_import = True
print("image:", s.image_path, os.path.isfile(s.image_path), flush=True)

r = bpy.ops.hairdeck.check()
print("check result:", r, flush=True)
print(s.check_report, flush=True)
if "RESULT: READY" not in s.check_report:
    raise RuntimeError("environment check not ready")

r = bpy.ops.hairdeck.generate()
print("generate result:", r, "state:", s.state, "job:", s.job_id, flush=True)
if s.state != "RUNNING":
    raise RuntimeError("generate did not start: " + s.message)

started = time.time(); last = None; max_log = 0
while time.time() - started < 420:
    hd._hairdeck_tick()
    if s.state != last:
        print("state:", s.state, "|", s.message, flush=True)
        last = s.state
    snap = hd._MANAGER.snapshot()
    if snap and snap.get("state") != "running" and s.state in {"SUCCEEDED", "FAILED", "CANCELLED", "IMPORT_FAILED"}:
        break
    time.sleep(0.5)
snap = hd._MANAGER.snapshot()
print("final scene state:", s.state, flush=True)
print("final message:", s.message, flush=True)
if snap:
    print("job snapshot:", json.dumps({k: snap.get(k) for k in ("jobId", "state", "exitCode", "message", "resultDir", "logPath", "timings")}, ensure_ascii=False), flush=True)
    print("outputs:", json.dumps(snap.get("outputs"), ensure_ascii=False), flush=True)
if s.state != "SUCCEEDED":
    try:
        print("== log tail ==", flush=True)
        print(open(snap["logPath"], "r", encoding="utf-8", errors="replace").read()[-4000:], flush=True)
    except Exception:
        pass
    raise RuntimeError("generation or import failed: " + s.state + " " + s.message)

col = bpy.data.collections.get("HairDeck_seed12345")
if col is None:
    raise RuntimeError("HairDeck_seed12345 collection missing")
new_objs = list(col.objects)
print("collection objects:", len(new_objs), [o.name + ":" + o.type for o in new_objs][:20], flush=True)
if len(new_objs) == 0:
    raise RuntimeError("collection is empty")
mats = []
for o in new_objs:
    if getattr(o, "type", "") == "MESH":
        for slot in o.material_slots:
            if slot.material and slot.material.name not in mats:
                mats.append(slot.material.name)
print("materials:", mats, flush=True)
from mathutils import Vector
mn = Vector((1e30, 1e30, 1e30)); mx = Vector((-1e30, -1e30, -1e30)); verts = 0; faces = 0
for o in new_objs:
    if o.type == "MESH":
        verts += len(o.data.vertices); faces += len(o.data.polygons)
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            for i in range(3):
                mn[i] = min(mn[i], w[i]); mx[i] = max(mx[i], w[i])
print("mesh stats: vertices=%d faces=%d bbox=%s size=%s" % (verts, faces, [round(v,3) for v in (mn+mx)/2], [round(mx[i]-mn[i],3) for i in range(3)]), flush=True)
print("result files:\n" + s.result_files, flush=True)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "hairdeck_blender_e2e.blend"))
result = {
    "ok": True, "blender": bpy.app.version_string, "extensionModule": MOD, "moduleFile": hd.__file__,
    "jobId": s.job_id, "sceneState": s.state, "message": s.message,
    "collection": col.name, "objectCount": len(new_objs),
    "objects": [{"name": o.name, "type": o.type} for o in new_objs],
    "materials": mats, "vertices": verts, "faces": faces,
    "bboxSize": [round(mx[i]-mn[i], 3) for i in range(3)],
    "timings": snap.get("timings"), "outputs": snap.get("outputs"), "elapsedSeconds": round(time.time()-started, 1),
    "blend": os.path.join(OUT, "hairdeck_blender_e2e.blend"),
}
with open(os.path.join(OUT, "blender_e2e_result.json"), "w", encoding="utf-8") as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
print("BLENDER_E2E_OK", flush=True)
