"""
2012 Infiniti M37 / Q70 (Y51) Obsidian Black — UHD 1.07M-Poly Studio Sprite Generator
=====================================================================================
Renders Full-HD 1920x1080 automotive studio sprites directly from the FULL-RES
1,079,017-polygon Obsidian Black Blender master (.blend) using Blender 5.3 GPU
acceleration (BLENDER_EEVEE on Vulkan) with:
  - Procedural Automotive Studio Softbox HDRI World (liquid Obsidian Black clearcoat)
  - Seamless Cyclorama Floor (smooth radial falloff into #040812, zero horizon line)
  - Blender 5.3 Compositor Fog Glow Bloom + multi-scale optical flare
  - Complete Door/Window/Chrome/B-Pillar/Trunk/Inner-Taillight Rigging
  - Front-Wheel Steering Rig (WheelPivot_FL/FR at +/-22 deg)
  - Halo-Free Anti-Aliased 3D Silhouette + Darkening-Only Contact Shadow Patches
  - Native RGBA WebP patches + strictly partitioned screen-blended light passes

Usage:
  Full render (all 4 angles, ~73 sprites):
    "C:\\Program Files\\Blender Foundation\\Blender 5.3\\blender.exe" --background --python blender/render_car_sprites.py
  Filtered render:
    "C:\\Program Files\\Blender Foundation\\Blender 5.3\\blender.exe" --background --python blender/render_car_sprites.py -- --only hero,front --samples 24
"""

import argparse
import os
import sys
import math
import time
import bpy
import bmesh
import gpu
import numpy as np
from mathutils import Vector

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

# ---------------- Configuration ----------------
SCRIPT_DIR   = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR     = os.path.dirname(SCRIPT_DIR)
MASTER_BLEND = r"C:\Users\Sayed Ali\Downloads\Infiniti Q70 Hybrid L (Y51) 2015\Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend"
GLB_FALLBACK = os.path.join(ROOT_DIR, "assets", "infiniti_m37_y51.glb")
OUT_DIR      = os.path.join(ROOT_DIR, "assets", "sprites")

RES_X = 1920
RES_Y = 1080
EEVEE_SAMPLES = 24
LIGHT_SAMPLES = 16
MASK_SAMPLES  = 6
Z_SHIFT = 0.010

# Front wheel steering pivots (after Z_SHIFT = 0.010)
WHEEL_PIVOTS = {
    "WheelPivot_FL": Vector(( 0.7014, -1.5130, 0.3306)),
    "WheelPivot_FR": Vector((-0.7014, -1.5130, 0.3306)),
}
STEER_ANGLES = {
    "steer_l":  0.349,   # +20 deg around +Z (turns front toward +X = driver left, clean arch clearance)
    "steer_r": -0.349,   # -20 deg around +Z (turns front toward -X = passenger right, clean arch clearance)
}

# Camera presets (Blender Z-up: +X = Driver Left, -Y = Front, +Z = Up)
CAMERAS = {
    "hero": {
        "loc":       (4.05, -4.75, 1.48),
        "target":    (0.00, -0.05, 0.58),
        "lens":      47.0,
        "steer":     ["steer_l", "steer_r"],
        "door_sets": [["fl"], ["fr"], ["rl"], ["rr"], ["fl", "rl"], ["fr", "rr"], ["trunk"]],
        "lights":    ["parking", "lowbeam", "highbeam", "brake", "turn_l", "turn_l_door", "turn_r", "turn_r_door"],
    },
    "front": {
        "loc":       (1.35, -5.20, 1.18),
        "target":    (0.00, -0.15, 0.56),
        "lens":      47.0,
        "steer":     ["steer_l", "steer_r"],
        "door_sets": [["fl"], ["fr"], ["rl"], ["rr"], ["fl", "rl"], ["fr", "rr"]],
        "lights":    ["parking", "lowbeam", "highbeam", "turn_l", "turn_l_door", "turn_r", "turn_r_door"],
    },
    "rear": {
        "loc":       (3.95,  4.75, 1.50),
        "target":    (0.00,  0.04, 0.62),
        "lens":      47.0,
        "steer":     ["steer_l", "steer_r"],
        "door_sets": [["fl"], ["fr"], ["rl"], ["rr"], ["fl", "rl"], ["fr", "rr"], ["trunk"]],
        "lights":    ["parking", "parking_trunk", "brake", "brake_trunk", "reverse", "reverse_trunk", "turn_l", "turn_l_door", "turn_r"],
    },
    "top": {
        "loc":       (0.00, -0.02, 11.20),
        "target":    (0.00, -0.02,  0.40),
        "lens":      40.0,
        "steer":     ["steer_l", "steer_r"],
        "door_sets": [["fl"], ["fr"], ["rl"], ["rr"], ["trunk"]],
        "lights":    ["parking", "parking_trunk", "lowbeam", "highbeam", "brake", "brake_trunk", "reverse", "reverse_trunk", "turn_l", "turn_l_door", "turn_r", "turn_r_door"],
    },
}

DOOR_PIVOTS = {
    "Door_FL":   Vector(( 0.80, -0.95, 0.65)),
    "Door_FR":   Vector((-0.80, -0.95, 0.65)),
    "Door_RL":   Vector(( 0.81,  0.10, 0.66)),
    "Door_RR":   Vector((-0.81,  0.10, 0.66)),
    "Trunk_Lid": Vector(( 0.00,  1.68, 1.07)),
}

DOOR_ANGLES = {
    "fl":    ("Door_FL",   "Z", -0.82),
    "fr":    ("Door_FR",   "Z",  0.82),
    "rl":    ("Door_RL",   "Z", -0.82),
    "rr":    ("Door_RR",   "Z",  0.82),
    "trunk": ("Trunk_Lid", "X",  0.74),
}

ALL_RIG_PIVOTS = list(DOOR_PIVOTS.keys()) + list(WHEEL_PIVOTS.keys())


def expected_manifest():
    """Return exact set of sprite filenames expected for all 4 camera angles."""
    names = set()
    for angle, spec in CAMERAS.items():
        names.add(f"{angle}_base.webp")
        for skey in spec["steer"]:
            names.add(f"{angle}_{skey}.webp")
        for dkeys in spec["door_sets"]:
            if dkeys == ["trunk"]:
                names.add(f"{angle}_trunk.webp")
            else:
                names.add(f"{angle}_door_{'_'.join(dkeys)}.webp")
        for lkey in spec["lights"]:
            names.add(f"{angle}_{lkey}.webp")
    return names


