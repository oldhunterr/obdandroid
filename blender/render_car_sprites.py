"""
2012 Infiniti M37 / Q70 (Y51) Obsidian Black — Automated Headless Blender Sprite Generator
==========================================================================================
Generates ultra-fast, 60-FPS layered studio sprite images directly from infiniti_m37_y51.glb
so Android car head units render photorealistic Obsidian Black visuals with ZERO WebGL lag!

Usage (re-run anytime you update the 3D model, paint color, lighting, or camera angles):
  "C:\\Program Files\\Blender Foundation\\Blender 5.3\\blender.exe" --background --python blender/render_car_sprites.py

Outputs to: assets/sprites/
  For each camera angle (hero, rear, top):
    - <angle>_base.jpg        : Studio-lit Obsidian Black car (doors closed, DRL idle)
    - <angle>_lowbeam.jpg     : Additive screen-blend Bi-Xenon low beam + DRL + fog glow
    - <angle>_highbeam.jpg    : Additive screen-blend Bi-Xenon high beam glare + beam throw
    - <angle>_brake.jpg       : Additive screen-blend 3D ruby LED brake lights + floor bloom
    - <angle>_reverse.jpg     : Additive screen-blend white backup lamps
    - <angle>_turn_l.jpg      : Additive screen-blend Left amber marker + mirror blinker
    - <angle>_turn_r.jpg      : Additive screen-blend Right amber marker + mirror blinker
    - <angle>_door_fl.png     : Pixel-exact transparent alpha patch for open Front-Left door
    - <angle>_door_fr.png     : Pixel-exact transparent alpha patch for open Front-Right door
    - <angle>_door_rl.png     : Pixel-exact transparent alpha patch for open Rear-Left door
    - <angle>_door_rr.png     : Pixel-exact transparent alpha patch for open Rear-Right door
    - <angle>_trunk.png       : Pixel-exact transparent alpha patch for open Trunk lid
"""

import os
import sys
import math
import time
import bpy
import numpy as np
from mathutils import Vector

# ---------------- Configuration (Edit here to tweak angles/resolution/colors!) ----------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR   = os.path.dirname(SCRIPT_DIR)
GLB_PATH   = os.path.join(ROOT_DIR, "assets", "infiniti_m37_y51.glb")
OUT_DIR    = os.path.join(ROOT_DIR, "assets", "sprites")

RES_X = 800
RES_Y = 450
EEVEE_SAMPLES = 16

# Camera presets (Blender Z-up coords after GLB import: +X = Driver Left, -Y = Front, +Z = Up)
# Wait: verify imported GLB axis orientation! glTF (+Z Front, +Y Up) imported back into Blender becomes:
#   X = +X (Driver Left), Y = -Z (Front = -Y!), Z = +Y (Up = +Z!). Same exact coords as original Blender!
CAMERAS = {
    "hero": {
        "loc":    (4.05, -4.75, 1.52),
        "target": (0.00, -0.04, 0.58),
        "lens":   46.0,
        "doors":  ["fl", "fr", "rl", "trunk"],
        "lights": ["lowbeam", "highbeam", "brake", "turn_l", "turn_r"],
    },
    "rear": {
        "loc":    (3.95,  4.75, 1.55),
        "target": (0.00,  0.04, 0.62),
        "lens":   46.0,
        "doors":  ["fl", "rl", "rr", "trunk"],
        "lights": ["brake", "reverse", "turn_l", "turn_r"],
    },
    "top": {
        "loc":    (0.00, -0.02, 11.40),
        "target": (0.00, -0.02, 0.40),
        "lens":   40.0,
        "doors":  ["fl", "fr", "rl", "rr", "trunk"],
        "lights": ["lowbeam", "highbeam", "brake", "reverse", "turn_l", "turn_r"],
    },
}

# Door / trunk opening angles (radians around local hinge axis in Blender Z-up)
# Door_FL / Door_RL (+X left side): negative Z swings outward to +X; Door_FR / Door_RR (-X): positive Z swings outward to -X!
DOOR_ANGLES = {
    "fl":    ("Door_FL",   "Z", -0.82),
    "fr":    ("Door_FR",   "Z",  0.82),
    "rl":    ("Door_RL",   "Z", -0.82),
    "rr":    ("Door_RR",   "Z",  0.82),
    "trunk": ("Trunk_Lid", "X",  0.74),
}


