import bpy, sys, os, math
from mathutils import Vector

out = sys.argv[sys.argv.index("--") + 1]
scene = bpy.context.scene
col = bpy.data.collections.get("HairDeck_seed12345")
if col is None:
    raise RuntimeError("HairDeck collection not found")
keep = set(col.all_objects)
for o in list(bpy.data.objects):
    if o not in keep:
        bpy.data.objects.remove(o, do_unlink=True)
mn = Vector((1e30, 1e30, 1e30)); mx = Vector((-1e30, -1e30, -1e30))
for o in keep:
    if o.type == "MESH":
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            for i in range(3):
                mn[i] = min(mn[i], w[i]); mx[i] = max(mx[i], w[i])
center = (mn + mx) / 2
size = mx - mn
extent = max(size.x, size.z)
print("bbox center", tuple(round(v, 3) for v in center), "size", tuple(round(v, 3) for v in size), flush=True)

cam_data = bpy.data.cameras.new("PreviewCam")
cam = bpy.data.objects.new("PreviewCam", cam_data)
scene.collection.objects.link(cam)
cam.location = (center.x, center.y - extent * 2.15, center.z + extent * 0.03)
target = Vector((center.x, center.y, center.z + extent * 0.02))
cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
cam_data.lens = 50
scene.camera = cam

# Lights
def add_area(name, loc, energy, sz, color=(1,1,1)):
    ld = bpy.data.lights.new(name, "AREA"); ld.energy = energy; ld.size = sz; ld.color = color
    lo = bpy.data.objects.new(name, ld); scene.collection.objects.link(lo)
    lo.location = loc
    lo.rotation_euler = (Vector((center.x, center.y, center.z)) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
add_area("Key", (center.x + extent*1.2, center.y - extent*2.0, center.z + extent*1.3), 120, extent*2.0, (1.0, 0.95, 0.95))
add_area("Fill", (center.x - extent*1.5, center.y - extent*1.5, center.z + extent*0.4), 60, extent*2.0, (0.85, 0.9, 1.0))
add_area("Rim", (center.x, center.y + extent*1.7, center.z + extent*0.9), 100, extent*1.5, (1.0, 0.85, 0.95))

# World background
world = bpy.data.worlds.new("PreviewWorld"); world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
if bg:
    bg.inputs[0].default_value = (0.045, 0.05, 0.07, 1.0)
    bg.inputs[1].default_value = 0.6
scene.world = world

scene.render.resolution_x = 900
scene.render.resolution_y = 900
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = out
scene.render.film_transparent = False
try:
    scene.render.engine = "BLENDER_EEVEE_NEXT"
except Exception:
    scene.render.engine = "BLENDER_EEVEE"
try:
    scene.eevee.taa_render_samples = 32
except Exception:
    pass
print("engine", scene.render.engine, flush=True)
bpy.ops.render.render(write_still=True)
print("rendered", out, os.path.isfile(out), os.path.getsize(out) if os.path.isfile(out) else 0, flush=True)