def route_island_master(obj_name, xmin, xmax, ymin, ymax, zmin, zmax, comp_mats):
    """Route islands from full-res 1.07M-poly master model_0..model_17 to Door/Trunk/Wheel objects."""
    cx = 0.5 * (xmin + xmax)
    cy = 0.5 * (ymin + ymax)
    cz = 0.5 * (zmin + zmax)
    sy = ymax - ymin

    # 1. Front-wheel steering assemblies (exclude static model_14 arch & model_17 underbody)
    if obj_name in ("model_3", "model_4", "model_6", "model_7", "model_11", "model_13", "model_15", "model_16"):
        if abs(cx) > 0.56 and ymin >= -1.86 and ymax <= -1.16 and zmax < 0.66:
            # Exclude static model_15 fender arch lip (pure Mat_ObsidianBlack)
            if any(m in ("Mat_TireRubber", "Mat_AlloyGunmetal", "Mat_BrakeRotor", "Mat_Chrome") for m in comp_mats):
                return "WheelPivot_FL" if cx > 0 else "WheelPivot_FR"
    if obj_name == "model_17" and "Mat_AkebonoCaliper" in comp_mats:
        if abs(cx) > 0.56 and ymin >= -1.86 and ymax <= -1.16 and zmax < 0.66:
            return "WheelPivot_FL" if cx > 0 else "WheelPivot_FR"

    # 2. Door window glass, upper/beltline chrome & B/C-pillar sash trim
    if obj_name == "model_15":
        # Rear door lower/mid panel (zmin > 0.30 excludes static lower rocker sill at z=0.21..0.25)
        if abs(cx) > 0.68 and ymin > 0.07 and ymax < 1.18 and zmin > 0.30 and zmax < 1.07:
            return "Door_RL" if cx > 0 else "Door_RR"
        # Front door window glass + upper/beltline chrome (including mirror-corner A-pillar chrome y=-0.82..-0.60)
        if abs(cx) > 0.54 and ymin > -0.84 and ymax < 0.18 and zmin > 0.91 and sy < 0.85:
            return "Door_FL" if cx > 0 else "Door_FR"
        # Rear door window glass + upper chrome
        if abs(cx) > 0.54 and ymin > 0.19 and ymax < 1.01 and zmin > 0.94 and sy < 0.85:
            return "Door_RL" if cx > 0 else "Door_RR"
        # B-pillar bridging chrome if not already split per-face
        if abs(cx) > 0.54 and ymin > 0.01 and ymax < 0.22 and zmin > 1.30:
            return "Door_FL" if (cy < 0.13 and cx > 0) else ("Door_FR" if cy < 0.13 else ("Door_RL" if cx > 0 else "Door_RR"))

    if obj_name == "model_16":
        # Front door main body & beltline (keep HYBRID fender badge y < -0.99 in STATIC!)
        if abs(cx) > 0.71 and ymin > -0.99 and ymax < 0.16 and zmin > 0.28 and zmax < 0.99:
            return "Door_FL" if cx > 0 else "Door_FR"
        # Front door chrome handle
        if abs(cx) > 0.78 and ymin > -0.20 and ymax < 0.11 and 0.79 < cz < 0.89:
            return "Door_FL" if cx > 0 else "Door_FR"
        # Rear door chrome handle
        if abs(cx) > 0.77 and ymin > 0.79 and ymax < 1.09 and 0.82 < cz < 0.92:
            return "Door_RL" if cx > 0 else "Door_RR"
        # Side mirror housing, glass & trim
        if abs(cx) > 0.74 and ymin > -0.71 and ymax < -0.49 and 0.93 < cz < 1.12:
            return "Door_FL" if cx > 0 else "Door_FR"
        # Front door B-pillar sash
        if "Mat_GlossBlackTrim" in comp_mats and abs(cx) > 0.55 and ymin > 0.04 and ymax < 0.15 and zmin > 0.96 and zmax < 1.32:
            return "Door_FL" if cx > 0 else "Door_FR"
        # Rear door B-pillar sash
        if "Mat_GlossBlackTrim" in comp_mats and abs(cx) > 0.55 and ymin > 0.12 and ymax < 0.27 and zmin > 0.96 and zmax < 1.32:
            return "Door_RL" if cx > 0 else "Door_RR"
        # Rear door C-divider gloss-black sash
        if "Mat_GlossBlackTrim" in comp_mats and abs(cx) > 0.57 and ymin > 0.92 and ymax < 1.10 and zmin > 1.00 and zmax < 1.28:
            return "Door_RL" if cx > 0 else "Door_RR"
        # Trunk lid + trunk inner taillights/reverse lamps (keep outer taillight |x| >= 0.545 in STATIC)
        if any(m in ("Mat_TailLED", "Mat_TailReverse") for m in comp_mats):
            if xmax < 0.545 and xmin > -0.545 and ymin > 1.88 and 0.76 < cz < 0.96:
                return "Trunk_Lid"
        elif abs(cx) < 0.62 and xmax < 0.62 and xmin > -0.62 and ymin > 1.66 and zmin > 0.61 and zmax < 1.12:
            return "Trunk_Lid"

    if obj_name == "model_13":
        if abs(cx) > 0.84 and ymin > -0.69 and ymax < -0.49 and 0.95 < cz < 1.08:
            return "Door_FL" if cx > 0 else "Door_FR"
        if xmax < 0.545 and xmin > -0.545 and ymin > 1.88 and 0.76 < cz < 0.96:
            return "Trunk_Lid"

    if obj_name == "model_14":
        if sy < 0.30 and abs(cx) > 0.65 and ymin > -0.82 and ymax < -0.48 and 0.91 < cz < 1.12:
            return "Door_FL" if cx > 0 else "Door_FR"
        if xmax < 0.545 and xmin > -0.545 and sy < 0.25 and ymin > 1.88 and 0.76 < cz < 0.96:
            return "Trunk_Lid"

    if obj_name == "model_17":
        if xmax < 0.48 and xmin > -0.48 and ymin > 2.08 and 0.64 < cz < 1.03:
            return "Trunk_Lid"

    if obj_name in ("model_1", "model_5", "model_10", "model_11"):
        if xmax < 0.545 and xmin > -0.545 and ymin > 1.88 and 0.76 < cz < 0.96:
            return "Trunk_Lid"

    return "STATIC"


def ensure_turn_materials():
    """Create independent Left/Right amber turn signal materials."""
    def mk_turn(name):
        m = bpy.data.materials.get(name)
        if not m:
            m = bpy.data.materials.new(name)
            m.use_nodes = True
        bsdf = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        bsdf.inputs["Base Color"].default_value = (0.85, 0.32, 0.02, 1.0)
        bsdf.inputs["Metallic"].default_value = 0.1
        bsdf.inputs["Roughness"].default_value = 0.10
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = 1.0
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = (1.0, 0.44, 0.02, 1.0)
            bsdf.inputs["Emission Strength"].default_value = 0.0
        return m
    return mk_turn("Mat_TurnLeft"), mk_turn("Mat_TurnRight")


def rig_fullres_master_doors():
    """Non-destructively split doors, trunk, and front steering wheels from the 1.07M-poly master."""
    t0 = time.time()
    mat_tl, mat_tr = ensure_turn_materials()

    # Remove original Studio collection objects so we install our UHD Studio Rig cleanly
    for o in list(bpy.data.objects):
        if not o.name.startswith("model_"):
            bpy.data.objects.remove(o, do_unlink=True)

    # Shift all static meshes up by Z_SHIFT so tires sit flush on Z=0
    for i in range(18):
        o = bpy.data.objects.get(f"model_{i}")
        if o:
            o.location.z += Z_SHIFT
    bpy.context.view_layer.update()

    # 1. Split Left/Right turn signal faces (front corners, mirrors, AND rear indicator cluster!)
    turn_targets = ("model_1", "model_5", "model_9", "model_10", "model_11", "model_12", "model_13", "model_14")
    for oname in turn_targets:
        o = bpy.data.objects.get(oname)
        if not o or o.type != 'MESH':
            continue
        mnames = [m.name if m else "" for m in o.data.materials]
        if "Mat_TurnLeft" not in mnames:
            o.data.materials.append(mat_tl)
            mnames.append("Mat_TurnLeft")
        if "Mat_TurnRight" not in mnames:
            o.data.materials.append(mat_tr)
            mnames.append("Mat_TurnRight")
        idx_tl = mnames.index("Mat_TurnLeft")
        idx_tr = mnames.index("Mat_TurnRight")
        mw = o.matrix_world
        for p in o.data.polygons:
            cur = mnames[p.material_index] if p.material_index < len(mnames) else ""
            c = mw @ p.center
            is_front_turn = (oname in ("model_9", "model_12") and cur == "Mat_AmberReflector")
            is_mirror_rep = (
                oname == "model_13"
                and abs(c.x) > 0.85
                and -0.68 < c.y < -0.50
                and 0.96 < c.z < 1.07
                and cur in ("Mat_HeadlightDRL", "Mat_GlassClearLens", "Mat_AmberReflector")
            )
            is_rear_turn = (
                c.y > 1.85
                and 0.55 <= abs(c.x) <= 0.74
                and 0.75 <= c.z <= 0.84
                and cur in ("Mat_TailLED", "Mat_TailRedLens", "Mat_TailReverse")
            )
            if is_front_turn or is_mirror_rep or is_rear_turn:
                p.material_index = idx_tl if c.x > 0 else idx_tr

    # 2. Build bmesh buckets for the 5 door/trunk assemblies + 2 front wheel steering pivots
    pivots_all = {**DOOR_PIVOTS, **WHEEL_PIVOTS}
    buckets = {k: bmesh.new() for k in pivots_all.keys()}
    bucket_mats = {k: [] for k in pivots_all.keys()}
    bucket_mat_map = {k: {} for k in pivots_all.keys()}

    def get_bmat_idx(bname, mat):
        mkey = mat.name if mat else "Mat_ObsidianBlack"
        mm = bucket_mat_map[bname]
        if mkey not in mm:
            mm[mkey] = len(bucket_mats[bname])
            bucket_mats[bname].append(mat)
        return mm[mkey]

    def copy_faces_to_bucket(bname, comp_faces, src_mats, mw):
        tbm = buckets[bname]
        vmap = {}
        for cf in comp_faces:
            mat = src_mats[cf.material_index] if cf.material_index < len(src_mats) else None
            midx = get_bmat_idx(bname, mat)
            nvs = []
            for v in cf.verts:
                nv = vmap.get(v.index)
                if nv is None:
                    nv = tbm.verts.new(mw @ v.co)
                    vmap[v.index] = nv
                nvs.append(nv)
            try:
                nf = tbm.faces.new(nvs)
                nf.material_index = midx
                nf.smooth = cf.smooth
            except ValueError:
                pass

    split_sources = (
        "model_1", "model_3", "model_4", "model_5", "model_6", "model_7",
        "model_10", "model_11", "model_13", "model_14", "model_15", "model_16", "model_17"
    )
    for oname in split_sources:
        o = bpy.data.objects.get(oname)
        if not o or o.type != 'MESH':
            continue
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        mw = o.matrix_world

        visited = set()
        moved_faces = []
        src_mats = list(o.data.materials)

        for f in bm.faces:
            if f.index in visited:
                continue
            stack = [f]
            visited.add(f.index)
            comp = []
            while stack:
                cur = stack.pop()
                comp.append(cur)
                for v in cur.verts:
                    for nf in v.link_faces:
                        if nf.index not in visited:
                            visited.add(nf.index)
                            stack.append(nf)

            xs, ys, zs = [], [], []
            comp_mats = set()
            for cf in comp:
                m = src_mats[cf.material_index] if cf.material_index < len(src_mats) else None
                comp_mats.add(m.name if m else "")
                for v in cf.verts:
                    wc = mw @ v.co
                    xs.append(wc.x); ys.append(wc.y); zs.append(wc.z)
            xmin, xmax = min(xs), max(xs)
            ymin, ymax = min(ys), max(ys)
            zmin, zmax = min(zs), max(zs)

            # Special per-face split across y=0.13 for B-pillar bridging trim in model_15/model_16
            if (
                oname in ("model_15", "model_16")
                and 0.5 * (xmin + xmax) != 0.0
                and abs(0.5 * (xmin + xmax)) > 0.54
                and 0.00 < ymin < 0.14
                and 0.14 < ymax < 0.24
                and zmin > 0.95
                and any(m in ("Mat_Chrome", "Mat_GlossBlackTrim") for m in comp_mats)
            ):
                side_front = "Door_FL" if (xmin + xmax) > 0 else "Door_FR"
                side_rear  = "Door_RL" if (xmin + xmax) > 0 else "Door_RR"
                front_faces, rear_faces = [], []
                for cf in comp:
                    cy_f = (mw @ cf.calc_center_median()).y
                    (front_faces if cy_f < 0.13 else rear_faces).append(cf)
                if front_faces:
                    copy_faces_to_bucket(side_front, front_faces, src_mats, mw)
                    moved_faces.extend(front_faces)
                if rear_faces:
                    copy_faces_to_bucket(side_rear, rear_faces, src_mats, mw)
                    moved_faces.extend(rear_faces)
                continue

            bname = route_island_master(oname, xmin, xmax, ymin, ymax, zmin, zmax, comp_mats)
            if bname == "STATIC":
                continue

            copy_faces_to_bucket(bname, comp, src_mats, mw)
            moved_faces.extend(comp)

        if moved_faces:
            bmesh.ops.delete(bm, geom=moved_faces, context='FACES')
            bm.to_mesh(o.data)
            o.data.update()
        bm.free()

    # Create pivoted full-res Door_FL/FR/RL/RR, Trunk_Lid, and WheelPivot_FL/FR objects
    scene = bpy.context.scene
    for bname, bm in buckets.items():
        piv = pivots_all[bname]
        for v in bm.verts:
            v.co -= piv
        mesh = bpy.data.meshes.new(bname + "_FullRes")
        bm.to_mesh(mesh)
        bm.free()
        for m in bucket_mats[bname]:
            mesh.materials.append(m)
        for p in mesh.polygons:
            p.use_smooth = True
        mesh.update()
        obj = bpy.data.objects.new(bname, mesh)
        obj.location = piv
        scene.collection.objects.link(obj)
        print(f"  [RIG] {bname}: {len(mesh.polygons)} full-res polys")

    print(f"[RIG] Full-res 1.07M-poly master rigged in {time.time()-t0:.1f}s")