def setup_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    # Configure Blender 5.3 EEVEE for fast, sharp, noise-free automotive studio renders
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scene.render.engine = eng
            break
        except Exception:
            pass

    scene.render.resolution_x = RES_X
    scene.render.resolution_y = RES_Y
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = False
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.image_settings.file_format = 'PNG'

    if hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = EEVEE_SAMPLES
        if hasattr(scene.eevee, "use_taa_reprojection"):
            scene.eevee.use_taa_reprojection = False
        if hasattr(scene.eevee, "use_raytracing"):
            scene.eevee.use_raytracing = False

    # Clean balanced studio color management (silky smooth Obsidian Black clearcoat, zero harsh clipping)
    scene.view_settings.view_transform = 'AgX'
    try:
        scene.view_settings.look = 'None'
    except Exception:
        pass
    scene.view_settings.exposure = 0.05

    # Import our articulated Obsidian Black Y51 GLB
    if not os.path.exists(GLB_PATH):
        raise FileNotFoundError(f"Missing GLB: {GLB_PATH}")
    bpy.ops.import_scene.gltf(filepath=GLB_PATH)

    # Upgrade imported materials for Blender 5.3 EEVEE (crystal blended glass, rich clearcoat, zero stipple!)
    for m in bpy.data.materials:
        if not m.use_nodes:
            continue
        bsdf = next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if not bsdf:
            continue
        if m.name in ("Mat_GlassClearLens", "Mat_GlassWindshield", "Mat_GlassTinted", "Mat_TailRedLens"):
            m.surface_render_method = 'BLENDED'
            m.show_transparent_back = False
        if m.name == "Mat_ObsidianBlack":
            bsdf.inputs["Base Color"].default_value = (0.006, 0.008, 0.013, 1.0)
            bsdf.inputs["Metallic"].default_value = 0.24
            bsdf.inputs["Roughness"].default_value = 0.11
            if "Coat Weight" in bsdf.inputs:
                bsdf.inputs["Coat Weight"].default_value = 0.85
                bsdf.inputs["Coat Roughness"].default_value = 0.04
        elif m.name == "Mat_TireRubber":
            bsdf.inputs["Base Color"].default_value = (0.018, 0.020, 0.024, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.90
            bsdf.inputs["Metallic"].default_value = 0.0
        elif m.name == "Mat_GlassTinted":
            bsdf.inputs["Base Color"].default_value = (0.004, 0.006, 0.011, 1.0)
            bsdf.inputs["Alpha"].default_value = 0.78
        elif m.name == "Mat_GlassWindshield":
            bsdf.inputs["Base Color"].default_value = (0.005, 0.008, 0.014, 1.0)
            bsdf.inputs["Alpha"].default_value = 0.54
        elif m.name == "Mat_GlassClearLens":
            bsdf.inputs["Base Color"].default_value = (0.02, 0.03, 0.04, 1.0)
            bsdf.inputs["Alpha"].default_value = 0.13

    # Dark midnight-obsidian world matching dashboard card (#060a14)
    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.009, 0.015, 0.032, 1.0)
        bg.inputs["Strength"].default_value = 0.70

    # Seamless dark satin cockpit showroom floor
    bpy.ops.mesh.primitive_circle_add(vertices=96, radius=24.0, fill_type='NGON', location=(0, 0, -0.002))
    floor = bpy.context.active_object
    floor.name = "Studio_Floor"
    fmat = bpy.data.materials.new("Mat_StudioFloor")
    fmat.use_nodes = True
    fbsdf = next(n for n in fmat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    fbsdf.inputs["Base Color"].default_value = (0.008, 0.014, 0.028, 1.0)
    fbsdf.inputs["Roughness"].default_value = 0.62
    fbsdf.inputs["Metallic"].default_value = 0.08
    if "Specular IOR Level" in fbsdf.inputs:
        fbsdf.inputs["Specular IOR Level"].default_value = 0.22
    floor.data.materials.append(fmat)

    # Subtle glowing cyan telemetry turntable rings (matching dashboard aesthetic)
    ring_mat = bpy.data.materials.new("Mat_TurntableRing")
    ring_mat.use_nodes = True
    rbsdf = next(n for n in ring_mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    rbsdf.inputs["Base Color"].default_value = (0.02, 0.25, 0.45, 1.0)
    rbsdf.inputs["Emission Color"].default_value = (0.22, 0.74, 0.97, 1.0)
    rbsdf.inputs["Emission Strength"].default_value = 1.4
    ring_mat.surface_render_method = 'BLENDED'
    rbsdf.inputs["Alpha"].default_value = 0.35

    for idx, radius in enumerate((2.75, 3.35)):
        bpy.ops.mesh.primitive_torus_add(
            major_radius=radius, minor_radius=0.009,
            major_segments=96, minor_segments=8,
            location=(0, 0, 0.003)
        )
        rg = bpy.context.active_object
        rg.name = f"Turntable_Ring_{idx}"
        rg.scale.z = 0.25
        rg.data.materials.append(ring_mat)

    # Studio softbox lighting rig (smooth, balanced Infiniti showroom lighting without white blowout!)
    studio_lights = []
    light_specs = [
        ("Studio_Top",   (0.0,  0.0, 6.0),  560.0, 7.5, (0.90, 0.95, 1.00)),
        ("Studio_Key",   (5.0, -5.0, 3.6),  460.0, 5.5, (0.95, 0.98, 1.00)),
        ("Studio_Fill",  (-5.4,-2.8, 3.2),  320.0, 5.5, (0.64, 0.82, 1.00)),
        ("Studio_RimR",  (4.4,  5.2, 3.2),  440.0, 5.2, (0.78, 0.88, 1.00)),
        ("Studio_RimL",  (-4.4, 4.8, 3.0),  300.0, 5.0, (0.60, 0.76, 1.00)),
        ("Studio_Front", (0.0, -6.5, 2.1),  260.0, 4.8, (0.90, 0.95, 1.00)),
    ]
    for name, loc, energy, size, col in light_specs:
        ldata = bpy.data.lights.new(name, type='AREA')
        ldata.energy = energy
        ldata.size = size
        ldata.color = col
        lobj = bpy.data.objects.new(name, ldata)
        lobj.location = Vector(loc)
        d = Vector((0.0, 0.0, 0.62)) - lobj.location
        lobj.rotation_euler = d.to_track_quat('-Z', 'Y').to_euler()
        scene.collection.objects.link(lobj)
        studio_lights.append((lobj, energy))

    # Dynamic FX lights (OFF in base pass, switched ON during their dedicated light/door passes!)
    fx_lights = {}
    def add_fx_light(name, ltype, loc, target, energy, color, spot_deg=65.0, radius=0.18):
        ld = bpy.data.lights.new(name, type=ltype)
        ld.energy = 0.0
        ld.color = color
        ld.shadow_soft_size = radius
        if ltype == 'SPOT':
            ld.spot_size = math.radians(spot_deg)
            ld.spot_blend = 0.65
        lo = bpy.data.objects.new(name, ld)
        lo.location = Vector(loc)
        if target is not None:
            d = Vector(target) - lo.location
            lo.rotation_euler = d.to_track_quat('-Z', 'Y').to_euler()
        scene.collection.objects.link(lo)
        fx_lights[name] = (lo, energy)

    # Headlight low/high beam throw onto dark studio floor
    add_fx_light("FX_LowL",  'SPOT', ( 0.64, -2.18, 0.68), ( 0.55, -5.8, 0.0), 650.0, (0.76, 0.91, 1.00), 68.0, 0.14)
    add_fx_light("FX_LowR",  'SPOT', (-0.64, -2.18, 0.68), (-0.55, -5.8, 0.0), 650.0, (0.76, 0.91, 1.00), 68.0, 0.14)
    add_fx_light("FX_HighL", 'SPOT', ( 0.58, -2.20, 0.69), ( 0.40, -7.5, 0.1), 1600.0, (0.90, 0.96, 1.00), 76.0, 0.18)
    add_fx_light("FX_HighR", 'SPOT', (-0.58, -2.20, 0.69), (-0.40, -7.5, 0.1), 1600.0, (0.90, 0.96, 1.00), 76.0, 0.18)
    # Rear brake red bloom & reverse white bloom
    add_fx_light("FX_BrakeL", 'POINT', ( 0.58,  2.28, 0.85), None, 220.0, (1.00, 0.04, 0.02), radius=0.22)
    add_fx_light("FX_BrakeR", 'POINT', (-0.58,  2.28, 0.85), None, 220.0, (1.00, 0.04, 0.02), radius=0.22)
    add_fx_light("FX_RevL",   'POINT', ( 0.37,  2.25, 0.85), None, 130.0, (0.94, 0.97, 1.00), radius=0.12)
    add_fx_light("FX_RevR",   'POINT', (-0.37,  2.25, 0.85), None, 130.0, (0.94, 0.97, 1.00), radius=0.12)
    # Left & Right amber blinker blooms (front + mirror)
    add_fx_light("FX_TurnLF", 'POINT', ( 0.80, -1.85, 0.72), None, 140.0, (1.00, 0.42, 0.02), radius=0.14)
    add_fx_light("FX_TurnLM", 'POINT', ( 1.00, -0.58, 1.01), None,  65.0, (1.00, 0.42, 0.02), radius=0.08)
    add_fx_light("FX_TurnRF", 'POINT', (-0.80, -1.85, 0.72), None, 140.0, (1.00, 0.42, 0.02), radius=0.14)
    add_fx_light("FX_TurnRM", 'POINT', (-1.00, -0.58, 1.01), None,  65.0, (1.00, 0.42, 0.02), radius=0.08)
    # Warm cabin dome light when a door is open!
    add_fx_light("FX_Cabin",  'POINT', ( 0.00,  0.10, 1.18), None,  75.0, (1.00, 0.74, 0.38), radius=0.20)

    # Create camera
    cdata = bpy.data.cameras.new("SpriteCam")
    cam = bpy.data.objects.new("SpriteCam", cdata)
    scene.collection.objects.link(cam)
    scene.camera = cam

    return scene, cam, studio_lights, fx_lights, ring_mat


def set_mat_emissive(name, strength, color=None):
    m = bpy.data.materials.get(name)
    if not m or not m.use_nodes:
        return
    bsdf = next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if not bsdf:
        return
    if color is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*color, 1.0)
    if "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = strength


def set_all_lights_idle(studio_lights, fx_lights, ring_mat, studio_on=True):
    bg = bpy.context.scene.world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Strength"].default_value = 0.70 if studio_on else 0.0
    for lo, e in studio_lights:
        lo.data.energy = e if studio_on else 0.0
    for lo, _ in fx_lights.values():
        lo.data.energy = 0.0
    rbsdf = next(n for n in ring_mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    rbsdf.inputs["Emission Strength"].default_value = 1.4 if studio_on else 0.0

    # Reset all car light emissives
    set_mat_emissive("Mat_HeadlightDRL",  1.1 if studio_on else 0.0, (0.82, 0.93, 1.00))
    set_mat_emissive("Mat_HeadlightProj", 0.3 if studio_on else 0.0, (0.88, 0.95, 1.00))
    set_mat_emissive("Mat_FogLamp",       0.0, (0.85, 0.93, 1.00))
    set_mat_emissive("Mat_TailLED",       0.45 if studio_on else 0.0, (1.00, 0.02, 0.015))
    set_mat_emissive("Mat_TailRedLens",   0.12 if studio_on else 0.0, (0.75, 0.015, 0.015))
    set_mat_emissive("Mat_TailReverse",   0.0, (0.95, 0.97, 1.00))
    set_mat_emissive("Mat_TurnLeft",      0.0, (1.00, 0.44, 0.02))
    set_mat_emissive("Mat_TurnRight",     0.0, (1.00, 0.44, 0.02))
    set_mat_emissive("Mat_RearReflector", 0.08 if studio_on else 0.0, (0.45, 0.01, 0.01))


def reset_doors():
    for obj_name, _, _ in DOOR_ANGLES.values():
        obj = bpy.data.objects.get(obj_name)
        if obj:
            obj.rotation_mode = 'XYZ'
            obj.rotation_euler = (0.0, 0.0, 0.0)


def aim_camera(cam, loc, target, lens):
    cam.data.lens = lens
    cam.location = Vector(loc)
    d = Vector(target) - cam.location
    if abs(d.x) < 1e-4 and abs(d.y) < 1e-4:
        # Strict overhead top-down: orient car nose (-Y) pointing UP (+Y on screen -> right/up cleanly!)
        # Nose pointing UP on screen: camera -Z looks down, camera +Y aligns with -Y (nose UP!)
        cam.rotation_mode = 'XYZ'
        cam.rotation_euler = (0.0, 0.0, math.pi)
    else:
        cam.rotation_mode = 'XYZ'
        cam.rotation_euler = d.to_track_quat('-Z', 'Y').to_euler()
    bpy.context.view_layer.update()


def render_to_array(scene, tmp_png):
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.filepath = tmp_png
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(tmp_png, check_existing=False)
    arr = np.array(img.pixels[:], dtype=np.float32).reshape((RES_Y, RES_X, 4))
    bpy.data.images.remove(img)
    return arr


def save_array_as_file(arr, out_path, fmt='WEBP', quality=86):
    img = bpy.data.images.new("__tmp_save", width=RES_X, height=RES_Y, alpha=(fmt == 'PNG'))
    img.pixels.foreach_set(arr.astype(np.float32).ravel())
    scene = bpy.context.scene
    scene.render.image_settings.file_format = fmt
    scene.render.image_settings.color_mode = 'RGBA' if fmt == 'PNG' else 'RGB'
    scene.render.image_settings.quality = quality
    if fmt == 'PNG':
        scene.render.image_settings.compression = 90
    img.save_render(out_path, scene=scene)
    bpy.data.images.remove(img)


def make_diff_patch(base_arr, open_arr):
    """Extract a clean feathered transparent PNG containing ONLY the pixels changed by opening a door/trunk."""
    diff = np.max(np.abs(open_arr[:, :, :3] - base_arr[:, :, :3]), axis=2)
    mask = (diff > 0.032).astype(np.float32)

    # Dilate mask by 2 pixels for clean anti-aliased edge coverage
    for _ in range(2):
        padded = np.pad(mask, 1, mode='edge')
        mask = np.maximum.reduce([
            padded[1:-1, 1:-1], padded[:-2, 1:-1], padded[2:, 1:-1],
            padded[1:-1, :-2],  padded[1:-1, 2:],
            padded[:-2, :-2],   padded[:-2, 2:], padded[2:, :-2], padded[2:, 2:]
        ])

    # Smooth 2-pass box blur on alpha edge for zero hard cutout seams
    alpha = mask.copy()
    for _ in range(2):
        p = np.pad(alpha, 1, mode='edge')
        alpha = (p[1:-1,1:-1]*4 + p[:-2,1:-1] + p[2:,1:-1] + p[1:-1,:-2] + p[1:-1,2:]) / 8.0
    alpha = np.clip(alpha * 1.4, 0.0, 1.0)
    alpha[diff > 0.055] = 1.0
    alpha[alpha < 0.05] = 0.0

    out = open_arr.copy()
    out[:, :, 3] = alpha
    zero = (alpha == 0.0)
    out[zero, 0] = 0.0
    out[zero, 1] = 0.0
    out[zero, 2] = 0.0
    return out


def main():
    t_start = time.time()
    os.makedirs(OUT_DIR, exist_ok=True)
    tmp_png = os.path.join(OUT_DIR, "_tmp_render.png")

    # Optional CLI filter: --only hero,top  (regenerates just the specified camera angles fast!)
    only_angles = None
    if "--only" in sys.argv:
        idx = sys.argv.index("--only")
        if idx + 1 < len(sys.argv):
            only_angles = set(a.strip().lower() for a in sys.argv[idx + 1].split(",") if a.strip())

    scene, cam, studio_lights, fx_lights, ring_mat = setup_scene()
    total_files = 0
    total_bytes = 0

    for angle, spec in CAMERAS.items():
        if only_angles and angle not in only_angles:
            continue
        print(f"\n=== Rendering angle: {angle.upper()} ===")
        aim_camera(cam, spec["loc"], spec["target"], spec["lens"])

        # 1. Base Studio Car (doors closed, DRL idle)
        reset_doors()
        set_all_lights_idle(studio_lights, fx_lights, ring_mat, studio_on=True)
        base_arr = render_to_array(scene, tmp_png)
        base_path = os.path.join(OUT_DIR, f"{angle}_base.webp")
        save_array_as_file(base_arr, base_path, fmt='WEBP', quality=88)
        total_files += 1
        total_bytes += os.path.getsize(base_path)
        print(f"  [OK] {angle}_base.webp ({os.path.getsize(base_path)//1024} KB)")

        # 2. Door & Trunk Open Transparent Diff Patches
        for dkey in spec["doors"]:
            obj_name, axis, rad = DOOR_ANGLES[dkey]
            reset_doors()
            set_all_lights_idle(studio_lights, fx_lights, ring_mat, studio_on=True)
            obj = bpy.data.objects.get(obj_name)
            if not obj:
                continue
            obj.rotation_mode = 'XYZ'
            if axis == "Z":
                obj.rotation_euler = (0.0, 0.0, rad)
            elif axis == "X":
                obj.rotation_euler = (rad, 0.0, 0.0)
            # Warm cabin dome light when any passenger door opens
            if dkey != "trunk":
                lo, e = fx_lights["FX_Cabin"]
                lo.data.energy = e
            bpy.context.view_layer.update()

            open_arr = render_to_array(scene, tmp_png)
            patch = make_diff_patch(base_arr, open_arr)
            p_name = f"{angle}_{'trunk' if dkey == 'trunk' else 'door_' + dkey}.png"
            p_path = os.path.join(OUT_DIR, p_name)
            save_array_as_file(patch, p_path, fmt='PNG')
            total_files += 1
            total_bytes += os.path.getsize(p_path)
            print(f"  [OK] {p_name} ({os.path.getsize(p_path)//1024} KB)")

        # 3. Additive Light Glow Passes (pure black studio -> mix-blend-mode: screen!)
        reset_doors()
        for lkey in spec["lights"]:
            set_all_lights_idle(studio_lights, fx_lights, ring_mat, studio_on=False)
            if lkey == "lowbeam":
                set_mat_emissive("Mat_HeadlightDRL",  7.0, (0.85, 0.95, 1.00))
                set_mat_emissive("Mat_HeadlightProj", 14.0, (0.88, 0.96, 1.00))
                set_mat_emissive("Mat_FogLamp",       9.0, (0.86, 0.94, 1.00))
                for fn in ("FX_LowL", "FX_LowR"):
                    fx_lights[fn][0].data.energy = fx_lights[fn][1]
            elif lkey == "highbeam":
                set_mat_emissive("Mat_HeadlightDRL",  10.0, (0.90, 0.97, 1.00))
                set_mat_emissive("Mat_HeadlightProj", 24.0, (0.95, 0.98, 1.00))
                set_mat_emissive("Mat_FogLamp",       11.0, (0.90, 0.96, 1.00))
                for fn in ("FX_HighL", "FX_HighR"):
                    fx_lights[fn][0].data.energy = fx_lights[fn][1]
            elif lkey == "brake":
                set_mat_emissive("Mat_TailLED",       18.0, (1.00, 0.02, 0.015))
                set_mat_emissive("Mat_TailRedLens",    4.2, (0.95, 0.015, 0.015))
                for fn in ("FX_BrakeL", "FX_BrakeR"):
                    fx_lights[fn][0].data.energy = fx_lights[fn][1]
            elif lkey == "reverse":
                set_mat_emissive("Mat_TailReverse",   16.0, (0.96, 0.98, 1.00))
                for fn in ("FX_RevL", "FX_RevR"):
                    fx_lights[fn][0].data.energy = fx_lights[fn][1]
            elif lkey == "turn_l":
                set_mat_emissive("Mat_TurnLeft",      18.0, (1.00, 0.45, 0.02))
                for fn in ("FX_TurnLF", "FX_TurnLM"):
                    fx_lights[fn][0].data.energy = fx_lights[fn][1]
            elif lkey == "turn_r":
                set_mat_emissive("Mat_TurnRight",     18.0, (1.00, 0.45, 0.02))
                for fn in ("FX_TurnRF", "FX_TurnRM"):
                    fx_lights[fn][0].data.energy = fx_lights[fn][1]

            bpy.context.view_layer.update()
            l_arr = render_to_array(scene, tmp_png)
            # Crush tiny dark noise (< 0.012) to pure 0.0 so screen-blend never lifts background blacks
            l_arr[:, :, :3] = np.where(l_arr[:, :, :3] < 0.012, 0.0, l_arr[:, :, :3])
            l_name = f"{angle}_{lkey}.webp"
            l_path = os.path.join(OUT_DIR, l_name)
            save_array_as_file(l_arr, l_path, fmt='WEBP', quality=86)
            total_files += 1
            total_bytes += os.path.getsize(l_path)
            print(f"  [OK] {l_name} ({os.path.getsize(l_path)//1024} KB)")

    if os.path.exists(tmp_png):
        os.remove(tmp_png)

    elapsed = time.time() - t_start
    print(f"\n=== DONE: {total_files} sprite layers generated ({total_bytes/1024:.0f} KB total) in {elapsed:.1f}s ===")


if __name__ == "__main__":
    main()