def build_uhd_studio_world(scene):
    """Build procedural Automotive Cyclorama Studio HDRI World for liquid Obsidian Black clearcoat."""
    world = bpy.data.worlds.new("UHD_AutoStudio_World")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg  = nt.nodes.new("ShaderNodeBackground")
    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tex_coord.outputs["Generated"], sep.inputs["Vector"])

    abs_x = nt.nodes.new("ShaderNodeMath"); abs_x.operation = 'ABSOLUTE'
    nt.links.new(sep.outputs["X"], abs_x.inputs[0])

    z_top = nt.nodes.new("ShaderNodeMapRange"); z_top.clamp = True; z_top.interpolation_type = 'SMOOTHSTEP'
    z_top.inputs["From Min"].default_value = 0.52; z_top.inputs["From Max"].default_value = 0.82
    nt.links.new(sep.outputs["Z"], z_top.inputs["Value"])

    x_top = nt.nodes.new("ShaderNodeMapRange"); x_top.clamp = True; x_top.interpolation_type = 'SMOOTHSTEP'
    x_top.inputs["From Min"].default_value = 0.14; x_top.inputs["From Max"].default_value = 0.42
    x_top.inputs["To Min"].default_value = 1.0; x_top.inputs["To Max"].default_value = 0.0
    nt.links.new(abs_x.outputs["Value"], x_top.inputs["Value"])

    top_mask = nt.nodes.new("ShaderNodeMath"); top_mask.operation = 'MULTIPLY'
    nt.links.new(z_top.outputs["Result"], top_mask.inputs[0])
    nt.links.new(x_top.outputs["Result"], top_mask.inputs[1])

    z_side_lo = nt.nodes.new("ShaderNodeMapRange"); z_side_lo.clamp = True; z_side_lo.interpolation_type = 'SMOOTHSTEP'
    z_side_lo.inputs["From Min"].default_value = 0.04; z_side_lo.inputs["From Max"].default_value = 0.14
    nt.links.new(sep.outputs["Z"], z_side_lo.inputs["Value"])

    z_side_hi = nt.nodes.new("ShaderNodeMapRange"); z_side_hi.clamp = True; z_side_hi.interpolation_type = 'SMOOTHSTEP'
    z_side_hi.inputs["From Min"].default_value = 0.18; z_side_hi.inputs["From Max"].default_value = 0.34
    z_side_hi.inputs["To Min"].default_value = 1.0; z_side_hi.inputs["To Max"].default_value = 0.0
    nt.links.new(sep.outputs["Z"], z_side_hi.inputs["Value"])

    side_mask = nt.nodes.new("ShaderNodeMath"); side_mask.operation = 'MULTIPLY'
    nt.links.new(z_side_lo.outputs["Result"], side_mask.inputs[0])
    nt.links.new(z_side_hi.outputs["Result"], side_mask.inputs[1])

    mix1 = nt.nodes.new("ShaderNodeMix"); mix1.data_type = 'RGBA'
    mix1.inputs["A"].default_value = (0.010, 0.016, 0.032, 1.0)
    mix1.inputs["B"].default_value = (0.55, 0.72, 0.96, 1.0)
    nt.links.new(side_mask.outputs["Value"], mix1.inputs["Factor"])

    mix2 = nt.nodes.new("ShaderNodeMix"); mix2.data_type = 'RGBA'
    mix2.inputs["B"].default_value = (1.55, 1.65, 1.80, 1.0)
    nt.links.new(top_mask.outputs["Value"], mix2.inputs["Factor"])
    nt.links.new(mix1.outputs["Result"], mix2.inputs["A"])

    # Camera rays see #040812-matched dark navy while reflections see full softbox HDRI
    lp = nt.nodes.new("ShaderNodeLightPath")
    bg_cam = nt.nodes.new("ShaderNodeBackground")
    bg_cam.inputs["Color"].default_value = (0.0040, 0.0072, 0.0155, 1.0)
    bg_cam.inputs["Strength"].default_value = 1.0

    bg.inputs["Strength"].default_value = 1.15
    nt.links.new(mix2.outputs["Result"], bg.inputs["Color"])

    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Camera Ray"], mix_sh.inputs["Fac"])
    nt.links.new(bg.outputs["Background"], mix_sh.inputs[1])
    nt.links.new(bg_cam.outputs["Background"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])

    return bg, bg_cam


def setup_compositor_bloom(scene):
    """Enable optical Fog Glow bloom in Blender 5.3 compositor (socket-based Glare API)."""
    scene.use_nodes = True
    nt = getattr(scene, "compositing_node_group", None) or getattr(scene, "node_tree", None)
    if nt is None:
        nt = bpy.data.node_groups.new("UHD_Bloom_Comp", 'CompositorNodeTree')
        scene.compositing_node_group = nt
    nt.nodes.clear()

    rl = nt.nodes.new("CompositorNodeRLayers")
    glare = nt.nodes.new("CompositorNodeGlare")
    if "Type" in glare.inputs:
        glare.inputs["Type"].default_value = 'Fog Glow'
    if "Quality" in glare.inputs:
        glare.inputs["Quality"].default_value = 'High'
    if "Threshold" in glare.inputs:
        glare.inputs["Threshold"].default_value = 1.1
    if "Size" in glare.inputs:
        glare.inputs["Size"].default_value = 0.7
    if "Strength" in glare.inputs:
        glare.inputs["Strength"].default_value = 0.85

    comp = None
    for ntype in ("CompositorNodeComposite", "NodeGroupOutput"):
        try:
            comp = nt.nodes.new(ntype)
            break
        except Exception:
            pass
    if comp is None:
        raise RuntimeError("No compositor output node type available")

    nt.links.new(rl.outputs["Image"], glare.inputs["Image"])
    if len(comp.inputs) == 0 and hasattr(nt, "interface"):
        nt.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')
    nt.links.new(glare.outputs["Image"], comp.inputs[0])
    print("[BLOOM] Blender 5.3 CompositorNodeGlare (Fog Glow, High, Thr=1.1, Size=0.7, Str=0.85) active")
    return glare


def setup_scene():
    # Initialize GPU & verify Vulkan Intel Iris Xe backend
    try:
        gpu.init()
        print(f"[GPU] {gpu.platform.vendor_get()} | {gpu.platform.renderer_get()} | {gpu.platform.backend_type_get()}")
    except Exception as e:
        print(f"[WARN] gpu.init() failed: {e}")

    prefs = bpy.context.preferences
    if hasattr(prefs.system, "gpu_backend"):
        try:
            prefs.system.gpu_backend = 'VULKAN'
        except Exception:
            pass
    if hasattr(prefs.system, "use_gpu_subdivision"):
        prefs.system.use_gpu_subdivision = True

    if os.path.exists(MASTER_BLEND):
        print(f"[LOAD] Opening FULL-RES 1.07M-poly master (read-only): {MASTER_BLEND}")
        bpy.ops.wm.open_mainfile(filepath=MASTER_BLEND)
        rig_fullres_master_doors()
    else:
        print(f"[LOAD] Fallback to GLB: {GLB_FALLBACK}")
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=GLB_FALLBACK)

    scene = bpy.context.scene
    for eng in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            scene.render.engine = eng
            break
        except Exception:
            pass
    print(f"[ENGINE] Render engine: {scene.render.engine} | gpu_subdiv={getattr(prefs.system, 'use_gpu_subdivision', None)}")

    scene.render.resolution_x = RES_X
    scene.render.resolution_y = RES_Y
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'

    if hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = EEVEE_SAMPLES
        if hasattr(scene.eevee, "use_taa_reprojection"):
            scene.eevee.use_taa_reprojection = False
        if hasattr(scene.eevee, "use_raytracing"):
            scene.eevee.use_raytracing = False

    scene.view_settings.view_transform = 'AgX'
    try:
        scene.view_settings.look = 'AgX - Punchy'
    except Exception:
        pass
    scene.view_settings.exposure = 0.12

    # Fine-tune Obsidian Black & optics for UHD studio clarity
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
            bsdf.inputs["Base Color"].default_value = (0.004, 0.006, 0.011, 1.0)
            bsdf.inputs["Metallic"].default_value = 0.25
            if "Coat Weight" in bsdf.inputs:
                bsdf.inputs["Coat Weight"].default_value = 1.0
                bsdf.inputs["Coat Roughness"].default_value = 0.025
        elif m.name == "Mat_TireRubber":
            bsdf.inputs["Base Color"].default_value = (0.015, 0.017, 0.020, 1.0)
            bsdf.inputs["Metallic"].default_value = 0.0
            if not bsdf.inputs["Roughness"].is_linked:
                bsdf.inputs["Roughness"].default_value = 0.90

    bg_env, bg_cam = build_uhd_studio_world(scene)
    glare_node = setup_compositor_bloom(scene)

    # Seamless cyclorama showroom floor with smooth radial falloff into #040812 (zero horizon line!)
    bpy.ops.mesh.primitive_circle_add(vertices=128, radius=32.0, fill_type='NGON', location=(0, 0, -0.002))
    floor = bpy.context.active_object
    floor.name = "UHD_Studio_Floor"
    fmat = bpy.data.materials.new("Mat_UHDFloor")
    fmat.use_nodes = True
    fnt = fmat.node_tree
    fnt.nodes.clear()
    f_out = fnt.nodes.new("ShaderNodeOutputMaterial")
    fbsdf = fnt.nodes.new("ShaderNodeBsdfPrincipled")
    fbsdf.inputs["Roughness"].default_value = 0.48

    ftex = fnt.nodes.new("ShaderNodeTexCoord")
    flen = fnt.nodes.new("ShaderNodeVectorMath")
    flen.operation = 'LENGTH'
    fnt.links.new(ftex.outputs["Object"], flen.inputs[0])

    frange = fnt.nodes.new("ShaderNodeMapRange")
    frange.clamp = True
    frange.interpolation_type = 'SMOOTHSTEP'
    frange.inputs["From Min"].default_value = 3.8
    frange.inputs["From Max"].default_value = 14.0
    frange.inputs["To Min"].default_value = 0.0
    frange.inputs["To Max"].default_value = 1.0
    fnt.links.new(flen.outputs["Value"], frange.inputs["Value"])

    fmix_col = fnt.nodes.new("ShaderNodeMix")
    fmix_col.data_type = 'RGBA'
    fmix_col.inputs["A"].default_value = (0.007, 0.012, 0.024, 1.0)
    fmix_col.inputs["B"].default_value = (0.004, 0.007, 0.014, 1.0)
    fnt.links.new(frange.outputs["Result"], fmix_col.inputs["Factor"])
    fnt.links.new(fmix_col.outputs["Result"], fbsdf.inputs["Base Color"])

    if "Specular IOR Level" in fbsdf.inputs:
        fspec = fnt.nodes.new("ShaderNodeMapRange")
        fspec.clamp = True
        fspec.interpolation_type = 'SMOOTHSTEP'
        fspec.inputs["From Min"].default_value = 3.8
        fspec.inputs["From Max"].default_value = 14.0
        fspec.inputs["To Min"].default_value = 0.28
        fspec.inputs["To Max"].default_value = 0.0
        fnt.links.new(flen.outputs["Value"], fspec.inputs["Value"])
        fnt.links.new(fspec.outputs["Result"], fbsdf.inputs["Specular IOR Level"])

    fmet = fnt.nodes.new("ShaderNodeMapRange")
    fmet.clamp = True
    fmet.interpolation_type = 'SMOOTHSTEP'
    fmet.inputs["From Min"].default_value = 3.8
    fmet.inputs["From Max"].default_value = 14.0
    fmet.inputs["To Min"].default_value = 0.12
    fmet.inputs["To Max"].default_value = 0.0
    fnt.links.new(flen.outputs["Value"], fmet.inputs["Value"])
    fnt.links.new(fmet.outputs["Result"], fbsdf.inputs["Metallic"])

    # Blend outer floor into #040812-matched background emission just outside turntable rings (3.4..6.4)
    fem = fnt.nodes.new("ShaderNodeEmission")
    fem.inputs["Color"].default_value = (0.0040, 0.0072, 0.0155, 1.0)
    fem.inputs["Strength"].default_value = 1.0
    frange_em = fnt.nodes.new("ShaderNodeMapRange")
    frange_em.clamp = True
    frange_em.interpolation_type = 'SMOOTHSTEP'
    frange_em.inputs["From Min"].default_value = 3.4
    frange_em.inputs["From Max"].default_value = 6.4
    frange_em.inputs["To Min"].default_value = 0.0
    frange_em.inputs["To Max"].default_value = 1.0
    fnt.links.new(flen.outputs["Value"], frange_em.inputs["Value"])
    fmix_sh = fnt.nodes.new("ShaderNodeMixShader")
    fnt.links.new(frange_em.outputs["Result"], fmix_sh.inputs["Fac"])
    fnt.links.new(fbsdf.outputs["BSDF"], fmix_sh.inputs[1])
    fnt.links.new(fem.outputs["Emission"], fmix_sh.inputs[2])
    fnt.links.new(fmix_sh.outputs["Shader"], f_out.inputs["Surface"])

    floor.data.materials.append(fmat)

    # Subtle glowing cyan telemetry turntable rings
    ring_mat = bpy.data.materials.new("Mat_UHDRing")
    ring_mat.use_nodes = True
    rbsdf = next(n for n in ring_mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    rbsdf.inputs["Base Color"].default_value = (0.02, 0.25, 0.45, 1.0)
    rbsdf.inputs["Emission Color"].default_value = (0.22, 0.74, 0.97, 1.0)
    rbsdf.inputs["Emission Strength"].default_value = 1.6
    ring_mat.surface_render_method = 'BLENDED'
    rbsdf.inputs["Alpha"].default_value = 0.36

    for idx, radius in enumerate((2.75, 3.35)):
        bpy.ops.mesh.primitive_torus_add(
            major_radius=radius, minor_radius=0.008,
            major_segments=128, minor_segments=10,
            location=(0, 0, 0.003)
        )
        rg = bpy.context.active_object
        rg.name = f"Turntable_Ring_{idx}"
        rg.scale.z = 0.25
        rg.data.materials.append(ring_mat)

    # Balanced automotive studio lights
    studio_lights = []
    light_specs = [
        ("UHD_Top",   (0.0,  0.0, 5.8),  480.0, 7.0, (0.92, 0.96, 1.00)),
        ("UHD_Key",   (4.8, -4.8, 3.3),  420.0, 5.2, (0.96, 0.98, 1.00)),
        ("UHD_Fill",  (-5.2,-2.6, 3.0),  280.0, 5.4, (0.64, 0.82, 1.00)),
        ("UHD_RimR",  (4.2,  5.0, 3.0),  400.0, 5.0, (0.80, 0.90, 1.00)),
        ("UHD_RimL",  (-4.2, 4.6, 2.8),  260.0, 4.8, (0.58, 0.76, 1.00)),
        ("UHD_Front", (0.0, -6.4, 1.9),  240.0, 4.5, (0.90, 0.95, 1.00)),
    ]
    for name, loc, energy, size, col in light_specs:
        ld = bpy.data.lights.new(name, type='AREA')
        ld.energy = energy
        ld.size = size
        ld.color = col
        lo = bpy.data.objects.new(name, ld)
        lo.location = Vector(loc)
        d = Vector((0.0, 0.0, 0.62)) - lo.location
        lo.rotation_euler = d.to_track_quat('-Z', 'Y').to_euler()
        scene.collection.objects.link(lo)
        studio_lights.append((lo, energy))

    # Dynamic FX Lights
    fx_lights = {}
    def add_fx_light(name, ltype, loc, target, energy, color, spot_deg=65.0, radius=0.16, parent_obj=None):
        ld = bpy.data.lights.new(name, type=ltype)
        ld.energy = 0.0
        ld.color = color
        ld.shadow_soft_size = radius
        if ltype == 'SPOT':
            ld.spot_size = math.radians(spot_deg)
            ld.spot_blend = 0.72
        lo = bpy.data.objects.new(name, ld)
        if parent_obj is not None:
            lo.parent = parent_obj
            lo.location = Vector(loc) - parent_obj.location
        else:
            lo.location = Vector(loc)
        if target is not None:
            d = Vector(target) - Vector(loc)
            lo.rotation_euler = d.to_track_quat('-Z', 'Y').to_euler()
        scene.collection.objects.link(lo)
        fx_lights[name] = (lo, energy)

    door_fl = bpy.data.objects.get("Door_FL")
    door_fr = bpy.data.objects.get("Door_FR")
    trunk_obj = bpy.data.objects.get("Trunk_Lid")

    add_fx_light("FX_LowL",      'SPOT',  ( 0.68, -2.36, 0.70), ( 0.42, -4.60, 0.00), 2200.0, (0.72, 0.89, 1.00), 92.0, 0.16)
    add_fx_light("FX_LowR",      'SPOT',  (-0.68, -2.36, 0.70), (-0.42, -4.60, 0.00), 2200.0, (0.72, 0.89, 1.00), 92.0, 0.16)
    add_fx_light("FX_HeadGlowL", 'POINT', ( 0.74, -2.26, 0.72), None,                  260.0, (0.76, 0.91, 1.00), radius=0.14)
    add_fx_light("FX_HeadGlowR", 'POINT', (-0.74, -2.26, 0.72), None,                  260.0, (0.76, 0.91, 1.00), radius=0.14)
    add_fx_light("FX_FogL",      'SPOT',  ( 0.70, -2.32, 0.36), ( 0.65, -3.85, 0.00), 1100.0, (0.86, 0.95, 1.00), 96.0, 0.14)
    add_fx_light("FX_FogR",      'SPOT',  (-0.70, -2.32, 0.36), (-0.65, -3.85, 0.00), 1100.0, (0.86, 0.95, 1.00), 96.0, 0.14)
    add_fx_light("FX_HighL",     'SPOT',  ( 0.64, -2.38, 0.72), ( 0.35, -6.10, 0.04), 5600.0, (0.90, 0.96, 1.00), 102.0, 0.22)
    add_fx_light("FX_HighR",     'SPOT',  (-0.64, -2.38, 0.72), (-0.35, -6.10, 0.04), 5600.0, (0.90, 0.96, 1.00), 102.0, 0.22)
    add_fx_light("FX_HighGlowL", 'POINT', ( 0.74, -2.28, 0.73), None,                  640.0, (0.90, 0.96, 1.00), radius=0.18)
    add_fx_light("FX_HighGlowR", 'POINT', (-0.74, -2.28, 0.73), None,                  640.0, (0.90, 0.96, 1.00), radius=0.18)
    add_fx_light("FX_BrakeL",    'POINT', ( 0.60,  2.32, 0.85), None,                  340.0, (1.00, 0.015, 0.008), radius=0.14)
    add_fx_light("FX_BrakeR",    'POINT', (-0.60,  2.32, 0.85), None,                  340.0, (1.00, 0.015, 0.008), radius=0.14)
    add_fx_light("FX_RevL",      'POINT', ( 0.37,  2.30, 0.85), None,                  280.0, (0.95, 0.98, 1.00), radius=0.12, parent_obj=trunk_obj)
    add_fx_light("FX_RevR",      'POINT', (-0.37,  2.30, 0.85), None,                  280.0, (0.95, 0.98, 1.00), radius=0.12, parent_obj=trunk_obj)
    add_fx_light("FX_TurnLF",    'POINT', ( 0.82, -1.92, 0.72), None,                  130.0, (1.00, 0.42, 0.02), radius=0.14)
    add_fx_light("FX_TurnLM",    'POINT', ( 1.02, -0.58, 1.01), None,                   85.0, (1.00, 0.42, 0.02), radius=0.10, parent_obj=door_fl)
    add_fx_light("FX_TurnLR",    'POINT', ( 0.68,  2.26, 0.79), None,                   95.0, (1.00, 0.42, 0.02), radius=0.14)
    add_fx_light("FX_TurnRF",    'POINT', (-0.82, -1.92, 0.72), None,                  130.0, (1.00, 0.42, 0.02), radius=0.14)
    add_fx_light("FX_TurnRM",    'POINT', (-1.02, -0.58, 1.01), None,                   85.0, (1.00, 0.42, 0.02), radius=0.10, parent_obj=door_fr)
    add_fx_light("FX_TurnRR",    'POINT', (-0.68,  2.26, 0.79), None,                   95.0, (1.00, 0.42, 0.02), radius=0.14)

    beam_objs = {"low": [], "high": []}

    # Flat white & black unlit materials for exact 3D occlusion-aware silhouette masking
    mask_mat = bpy.data.materials.new("__Mat_SilhouetteMask")
    mask_mat.use_nodes = True
    nt = mask_mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    em.inputs["Strength"].default_value = 1.0
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])

    occ_mat = bpy.data.materials.new("__Mat_SilhouetteOcc")
    occ_mat.use_nodes = True
    ont = occ_mat.node_tree
    ont.nodes.clear()
    oout = ont.nodes.new("ShaderNodeOutputMaterial")
    oem = ont.nodes.new("ShaderNodeEmission")
    oem.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    oem.inputs["Strength"].default_value = 0.0
    ont.links.new(oem.outputs["Emission"], oout.inputs["Surface"])

    # Camera
    cdata = bpy.data.cameras.new("UHD_SpriteCam")
    cam = bpy.data.objects.new("UHD_SpriteCam", cdata)
    scene.collection.objects.link(cam)
    scene.camera = cam

    return scene, cam, studio_lights, fx_lights, beam_objs, ring_mat, bg_env, bg_cam, glare_node, mask_mat, occ_mat, fmat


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


def set_floor_emission_for_light_pass(fmat, studio_on):
    """Ensure light-only passes render pure black floor outside light pools (no ambient #040812 floor glow)."""
    if not fmat or not fmat.use_nodes:
        return
    for n in fmat.node_tree.nodes:
        if n.type == 'EMISSION':
            n.inputs["Strength"].default_value = 1.0 if studio_on else 0.0


def set_all_lights_idle(studio_lights, fx_lights, beam_objs, ring_mat, bg_env, bg_cam, fmat, studio_on=True):
    bg_env.inputs["Strength"].default_value = 1.15 if studio_on else 0.0
    bg_cam.inputs["Strength"].default_value = 1.0 if studio_on else 0.0
    set_floor_emission_for_light_pass(fmat, studio_on)
    for lo, e in studio_lights:
        lo.data.energy = e if studio_on else 0.0
    for lo, _ in fx_lights.values():
        lo.data.energy = 0.0
    for lst in beam_objs.values():
        for bo in lst:
            bo.hide_render = True
    rbsdf = next(n for n in ring_mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    rbsdf.inputs["Emission Strength"].default_value = 1.6 if studio_on else 0.0

    # Studio base has subtle jewel-lens clarity (0.0 in light-only passes so screen stacking never double-exposes)
    set_mat_emissive("Mat_HeadlightDRL",  0.80 if studio_on else 0.0, (0.85, 0.94, 1.00))
    set_mat_emissive("Mat_HeadlightProj", 0.25 if studio_on else 0.0, (0.88, 0.95, 1.00))
    set_mat_emissive("Mat_FogLamp",       0.0,                        (0.88, 0.95, 1.00))
    set_mat_emissive("Mat_AmberReflector",0.0,                        (1.00, 0.44, 0.02))
    set_mat_emissive("Mat_TailLED",       0.40 if studio_on else 0.0, (1.00, 0.02, 0.015))
    set_mat_emissive("Mat_TailRedLens",   0.10 if studio_on else 0.0, (0.80, 0.015, 0.015))
    set_mat_emissive("Mat_TailReverse",   0.0,                        (0.96, 0.98, 1.00))
    set_mat_emissive("Mat_TurnLeft",      0.0,                        (1.00, 0.44, 0.02))
    set_mat_emissive("Mat_TurnRight",     0.0,                        (1.00, 0.44, 0.02))
    set_mat_emissive("Mat_RearReflector", 0.08 if studio_on else 0.0, (0.48, 0.01, 0.01))


def reset_rig():
    for obj_name in ALL_RIG_PIVOTS:
        obj = bpy.data.objects.get(obj_name)
        if obj:
            obj.rotation_mode = 'XYZ'
            obj.rotation_euler = (0.0, 0.0, 0.0)


def open_door_set(dkeys):
    reset_rig()
    for dkey in dkeys:
        obj_name, axis, rad = DOOR_ANGLES[dkey]
        obj = bpy.data.objects.get(obj_name)
        if not obj:
            continue
        obj.rotation_mode = 'XYZ'
        if axis == "Z":
            obj.rotation_euler = (0.0, 0.0, rad)
        elif axis == "X":
            obj.rotation_euler = (rad, 0.0, 0.0)
    bpy.context.view_layer.update()


def set_steering(skey):
    reset_rig()
    rad = STEER_ANGLES[skey]
    for obj_name in WHEEL_PIVOTS.keys():
        obj = bpy.data.objects.get(obj_name)
        if obj:
            obj.rotation_mode = 'XYZ'
            obj.rotation_euler = (0.0, 0.0, rad)
    bpy.context.view_layer.update()


def aim_camera(cam, loc, target, lens):
    cam.data.lens = lens
    cam.location = Vector(loc)
    d = Vector(target) - cam.location
    if abs(d.x) < 1e-4 and abs(d.y) < 1e-4:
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


def render_silhouette_mask(scene, target_names, pose_fn_closed, pose_fn_open, mask_mat, occ_mat, bg_env, bg_cam, tmp_png):
    """Render AA 3D white silhouette with black static occlusion, zero world BG, and no bloom."""
    saved_hide = {}
    saved_mats = []
    vl = scene.view_layers[0]
    prev_override = vl.material_override
    prev_samples = scene.eevee.taa_render_samples if hasattr(scene, "eevee") else EEVEE_SAMPLES
    prev_vt = scene.view_settings.view_transform
    prev_look = scene.view_settings.look
    prev_exp = scene.view_settings.exposure
    prev_comp = scene.use_nodes
    prev_use_comp = scene.render.use_compositing
    prev_bg_env = bg_env.inputs["Strength"].default_value
    prev_bg_cam = bg_cam.inputs["Strength"].default_value

    vl.material_override = None
    scene.use_nodes = False
    scene.render.use_compositing = False
    bg_env.inputs["Strength"].default_value = 0.0
    bg_cam.inputs["Strength"].default_value = 0.0
    scene.view_settings.view_transform = 'Standard'
    try:
        scene.view_settings.look = 'None'
    except Exception:
        pass
    scene.view_settings.exposure = 0.0
    if hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = MASK_SAMPLES

    seen_meshes = set()
    for o in bpy.data.objects:
        if o.type != 'MESH':
            continue
        saved_hide[o.name] = o.hide_render
        o.hide_render = False
        if o.data and o.data.name not in seen_meshes:
            seen_meshes.add(o.data.name)
            orig = list(o.data.materials)
            saved_mats.append((o.data, orig))
            repl = mask_mat if (o.name in target_names) else occ_mat
            if len(orig) == 0:
                o.data.materials.append(repl)
            else:
                for idx in range(len(orig)):
                    o.data.materials[idx] = repl

    pose_fn_closed()
    sil_closed = render_to_array(scene, tmp_png)[:, :, 0]

    pose_fn_open()
    sil_open = render_to_array(scene, tmp_png)[:, :, 0]

    # Restore cleanly in-place (NEVER call mesh.materials.clear() on multi-material meshes —
    # clear() resets every polygon's material_index to 0, corrupting alloy wheels/glass/lights!)
    for mesh, orig in saved_mats:
        if len(orig) == 0:
            mesh.materials.clear()
        else:
            for idx, m in enumerate(orig):
                mesh.materials[idx] = m
    vl.material_override = prev_override
    for oname, h in saved_hide.items():
        o = bpy.data.objects.get(oname)
        if o:
            o.hide_render = h
    scene.use_nodes = prev_comp
    scene.render.use_compositing = prev_use_comp
    bg_env.inputs["Strength"].default_value = prev_bg_env
    bg_cam.inputs["Strength"].default_value = prev_bg_cam
    scene.view_settings.view_transform = prev_vt
    try:
        scene.view_settings.look = prev_look
    except Exception:
        pass
    scene.view_settings.exposure = prev_exp
    if hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = prev_samples

    sil = np.clip(np.maximum(sil_closed, sil_open), 0.0, 1.0)
    sil[sil < 0.004] = 0.0
    return sil


def gaussian_blur_2d(arr2d, sigma):
    """Fast separable 1D Gaussian blur for 2D scalar fields."""
    rad = max(1, int(math.ceil(sigma * 3.0)))
    x = np.arange(-rad, rad + 1, dtype=np.float32)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    k /= k.sum()

    pad_h = np.pad(arr2d, ((0, 0), (rad, rad)), mode='edge')
    tmp = np.zeros_like(arr2d)
    for i, w in enumerate(k):
        tmp += w * pad_h[:, i:i + arr2d.shape[1]]

    pad_v = np.pad(tmp, ((rad, rad), (0, 0)), mode='edge')
    out = np.zeros_like(arr2d)
    for i, w in enumerate(k):
        out += w * pad_v[i:i + arr2d.shape[0], :]
    return out


def _gaussian_blur_rgb_direct(rgb, sigma):
    """Direct separable 1D Gaussian blur in pure NumPy."""
    rad = max(1, int(math.ceil(sigma * 3.0)))
    x = np.arange(-rad, rad + 1, dtype=np.float32)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    k /= k.sum()

    pad_h = np.pad(rgb, ((0, 0), (rad, rad), (0, 0)), mode='edge')
    tmp = np.zeros_like(rgb)
    for i, w in enumerate(k):
        tmp += w * pad_h[:, i:i + rgb.shape[1], :]

    pad_v = np.pad(tmp, ((rad, rad), (0, 0), (0, 0)), mode='edge')
    out = np.zeros_like(rgb)
    for i, w in enumerate(k):
        out += w * pad_v[i:i + rgb.shape[0], :, :]
    return out


def gaussian_blur_rgb(rgb, sigma):
    """Fast separable Gaussian blur (4x pyramid acceleration for wide atmospheric glow sigmas)."""
    h, w, c = rgb.shape
    if sigma >= 10.0 and (h % 4 == 0) and (w % 4 == 0):
        # 4x box-average downsample -> blur at sigma/4 -> smooth bilinear upsample (~50x faster!)
        small = rgb.reshape(h // 4, 4, w // 4, 4, c).mean(axis=(1, 3))
        blurred = _gaussian_blur_rgb_direct(small, sigma / 4.0)
        sh, sw = blurred.shape[:2]
        ys = np.clip((np.arange(h, dtype=np.float32) + 0.5) / 4.0 - 0.5, 0.0, sh - 1.0001)
        xs = np.clip((np.arange(w, dtype=np.float32) + 0.5) / 4.0 - 0.5, 0.0, sw - 1.0001)
        y0 = ys.astype(np.int32); y1 = np.minimum(y0 + 1, sh - 1); wy = (ys - y0)[:, None, None]
        x0 = xs.astype(np.int32); x1 = np.minimum(x0 + 1, sw - 1); wx = (xs - x0)[None, :, None]
        top = blurred[y0][:, x0] * (1.0 - wx) + blurred[y0][:, x1] * wx
        bot = blurred[y1][:, x0] * (1.0 - wx) + blurred[y1][:, x1] * wx
        return (top * (1.0 - wy) + bot * wy).astype(np.float32)
    return _gaussian_blur_rgb_direct(rgb, sigma)


def apply_optical_bloom(l_arr, lkey):
    """Add 3-scale photographic cinema optical bloom (tight core + lens halo + atmospheric scatter)."""
    rgb = l_arr[:, :, :3].copy()
    bright = np.maximum(rgb - 0.22, 0.0)
    if lkey == "highbeam":
        b1 = gaussian_blur_rgb(bright, 5.0)  * 1.40
        b2 = gaussian_blur_rgb(bright, 18.0) * 1.15
        b3 = gaussian_blur_rgb(bright, 48.0) * 0.85
        k_streak = np.exp(-0.5 * (np.arange(-60, 61, dtype=np.float32) / 22.0) ** 2)
        k_streak /= k_streak.sum()
        pad_s = np.pad(bright, ((0, 0), (60, 60), (0, 0)), mode='constant')
        streak = np.zeros_like(rgb)
        for i, w in enumerate(k_streak):
            streak += w * pad_s[:, i:i + rgb.shape[1], :]
        streak = gaussian_blur_rgb(streak, 2.2) * 1.10
        res = rgb * 1.25 + b1 + b2 + b3 + streak
    elif lkey == "lowbeam":
        b1 = gaussian_blur_rgb(bright, 4.0)  * 1.15
        b2 = gaussian_blur_rgb(bright, 14.0) * 0.85
        b3 = gaussian_blur_rgb(bright, 36.0) * 0.55
        res = rgb * 1.20 + b1 + b2 + b3
    elif lkey.startswith("brake"):
        b1 = gaussian_blur_rgb(bright, 4.5)  * 1.10
        b2 = gaussian_blur_rgb(bright, 16.0) * 0.80
        b3 = gaussian_blur_rgb(bright, 38.0) * 0.45
        res = rgb * 1.15 + b1 + b2 + b3
    else:
        b1 = gaussian_blur_rgb(bright, 3.5)  * 1.00
        b2 = gaussian_blur_rgb(bright, 12.0) * 0.75
        res = rgb * 1.15 + b1 + b2

    out = l_arr.copy()
    out[:, :, :3] = np.clip(res, 0.0, 1.0)
    out[:, :, :3] = np.where(out[:, :, :3] < 0.010, 0.0, out[:, :, :3])
    return out


def make_clean_patch(base_arr, open_arr, sil_aa):
    """Combine AA 3D silhouette + darkening-only smoothstep shadow delta -> halo-free RGBA patch."""
    # Exterior ROI dilated 12px around silhouette for floor contact shadow only
    roi = (sil_aa > 0.05).astype(np.float32)
    for _ in range(12):
        p = np.pad(roi, 1, mode='edge')
        roi = np.maximum.reduce([
            p[1:-1, 1:-1], p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]
        ])

    # Darkening-only shadow delta (never copies bright grey/slate-blue studio floor pixels!)
    lum_base = 0.2126 * base_arr[:, :, 0] + 0.7152 * base_arr[:, :, 1] + 0.0722 * base_arr[:, :, 2]
    lum_open = 0.2126 * open_arr[:, :, 0] + 0.7152 * open_arr[:, :, 1] + 0.0722 * open_arr[:, :, 2]
    lum_drop = np.maximum(0.0, lum_base - lum_open)

    t = np.clip((lum_drop - 0.012) / (0.055 - 0.012), 0.0, 1.0)
    sh_raw = (t * t * (3.0 - 2.0 * t)) * roi * (1.0 - sil_aa)
    sh_alpha = gaussian_blur_2d(sh_raw, 1.6) * (1.0 - sil_aa)
    sh_alpha = np.where(sh_alpha < 0.008, 0.0, sh_alpha)

    alpha = np.clip(np.maximum(sil_aa, sh_alpha), 0.0, 1.0)
    alpha[alpha < 0.004] = 0.0

    # Inside silhouette keep true beauty RGB; outside silhouette darken cleanly toward black (zero grey halo)
    fg_weight = np.clip(sil_aa / np.maximum(alpha, 1e-6), 0.0, 1.0)[:, :, None]
    out = open_arr.copy()
    out[:, :, :3] = open_arr[:, :, :3] * fg_weight
    out[:, :, 3] = alpha
    zero = (alpha == 0.0)
    out[zero, 0] = 0.0; out[zero, 1] = 0.0; out[zero, 2] = 0.0
    return out


def save_array_as_file(arr, out_path, fmt='WEBP', quality=90, is_rgba=False):
    use_alpha = (arr.shape[2] == 4 and (fmt == 'PNG' or is_rgba))
    img = bpy.data.images.new("__tmp_save", width=RES_X, height=RES_Y, alpha=use_alpha)
    img.pixels.foreach_set(arr.astype(np.float32).ravel())
    scene = bpy.context.scene
    scene.render.image_settings.file_format = fmt
    scene.render.image_settings.color_mode = 'RGBA' if use_alpha else 'RGB'
    scene.render.image_settings.quality = quality
    if fmt == 'PNG':
        scene.render.image_settings.compression = 90
    img.save_render(out_path, scene=scene)
    bpy.data.images.remove(img)


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(description="Infiniti M37/Q70 GPU Studio Sprite Generator")
    ap.add_argument("--only", type=str, default="", help="Comma-separated camera angles (e.g. hero,front)")
    ap.add_argument("--lights-only", action="store_true", help="Render only light passes")
    ap.add_argument("--doors-only", action="store_true", help="Render only door/trunk patches")
    ap.add_argument("--steer-only", action="store_true", help="Render only steering wheel patches")
    ap.add_argument("--samples", type=int, default=EEVEE_SAMPLES, help="EEVEE samples for base/patches")
    ap.add_argument("--light-samples", type=int, default=LIGHT_SAMPLES, help="EEVEE samples for light passes")
    ap.add_argument("--res", type=str, default=f"{RES_X}x{RES_Y}", help="Resolution WxH (default 1920x1080)")
    return ap.parse_args(argv)


def main():
    global RES_X, RES_Y, EEVEE_SAMPLES, LIGHT_SAMPLES
    args = parse_args()
    if "x" in args.res.lower():
        w_s, h_s = args.res.lower().split("x", 1)
        RES_X, RES_Y = int(w_s), int(h_s)
    EEVEE_SAMPLES = max(4, args.samples)
    LIGHT_SAMPLES = max(4, args.light_samples)

    only_angles = set(a.strip().lower() for a in args.only.split(",") if a.strip()) if args.only else None
    is_partial = bool(only_angles or args.lights_only or args.doors_only or args.steer_only)
    render_base   = not (args.lights_only or args.doors_only or args.steer_only)
    render_steer  = args.steer_only  or not (args.lights_only or args.doors_only)
    render_doors  = args.doors_only  or not (args.lights_only or args.steer_only)
    render_lights = args.lights_only or not (args.doors_only or args.steer_only)

    t_start = time.time()
    os.makedirs(OUT_DIR, exist_ok=True)
    tmp_name = f"_tmp_render_{os.getpid()}.png"
    tmp_png = os.path.join(OUT_DIR, tmp_name)

    # On full render, clean stale non-manifest files from OUT_DIR (never touch other PIDs' temp files)
    if not is_partial:
        keep = expected_manifest()
        for fn in os.listdir(OUT_DIR):
            if fn not in keep and not (fn.startswith("_tmp_render_") and fn.endswith(".png")):
                fp = os.path.join(OUT_DIR, fn)
                if os.path.isfile(fp):
                    os.remove(fp)

    scene, cam, studio_lights, fx_lights, beam_objs, ring_mat, bg_env, bg_cam, glare_node, mask_mat, occ_mat, fmat = setup_scene()
    total_files = 0
    total_bytes = 0

    try:
        for angle, spec in CAMERAS.items():
            if only_angles and angle not in only_angles:
                continue
            print(f"\n=== Rendering UHD {RES_X}x{RES_Y} angle: {angle.upper()} ===")
            aim_camera(cam, spec["loc"], spec["target"], spec["lens"])

            base_arr = None
            if render_base or render_steer or render_doors:
                if hasattr(scene, "eevee"):
                    scene.eevee.taa_render_samples = EEVEE_SAMPLES
                reset_rig()
                set_all_lights_idle(studio_lights, fx_lights, beam_objs, ring_mat, bg_env, bg_cam, fmat, studio_on=True)
                base_arr = render_to_array(scene, tmp_png)
                if render_base:
                    base_path = os.path.join(OUT_DIR, f"{angle}_base.webp")
                    save_array_as_file(base_arr, base_path, fmt='WEBP', quality=90, is_rgba=False)
                    sz = os.path.getsize(base_path)
                    total_files += 1; total_bytes += sz
                    print(f"  [OK] {angle}_base.webp ({sz//1024} KB)")

            # Front-wheel steering turn patches
            if render_steer:
                if hasattr(scene, "eevee"):
                    scene.eevee.taa_render_samples = EEVEE_SAMPLES
                for skey in spec["steer"]:
                    sil_aa = render_silhouette_mask(
                        scene,
                        set(WHEEL_PIVOTS.keys()),
                        reset_rig,
                        lambda k=skey: set_steering(k),
                        mask_mat,
                        occ_mat,
                        bg_env,
                        bg_cam,
                        tmp_png,
                    )
                    set_all_lights_idle(studio_lights, fx_lights, beam_objs, ring_mat, bg_env, bg_cam, fmat, studio_on=True)
                    set_steering(skey)
                    turned_arr = render_to_array(scene, tmp_png)
                    patch = make_clean_patch(base_arr, turned_arr, sil_aa)

                    s_name = f"{angle}_{skey}.webp"
                    s_path = os.path.join(OUT_DIR, s_name)
                    save_array_as_file(patch, s_path, fmt='WEBP', quality=90, is_rgba=True)
                    sz = os.path.getsize(s_path)
                    total_files += 1; total_bytes += sz
                    print(f"  [OK] {s_name} ({sz//1024} KB)")

            # Door & Trunk Open Patches (single + dual combos)
            if render_doors:
                if hasattr(scene, "eevee"):
                    scene.eevee.taa_render_samples = EEVEE_SAMPLES
                for dkeys in spec["door_sets"]:
                    target_names = set(DOOR_ANGLES[k][0] for k in dkeys)
                    sil_aa = render_silhouette_mask(
                        scene,
                        target_names,
                        reset_rig,
                        lambda dk=dkeys: open_door_set(dk),
                        mask_mat,
                        occ_mat,
                        bg_env,
                        bg_cam,
                        tmp_png,
                    )
                    set_all_lights_idle(studio_lights, fx_lights, beam_objs, ring_mat, bg_env, bg_cam, fmat, studio_on=True)
                    open_door_set(dkeys)
                    open_arr = render_to_array(scene, tmp_png)
                    patch = make_clean_patch(base_arr, open_arr, sil_aa)

                    p_name = f"{angle}_trunk.webp" if dkeys == ["trunk"] else f"{angle}_door_{'_'.join(dkeys)}.webp"
                    p_path = os.path.join(OUT_DIR, p_name)
                    save_array_as_file(patch, p_path, fmt='WEBP', quality=90, is_rgba=True)
                    sz = os.path.getsize(p_path)
                    total_files += 1; total_bytes += sz
                    print(f"  [OK] {p_name} ({sz//1024} KB)")

            # Strictly Partitioned Additive Light Passes with Optical Bloom
            if render_lights:
                if hasattr(scene, "eevee"):
                    scene.eevee.taa_render_samples = LIGHT_SAMPLES
                for lkey in spec["lights"]:
                    reset_rig()
                    set_all_lights_idle(studio_lights, fx_lights, beam_objs, ring_mat, bg_env, bg_cam, fmat, studio_on=False)

                    if lkey in ("parking", "parking_trunk"):
                        if lkey == "parking_trunk":
                            open_door_set(["trunk"])
                        set_mat_emissive("Mat_HeadlightDRL",   14.0, (0.84, 0.94, 1.00))
                        set_mat_emissive("Mat_AmberReflector",  5.5, (1.00, 0.42, 0.02))
                        set_mat_emissive("Mat_TailLED",        10.0, (1.00, 0.02, 0.015))
                        set_mat_emissive("Mat_TailRedLens",     2.2, (0.90, 0.015, 0.015))
                        set_mat_emissive("Mat_RearReflector",   0.8, (0.75, 0.015, 0.015))
                    elif lkey == "lowbeam":
                        # Owns ONLY low-beam projectors + fog lamps + front throw (DRL & rear tail LEDs = 0.0!)
                        set_mat_emissive("Mat_HeadlightProj", 34.0, (0.86, 0.95, 1.00))
                        set_mat_emissive("Mat_FogLamp",       18.0, (0.86, 0.94, 1.00))
                        for fn in ("FX_LowL", "FX_LowR", "FX_HeadGlowL", "FX_HeadGlowR", "FX_FogL", "FX_FogR"):
                            fx_lights[fn][0].data.energy = fx_lights[fn][1]
                    elif lkey == "highbeam":
                        # Owns ONLY high-beam/low-beam projectors + fog lamps + long throw (DRL & rear tail LEDs = 0.0!)
                        set_mat_emissive("Mat_HeadlightProj", 62.0, (0.96, 0.99, 1.00))
                        set_mat_emissive("Mat_FogLamp",       22.0, (0.90, 0.96, 1.00))
                        for fn in ("FX_HighL", "FX_HighR", "FX_HighGlowL", "FX_HighGlowR", "FX_FogL", "FX_FogR"):
                            fx_lights[fn][0].data.energy = fx_lights[fn][1]
                    elif lkey in ("brake", "brake_trunk"):
                        if lkey == "brake_trunk":
                            open_door_set(["trunk"])
                        set_mat_emissive("Mat_TailLED",     32.0, (1.00, 0.02, 0.015))
                        set_mat_emissive("Mat_TailRedLens",  6.5, (0.95, 0.015, 0.015))
                        for fn in ("FX_BrakeL", "FX_BrakeR"):
                            fx_lights[fn][0].data.energy = fx_lights[fn][1]
                    elif lkey in ("reverse", "reverse_trunk"):
                        if lkey == "reverse_trunk":
                            open_door_set(["trunk"])
                        set_mat_emissive("Mat_TailReverse", 28.0, (0.96, 0.98, 1.00))
                        for fn in ("FX_RevL", "FX_RevR"):
                            fx_lights[fn][0].data.energy = fx_lights[fn][1]
                    elif lkey in ("turn_l", "turn_l_door"):
                        if lkey == "turn_l_door":
                            open_door_set(["fl"])
                        set_mat_emissive("Mat_TurnLeft", 30.0, (1.00, 0.45, 0.02))
                        for fn in ("FX_TurnLF", "FX_TurnLM", "FX_TurnLR"):
                            fx_lights[fn][0].data.energy = fx_lights[fn][1]
                    elif lkey in ("turn_r", "turn_r_door"):
                        if lkey == "turn_r_door":
                            open_door_set(["fr"])
                        set_mat_emissive("Mat_TurnRight", 30.0, (1.00, 0.45, 0.02))
                        for fn in ("FX_TurnRF", "FX_TurnRM", "FX_TurnRR"):
                            fx_lights[fn][0].data.energy = fx_lights[fn][1]

                    bpy.context.view_layer.update()
                    l_arr = render_to_array(scene, tmp_png)
                    l_arr = apply_optical_bloom(l_arr, lkey)
                    l_name = f"{angle}_{lkey}.webp"
                    l_path = os.path.join(OUT_DIR, l_name)
                    save_array_as_file(l_arr, l_path, fmt='WEBP', quality=88, is_rgba=False)
                    sz = os.path.getsize(l_path)
                    total_files += 1; total_bytes += sz
                    print(f"  [OK] {l_name} ({sz//1024} KB)")
    finally:
        if os.path.exists(tmp_png):
            os.remove(tmp_png)

    elapsed = time.time() - t_start
    print(f"\n=== DONE: {total_files} UHD sprite layers generated ({total_bytes/1024:.0f} KB / {total_bytes/(1024*1024):.2f} MB) in {elapsed:.1f}s ===")


if __name__ == "__main__":
    main()
