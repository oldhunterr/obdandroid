"""
2012 Infiniti M37 / Q70 (Y51) Obsidian Black — RTX 3090 Cycles GPU Studio Sprite Generator
==========================================================================================
Production-grade Blender Cycles GPU (OptiX / CUDA) renderer tuned for NVIDIA RTX 3090
(24 GB VRAM), compatible with Blender 4.2 LTS through Blender 5.3+.

Key Features:
  - Pure GPU Cycles path-tracing with OPTIX primary (RT cores + OptiX AI Denoiser)
    and automatic CUDA fallback (--backend optix|cuda), CPU disabled for zero tile stall.
  - Persistent BVH data (use_persistent_data=True) & adaptive sampling for 1.07M-poly speed.
  - True Transparent Background (film_transparent=True) + Cycles Shadow Catcher floor
    so the car floats seamlessly over any dashboard UI with soft natural contact shadows
    and ZERO dark rectangular background box (turntable rings OFF by default; --rings opt-in).
  - Full 4-Wheel Rigging from the 1.07M-poly master .blend:
      * Rotating WheelSpin_FL/FR/RL/RR (tire + alloy + brake rotor, auto-centered per wheel)
      * Stationary Mat_AkebonoCaliper (steers with front hub, never rotates with wheel)
      * Nested SteerPivot_FL/FR for multi-angle steering (l2/l1/r1/r2 + legacy l/r aliases)
      * 6-frame rolling wheel patches (wheel_roll_0..5 across 1 spoke period)
      * Cycles native angular motion-blur spinning wheels (wheel_spin_slow, wheel_spin_fast)
      * Combined steered + motion-blurred front wheels (steer_l1_spin..steer_r2_spin)
  - Power-Folding Side Mirrors (Mirror_L / Mirror_R parented to Door_FL / Door_FR).
  - Expanded Angles & 360-deg Orbit: hero, front, rear, top, side_l, side_r + --orbit 36.
  - Expanded Lights & States: standalone drl, parking, fog, lowbeam, highbeam, brake,
    reverse (including hero_reverse / hero_reverse_trunk), turn_l/r (+ _door & _trunk),
    rear_turn_r_door, interior dome glow, and puddle_l/r under-mirror courtesy lamps.
  - Auto-writes manifest.json (schema v2) into --out for 0-404 auto-discovery in obddash.

Usage:
  blender --background --python render_m37_rtx3090.py -- --blend "path/to/master.blend" --out "./out_sprites" --preset full
  blender --background --python render_m37_rtx3090.py -- --preset extended --dry-run
"""

import argparse
import json
import math
import os
import shutil
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

# ---------------- Default Paths & Render Constants ----------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
DEFAULT_MASTER_BLEND = os.path.join(
    os.path.expanduser("~"),
    "Downloads",
    "Infiniti Q70 Hybrid L (Y51) 2015",
    "Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend",
)
DEFAULT_OUT_DIR = os.path.join(SCRIPT_DIR, "output_sprites")

RES_X = 1920
RES_Y = 1080
BASE_SAMPLES = 96       # Cycles RTX 3090 default (EEVEE auto-defaults to 16)
LIGHT_SAMPLES = 48      # Cycles RTX 3090 default (EEVEE auto-defaults to 12)
EEVEE_BASE_SAMPLES = 16
EEVEE_LIGHT_SAMPLES = 12
MASK_SAMPLES = 8
EEVEE_MASK_SAMPLES = 4
Z_SHIFT = 0.010         # Seat tires flush on Z=0 shadow catcher

# Steering lock angles (Blender Z-up: +X = Driver Left, -Y = Front, +Z = Up)
# Positive Z rotation swings the front of the tire toward +X (Driver Left).
STEER_ANGLES_EXTENDED = {
    "steer_l2":  math.radians(20.0),   # +20 deg full left lock
    "steer_l1":  math.radians(10.0),   # +10 deg half left turn
    "steer_r1": -math.radians(10.0),   # -10 deg half right turn
    "steer_r2": -math.radians(20.0),   # -20 deg full right lock
}
STEER_ANGLES_CORE = {
    "steer_l":  math.radians(20.0),
    "steer_r": -math.radians(20.0),
}
STEER_SPIN_ANGLES = {
    "steer_l2_spin":  math.radians(20.0),
    "steer_l1_spin":  math.radians(10.0),
    "steer_r1_spin": -math.radians(10.0),
    "steer_r2_spin": -math.radians(20.0),
}

# 6 rolling wheel frames across 1 spoke period (5-spoke split Y = 72 deg -> 12 deg steps)
WHEEL_ROLL_COUNT = 6
WHEEL_ROLL_STEP_RAD = (2.0 * math.pi / 5.0) / WHEEL_ROLL_COUNT

# Cycles angular motion blur deltas across frames 1..3 (shutter = 0.5 around frame 2)
SPIN_BLUR_RAD = {
    "wheel_spin_slow": 1.85,   # ~53 deg blur arc during shutter (~40 km/h city roll)
    "wheel_spin_fast": 6.20,   # ~178 deg blur arc during shutter (100+ km/h highway disc)
    "steer_spin":      3.60,   # ~103 deg blur arc for combined steered+spinning front wheels
}

# Door, trunk, and power-folding mirror pivots (after Z_SHIFT)
DOOR_PIVOTS = {
    "Door_FL":   ( 0.80, -0.95, 0.65),
    "Door_FR":   (-0.80, -0.95, 0.65),
    "Door_RL":   ( 0.81,  0.10, 0.66),
    "Door_RR":   (-0.81,  0.10, 0.66),
    "Trunk_Lid": ( 0.00,  1.68, 1.07),
}
MIRROR_PIVOTS = {
    "Mirror_L": ( 0.78, -0.60, 0.97),  # Parented to Door_FL
    "Mirror_R": (-0.78, -0.60, 0.97),  # Parented to Door_FR
}
MIRROR_FOLD_RAD = {
    "Mirror_L":  math.radians(64.0),   # Folds rearward (+Y) flush against driver window
    "Mirror_R": -math.radians(64.0),   # Folds rearward (+Y) flush against passenger window
}

# Initial nominal wheel centers (refined automatically from routed tire+alloy bbox at rig time!)
WHEEL_PIVOTS_NOMINAL = {
    "FL": ( 0.7014, -1.5130, 0.3306),
    "FR": (-0.7014, -1.5130, 0.3306),
    "RL": ( 0.7014,  1.4300, 0.3350),
    "RR": (-0.7014,  1.4300, 0.3350),
}

DOOR_ANGLES = {
    "fl":    ("Door_FL",   "Z", -0.82),
    "fr":    ("Door_FR",   "Z",  0.82),
    "rl":    ("Door_RL",   "Z", -0.82),
    "rr":    ("Door_RR",   "Z",  0.82),
    "trunk": ("Trunk_Lid", "X",  0.74),
}

# Per-angle z-index maps matching assets/m37_sprites.js manifest v2
ANGLE_Z_ORDER = {
    "hero": {
        "steerZ": 6, "wheelZ": 6,
        "doors": {"trunk": 2, "rr": 3, "fr": 3, "fr_rr": 3, "rl": 4, "fl": 5, "fl_rl": 5},
    },
    "front": {
        "steerZ": 5, "wheelZ": 5,
        "doors": {"rr": 2, "rl": 2, "fr": 3, "fr_rr": 3, "fl": 4, "fl_rl": 4},
    },
    "rear": {
        "steerZ": 2, "wheelZ": 2,
        "doors": {"fr": 3, "rr": 3, "fr_rr": 3, "fl": 4, "rl": 5, "fl_rl": 5, "trunk": 6},
    },
    "top": {
        "steerZ": 2, "wheelZ": 2,
        "doors": {"fl": 3, "fr": 3, "rl": 3, "rr": 3, "trunk": 4},
    },
    "side_l": {
        "steerZ": 6, "wheelZ": 6,
        "doors": {"trunk": 2, "fr": 2, "rr": 2, "fr_rr": 2, "rl": 4, "fl": 5, "fl_rl": 5},
    },
    "side_r": {
        "steerZ": 6, "wheelZ": 6,
        "doors": {"trunk": 2, "fl": 2, "rl": 2, "fl_rl": 2, "rr": 4, "fr": 5, "fr_rr": 5},
    },
}

# Complete camera & layer catalog across core / extended / full presets
CAMERAS = {
    "hero": {
        "loc": (4.05, -4.75, 1.48),
        "target": (0.00, -0.05, 0.58),
        "lens": 47.0,
        "door_sets": [["fl"], ["fr"], ["rl"], ["rr"], ["fl", "rl"], ["fr", "rr"], ["trunk"]],
        "lights_core": [
            "parking", "lowbeam", "highbeam", "brake",
            "turn_l", "turn_l_door", "turn_r", "turn_r_door",
        ],
        "lights_extra": [
            "drl", "fog", "reverse", "reverse_trunk",
            "turn_l_trunk", "turn_r_trunk", "interior", "puddle_l", "puddle_r",
        ],
        "has_mirrors_folded": True,
    },
    "front": {
        "loc": (1.35, -5.20, 1.18),
        "target": (0.00, -0.15, 0.56),
        "lens": 47.0,
        "door_sets": [["fl"], ["fr"], ["rl"], ["rr"], ["fl", "rl"], ["fr", "rr"]],
        "lights_core": [
            "parking", "lowbeam", "highbeam",
            "turn_l", "turn_l_door", "turn_r", "turn_r_door",
        ],
        "lights_extra": [
            "drl", "fog", "interior", "puddle_l", "puddle_r",
        ],
        "has_mirrors_folded": True,
    },
    "rear": {
        "loc": (3.95, 4.75, 1.50),
        "target": (0.00, 0.04, 0.62),
        "lens": 47.0,
        "door_sets": [["fl"], ["fr"], ["rl"], ["rr"], ["fl", "rl"], ["fr", "rr"], ["trunk"]],
        "lights_core": [
            "parking", "parking_trunk", "brake", "brake_trunk",
            "reverse", "reverse_trunk", "turn_l", "turn_l_door", "turn_r",
        ],
        "lights_extra": [
            "turn_r_door", "turn_l_trunk", "turn_r_trunk",
            "interior", "puddle_l", "puddle_r",
        ],
        "has_mirrors_folded": True,
    },
    "top": {
        "loc": (0.00, -0.02, 11.20),
        "target": (0.00, -0.02, 0.40),
        "lens": 40.0,
        "door_sets": [["fl"], ["fr"], ["rl"], ["rr"], ["trunk"]],
        "lights_core": [
            "parking", "parking_trunk", "lowbeam", "highbeam",
            "brake", "brake_trunk", "reverse", "reverse_trunk",
            "turn_l", "turn_l_door", "turn_r", "turn_r_door",
        ],
        "lights_extra": [
            "drl", "fog", "turn_l_trunk", "turn_r_trunk",
            "interior", "puddle_l", "puddle_r",
        ],
        "has_mirrors_folded": True,
    },
    "side_l": {
        "loc": (8.60, 0.00, 1.16),
        "target": (0.00, 0.00, 0.64),
        "lens": 45.0,
        "door_sets": [["fl"], ["rl"], ["fl", "rl"], ["trunk"]],
        "lights_core": [],
        "lights_extra": [
            "drl", "parking", "fog", "lowbeam", "highbeam",
            "brake", "brake_trunk", "reverse", "reverse_trunk",
            "turn_l", "turn_l_door", "turn_l_trunk", "interior", "puddle_l",
        ],
        "has_mirrors_folded": True,
    },
    "side_r": {
        "loc": (-8.60, 0.00, 1.16),
        "target": (0.00, 0.00, 0.64),
        "lens": 45.0,
        "door_sets": [["fr"], ["rr"], ["fr", "rr"], ["trunk"]],
        "lights_core": [],
        "lights_extra": [
            "drl", "parking", "fog", "lowbeam", "highbeam",
            "brake", "brake_trunk", "reverse", "reverse_trunk",
            "turn_r", "turn_r_door", "turn_r_trunk", "interior", "puddle_r",
        ],
        "has_mirrors_folded": True,
    },
}

PRESET_DEFAULTS = {
    "core": {
        "angles": ["hero", "front", "rear", "top"],
        "categories": {"base", "steer", "doors", "lights"},
        "extended_steer": False,
        "extended_lights": False,
        "orbit": 0,
    },
    "extended": {
        "angles": ["hero", "front", "rear", "top"],
        "categories": {"base", "steer", "wheels", "doors", "lights", "mirrors"},
        "extended_steer": True,
        "extended_lights": True,
        "orbit": 0,
    },
    "full": {
        "angles": ["hero", "front", "rear", "top", "side_l", "side_r"],
        "categories": {"base", "steer", "wheels", "doors", "lights", "mirrors", "orbit"},
        "extended_steer": True,
        "extended_lights": True,
        "orbit": 36,
    },
}


# ---------------- Plan & Manifest Builder (Pure Python, Works in --dry-run) ----------------
def build_render_plan(args):
    """Build exact deterministic render plan and manifest v2 payload."""
    pdef = PRESET_DEFAULTS[args.preset]
    ext = args.format.lower()

    if args.only:
        angles = [a.strip().lower() for a in args.only.split(",") if a.strip()]
        for a in angles:
            if a not in CAMERAS:
                raise ValueError(f"Unknown angle '{a}'. Valid: {', '.join(CAMERAS.keys())}")
    else:
        angles = list(pdef["angles"])

    if args.categories:
        cats = set(c.strip().lower() for c in args.categories.split(",") if c.strip())
    else:
        cats = set(pdef["categories"])

    orbit_count = args.orbit if args.orbit is not None else pdef["orbit"]
    if orbit_count > 0:
        cats.add("orbit")
    elif "orbit" in cats and orbit_count == 0:
        orbit_count = 36

    use_ext_steer = pdef["extended_steer"] or ("wheels" in cats)
    use_ext_lights = pdef["extended_lights"]

    plan = {"angles": {}, "orbit": [], "total_files": 0, "unique_renders": 0}
    manifest = {
        "version": 2,
        "preset": args.preset,
        "format": ext,
        "resolution": [args.res_x, args.res_y],
        "transparentBase": True,
        "alphaLights": bool(args.alpha_lights),
        "angles": {},
        "orbit": [],
    }

    for ang in angles:
        spec = CAMERAS[ang]
        zinfo = ANGLE_Z_ORDER[ang]
        a_plan = {"base": None, "steer": [], "steer_aliases": [], "wheels_roll": [], "wheels_spin": [],
                  "steer_spin": [], "mirrors": [], "doors": [], "lights": []}
        a_man = {
            "base": f"{ang}_base.{ext}",
            "steerZ": zinfo["steerZ"],
            "wheelZ": zinfo["wheelZ"],
            "steer": {},
            "wheels": {},
            "mirrors": {},
            "doors": {},
            "lights": {},
        }

        if "base" in cats:
            a_plan["base"] = f"{ang}_base.{ext}"
            plan["total_files"] += 1
            plan["unique_renders"] += 1

        if "steer" in cats:
            if use_ext_steer:
                for skey in ("steer_l2", "steer_l1", "steer_r1", "steer_r2"):
                    fn = f"{ang}_{skey}.{ext}"
                    a_plan["steer"].append((skey, fn))
                    a_man["steer"][skey.replace("steer_", "")] = fn
                    plan["total_files"] += 1
                    plan["unique_renders"] += 1
                # Backward-compatible aliases (copied from steer_l2 / steer_r2, 0 extra render time!)
                for alias_key, src_key in (("steer_l", "steer_l2"), ("steer_r", "steer_r2")):
                    fn = f"{ang}_{alias_key}.{ext}"
                    a_plan["steer_aliases"].append((fn, f"{ang}_{src_key}.{ext}"))
                    a_man["steer"][alias_key.replace("steer_", "")] = fn
                    plan["total_files"] += 1
            else:
                for skey in ("steer_l", "steer_r"):
                    fn = f"{ang}_{skey}.{ext}"
                    a_plan["steer"].append((skey, fn))
                    a_man["steer"][skey.replace("steer_", "")] = fn
                    plan["total_files"] += 1
                    plan["unique_renders"] += 1

        if "wheels" in cats and ang != "top":
            roll_list = []
            for idx in range(WHEEL_ROLL_COUNT):
                fn = f"{ang}_wheel_roll_{idx}.{ext}"
                a_plan["wheels_roll"].append((idx, fn))
                roll_list.append(fn)
                plan["total_files"] += 1
                plan["unique_renders"] += 1
            a_man["wheels"]["roll"] = roll_list

            for spkey in ("wheel_spin_slow", "wheel_spin_fast"):
                fn = f"{ang}_{spkey}.{ext}"
                a_plan["wheels_spin"].append((spkey, fn))
                a_man["wheels"][spkey.replace("wheel_", "")] = fn
                plan["total_files"] += 1
                plan["unique_renders"] += 1

            if "steer" in cats:
                for ssk in ("steer_l2_spin", "steer_l1_spin", "steer_r1_spin", "steer_r2_spin"):
                    fn = f"{ang}_{ssk}.{ext}"
                    a_plan["steer_spin"].append((ssk, fn))
                    a_man["steer"][ssk.replace("steer_", "")] = fn
                    plan["total_files"] += 1
                    plan["unique_renders"] += 1

        if "mirrors" in cats and spec.get("has_mirrors_folded"):
            fn = f"{ang}_mirrors_folded.{ext}"
            a_plan["mirrors"].append(("mirrors_folded", fn))
            a_man["mirrors"]["folded"] = fn
            plan["total_files"] += 1
            plan["unique_renders"] += 1

        if "doors" in cats:
            for dkeys in spec["door_sets"]:
                dkey_str = "trunk" if dkeys == ["trunk"] else "_".join(dkeys)
                fn = f"{ang}_trunk.{ext}" if dkeys == ["trunk"] else f"{ang}_door_{dkey_str}.{ext}"
                a_plan["doors"].append((dkeys, fn))
                a_man["doors"][dkey_str] = {"file": fn, "z": zinfo["doors"].get(dkey_str, 3)}
                plan["total_files"] += 1
                plan["unique_renders"] += 1

        if "lights" in cats:
            lkeys = list(spec["lights_core"])
            if use_ext_lights or ang in ("side_l", "side_r"):
                for lk in spec["lights_extra"]:
                    if lk not in lkeys:
                        lkeys.append(lk)
            for lk in lkeys:
                fn = f"{ang}_{lk}.{ext}"
                a_plan["lights"].append((lk, fn))
                a_man["lights"][lk] = fn
                plan["total_files"] += 1
                plan["unique_renders"] += 1

        plan["angles"][ang] = a_plan
        manifest["angles"][ang] = a_man

    if "orbit" in cats and orbit_count > 0:
        for i in range(orbit_count):
            fn = f"orbit_{i:02d}.{ext}"
            plan["orbit"].append((i, fn))
            manifest["orbit"].append(fn)
            plan["total_files"] += 1
            plan["unique_renders"] += 1

    return plan, manifest


def print_dry_run(plan, manifest, args):
    """Print complete sprite manifest + RTX 3090 timing & bundle size estimates."""
    est_sec_per_render = 2.6 if args.backend == "optix" else 4.2
    est_total_sec = plan["unique_renders"] * est_sec_per_render + 12.0
    avg_kb = 42.0 if args.format == "webp" else 260.0
    est_mb = (plan["total_files"] * avg_kb) / 1024.0

    print("\n" + "=" * 78)
    print(f"  DRY-RUN PLAN — Infiniti M37 (Y51) RTX 3090 Cycles GPU Sprite Kit")
    print("=" * 78)
    print(f"  Preset      : {args.preset}")
    print(f"  Engine      : {args.engine.upper()} (Cycles backend: {args.backend.upper()}, auto-fallback EEVEE Vulkan)")
    print(f"  Resolution  : {args.res_x}x{args.res_y} | Samples: {args.samples} base / {args.light_samples} lights")
    print(f"  Format      : {args.format.upper()} | Transparent Base: True | Alpha Lights: {args.alpha_lights} | Rings: {args.rings}")
    print(f"  Master Blend: {args.blend}")
    print(f"  Output Dir  : {args.out}")
    print("-" * 78)

    for ang, ap in plan["angles"].items():
        cnt = (
            (1 if ap["base"] else 0)
            + len(ap["steer"]) + len(ap["steer_aliases"])
            + len(ap["wheels_roll"]) + len(ap["wheels_spin"]) + len(ap["steer_spin"])
            + len(ap["mirrors"]) + len(ap["doors"]) + len(ap["lights"])
        )
        print(
            f"  [{ang.upper():6s}] {cnt:3d} files | "
            f"base={int(bool(ap['base']))} steer={len(ap['steer'])}+{len(ap['steer_aliases'])}alias "
            f"roll={len(ap['wheels_roll'])} spin={len(ap['wheels_spin'])} steer_spin={len(ap['steer_spin'])} "
            f"mirrors={len(ap['mirrors'])} doors={len(ap['doors'])} lights={len(ap['lights'])}"
        )

    if plan["orbit"]:
        print(f"  [ORBIT ] {len(plan['orbit']):3d} files | orbit_00.{args.format} .. orbit_{len(plan['orbit'])-1:02d}.{args.format} ({360.0/len(plan['orbit']):.1f} deg/step)")

    print("-" * 78)
    print(f"  Total output sprites : {plan['total_files']} (+ manifest.json)")
    print(f"  Unique GPU renders   : {plan['unique_renders']} (aliases copied in <1ms)")
    print(f"  Est. RTX 3090 time   : ~{est_total_sec/60.0:.1f} min ({est_total_sec:.0f}s @ ~{est_sec_per_render:.1f}s/render)")
    print(f"  Est. bundle size     : ~{est_mb:.1f} MB ({args.format.upper()})")
    print("=" * 78 + "\n")


# ---------------- Blender / NumPy Production Engine ----------------
def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(description="Infiniti M37 (Y51) GPU Transparent Sprite Generator (Cycles RTX 3090 + EEVEE Vulkan)")
    ap.add_argument("--blend", type=str, default=DEFAULT_MASTER_BLEND, help="Path to read-only master .blend")
    ap.add_argument("--out", type=str, default=DEFAULT_OUT_DIR, help="Output directory for sprites & manifest.json")
    ap.add_argument("--engine", choices=["auto", "cycles", "eevee"], default="auto", help="Render engine: auto (Cycles OptiX/CUDA if NVIDIA else EEVEE Vulkan), cycles, or eevee")
    ap.add_argument("--backend", choices=["optix", "cuda"], default="optix", help="Cycles GPU backend (optix primary, auto-fallback cuda)")
    ap.add_argument("--preset", choices=["core", "extended", "full"], default="full", help="Sprite catalog preset")
    ap.add_argument("--only", type=str, default="", help="Comma-separated camera angles (hero,front,rear,top,side_l,side_r)")
    ap.add_argument("--categories", type=str, default="", help="Comma-separated categories (base,steer,wheels,doors,lights,mirrors,orbit)")
    ap.add_argument("--orbit", type=int, default=None, help="Number of 360-deg orbit turntable frames (e.g. 24 or 36)")
    ap.add_argument("--samples", type=int, default=None, help="Render samples for base/patches/orbit (default: 96 Cycles / 16 EEVEE)")
    ap.add_argument("--light-samples", type=int, default=None, help="Render samples for light passes (default: 48 Cycles / 12 EEVEE)")
    ap.add_argument("--res", type=str, default=f"{RES_X}x{RES_Y}", help="Resolution WxH (default 1920x1080)")
    ap.add_argument("--format", choices=["webp", "png"], default="webp", help="Output image format (default webp)")
    ap.add_argument("--quality", type=int, default=90, help="WebP encoding quality 1-100 (default 90)")
    ap.add_argument("--alpha-lights", action="store_true", help="Output true-alpha RGBA light glow sprites instead of screen-black")
    ap.add_argument("--rings", action="store_true", help="Include subtle glowing cyan turntable floor rings (OFF by default)")
    ap.add_argument("--resume", action="store_true", help="Skip already-rendered non-empty sprite files")
    ap.add_argument("--dry-run", action="store_true", help="Print exact manifest & estimates without rendering")
    args = ap.parse_args(argv)
    if "x" in args.res.lower():
        ws, hs = args.res.lower().split("x", 1)
        args.res_x, args.res_y = int(ws), int(hs)
    else:
        args.res_x, args.res_y = RES_X, RES_Y
    if args.samples is None:
        args.samples = EEVEE_BASE_SAMPLES if args.engine == "eevee" else BASE_SAMPLES
    if args.light_samples is None:
        args.light_samples = EEVEE_LIGHT_SAMPLES if args.engine == "eevee" else LIGHT_SAMPLES
    return args


def configure_eevee_vulkan(scene):
    """Configure Blender 5.3+ BLENDER_EEVEE on Vulkan GPU (e.g. Intel Iris Xe)."""
    import bpy
    import gpu

    gpu_info = "EEVEE GPU"
    try:
        gpu.init()
        gpu_info = f"{gpu.platform.vendor_get()} | {gpu.platform.renderer_get()} | {gpu.platform.backend_type_get()}"
    except Exception as exc:
        print(f"[WARN] gpu.init() info unavailable: {exc}")

    prefs = bpy.context.preferences
    if hasattr(prefs.system, "gpu_backend"):
        try:
            prefs.system.gpu_backend = 'VULKAN'
        except Exception:
            pass
    if hasattr(prefs.system, "use_gpu_subdivision"):
        prefs.system.use_gpu_subdivision = True

    for eng in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            scene.render.engine = eng
            break
        except Exception:
            pass

    if hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = EEVEE_BASE_SAMPLES
        if hasattr(scene.eevee, "use_taa_reprojection"):
            scene.eevee.use_taa_reprojection = False
        if hasattr(scene.eevee, "use_raytracing"):
            scene.eevee.use_raytracing = False

    print(f"[GPU] {scene.render.engine} ACTIVE -> {gpu_info} | gpu_subdiv={getattr(prefs.system, 'use_gpu_subdivision', None)}")
    return "EEVEE_VULKAN", gpu_info


def configure_render_engine(scene, args):
    """Select Cycles (OPTIX/CUDA) or EEVEE Vulkan based on --engine auto|cycles|eevee."""
    if args.engine == "eevee":
        backend, gpu_names = configure_eevee_vulkan(scene)
        return "eevee", backend, gpu_names
    if args.engine == "cycles":
        backend, gpu_names = configure_cycles_rtx3090(scene, args.backend)
        return "cycles", backend, gpu_names
    # auto: prefer Cycles OptiX/CUDA on RTX 3090, smoothly fall back to EEVEE Vulkan on Intel/AMD iGPU
    try:
        backend, gpu_names = configure_cycles_rtx3090(scene, args.backend)
        return "cycles", backend, gpu_names
    except RuntimeError as exc:
        print(f"[ENGINE] {exc}\n[ENGINE] Auto-falling back to BLENDER_EEVEE Vulkan GPU mode!")
        if args.samples == BASE_SAMPLES:
            args.samples = EEVEE_BASE_SAMPLES
        if args.light_samples == LIGHT_SAMPLES:
            args.light_samples = EEVEE_LIGHT_SAMPLES
        backend, gpu_names = configure_eevee_vulkan(scene)
        return "eevee", backend, gpu_names


def configure_cycles_rtx3090(scene, requested_backend="optix"):
    """Configure Blender Cycles for pure NVIDIA RTX 3090 GPU rendering (OptiX primary, CUDA fallback)."""
    import bpy

    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'GPU'

    cprefs = bpy.context.preferences.addons['cycles'].preferences
    order = ['OPTIX', 'CUDA'] if requested_backend.lower() == 'optix' else ['CUDA', 'OPTIX']
    active_backend = None
    active_gpus = []

    for backend in order:
        try:
            cprefs.compute_device_type = backend
            if hasattr(cprefs, "refresh_devices"):
                cprefs.refresh_devices()
            else:
                cprefs.get_devices()
            gpus = [d for d in cprefs.devices if d.type == backend]
            if gpus:
                active_backend = backend
                active_gpus = gpus
                break
        except Exception as exc:
            print(f"[GPU] Backend {backend} unavailable ({exc}); trying fallback...")

    if not active_backend:
        raise RuntimeError(
            "No NVIDIA OPTIX or CUDA GPU detected in Blender Cycles! "
            "Verify NVIDIA driver >= 535 and run check_rtx3090_env.py."
        )

    for d in cprefs.devices:
        # Pure GPU mode: disable CPU so slow CPU tiles never stall RTX 3090 completion
        d.use = (d.type == active_backend)

    gpu_names = ", ".join(d.name for d in active_gpus)
    print(f"[GPU] Cycles {active_backend} ACTIVE -> {gpu_names} (CPU disabled)")

    # Persistent BVH in 24 GB VRAM + Adaptive Sampling + OptiX AI Denoiser
    scene.render.use_persistent_data = True
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.015
    scene.cycles.adaptive_min_samples = 16
    scene.cycles.use_denoising = True

    denoiser_choice = 'OPTIX' if active_backend == 'OPTIX' else 'OPENIMAGEDENOISE'
    for dn in (denoiser_choice, 'OPENIMAGEDENOISE'):
        try:
            scene.cycles.denoiser = dn
            break
        except Exception:
            pass
    if hasattr(scene.cycles, "denoising_input_passes"):
        try:
            scene.cycles.denoising_input_passes = 'RGB_ALBEDO_NORMAL'
        except Exception:
            pass
    if hasattr(scene.cycles, "denoising_prefilter"):
        try:
            scene.cycles.denoising_prefilter = 'ACCURATE'
        except Exception:
            pass

    # Balanced automotive clearcoat/glass ray depth + firefly clamping
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 5
    scene.cycles.transmission_bounces = 6
    scene.cycles.transparent_max_bounces = 8
    scene.cycles.volume_bounces = 0
    scene.cycles.sample_clamp_direct = 15.0
    scene.cycles.sample_clamp_indirect = 8.0

    # Motion blur defaults (toggled on only for wheel_spin / steer_spin frames)
    scene.render.use_motion_blur = False
    scene.render.motion_blur_shutter = 0.50
    if hasattr(scene.cycles, "motion_blur_position"):
        scene.cycles.motion_blur_position = 'CENTER'
    if hasattr(scene.cycles, "rolling_shutter_type"):
        scene.cycles.rolling_shutter_type = 'NONE'

    return active_backend, gpu_names


def route_island_master(obj_name, xmin, xmax, ymin, ymax, zmin, zmax, comp_mats):
    """Route full-res 1.07M-poly master islands into Doors, Mirrors, Trunk, Wheels, and Calipers."""
    cx = 0.5 * (xmin + xmax)
    cy = 0.5 * (ymin + ymax)
    cz = 0.5 * (zmin + zmax)
    sy = ymax - ymin

    wheel_mats = ("Mat_TireRubber", "Mat_AlloyGunmetal", "Mat_BrakeRotor", "Mat_Chrome")

    # 1. Front wheel rotating assemblies (tire + alloy + rotor + chrome cap; exclude static arch)
    if obj_name in ("model_3", "model_4", "model_6", "model_7", "model_11", "model_13", "model_15", "model_16"):
        if abs(cx) > 0.56 and ymin >= -1.88 and ymax <= -1.14 and zmax < 0.68:
            if any(m in wheel_mats for m in comp_mats):
                return "WheelSpin_FL" if cx > 0 else "WheelSpin_FR"
        # Rear wheel rotating assemblies (covers both standard Y51 & Q70L wheelbases!)
        if abs(cx) > 0.56 and ymin >= 0.90 and ymax <= 1.88 and zmax < 0.68:
            if any(m in wheel_mats for m in comp_mats):
                return "WheelSpin_RL" if cx > 0 else "WheelSpin_RR"

    # 2. Front Akebono brake calipers (steer with front hub, NEVER spin with wheel!)
    if obj_name == "model_17" and "Mat_AkebonoCaliper" in comp_mats:
        if abs(cx) > 0.56 and ymin >= -1.88 and ymax <= -1.14 and zmax < 0.68:
            return "Caliper_FL" if cx > 0 else "Caliper_FR"
        # Rear calipers stay in STATIC (stationary inside rear wheel!)

    # 3. Side mirrors (dedicated power-folding Mirror_L / Mirror_R parented to Door_FL / Door_FR)
    if obj_name == "model_16":
        if abs(cx) > 0.74 and ymin > -0.71 and ymax < -0.49 and 0.93 < cz < 1.12:
            return "Mirror_L" if cx > 0 else "Mirror_R"
    if obj_name == "model_13":
        if abs(cx) > 0.84 and ymin > -0.69 and ymax < -0.49 and 0.95 < cz < 1.08:
            return "Mirror_L" if cx > 0 else "Mirror_R"
    if obj_name == "model_14":
        if sy < 0.30 and abs(cx) > 0.65 and ymin > -0.82 and ymax < -0.48 and 0.91 < cz < 1.12:
            return "Mirror_L" if cx > 0 else "Mirror_R"

    # 4. Door panels, window glass, handles & B/C-pillar sash trim
    if obj_name == "model_15":
        # Rear door lower/mid panel (zmin > 0.30 keeps static lower rocker sill on body!)
        if abs(cx) > 0.68 and ymin > 0.07 and ymax < 1.18 and zmin > 0.30 and zmax < 1.07:
            return "Door_RL" if cx > 0 else "Door_RR"
        # Front door window glass + upper/beltline chrome
        if abs(cx) > 0.54 and ymin > -0.84 and ymax < 0.18 and zmin > 0.91 and sy < 0.85:
            return "Door_FL" if cx > 0 else "Door_FR"
        # Rear door window glass + upper chrome
        if abs(cx) > 0.54 and ymin > 0.19 and ymax < 1.01 and zmin > 0.94 and sy < 0.85:
            return "Door_RL" if cx > 0 else "Door_RR"
        if abs(cx) > 0.54 and ymin > 0.01 and ymax < 0.22 and zmin > 1.30:
            return "Door_FL" if (cy < 0.13 and cx > 0) else ("Door_FR" if cy < 0.13 else ("Door_RL" if cx > 0 else "Door_RR"))

    if obj_name == "model_16":
        if abs(cx) > 0.71 and ymin > -0.99 and ymax < 0.16 and zmin > 0.28 and zmax < 0.99:
            return "Door_FL" if cx > 0 else "Door_FR"
        if abs(cx) > 0.78 and ymin > -0.20 and ymax < 0.11 and 0.79 < cz < 0.89:
            return "Door_FL" if cx > 0 else "Door_FR"
        if abs(cx) > 0.77 and ymin > 0.79 and ymax < 1.09 and 0.82 < cz < 0.92:
            return "Door_RL" if cx > 0 else "Door_RR"
        if "Mat_GlossBlackTrim" in comp_mats and abs(cx) > 0.55 and ymin > 0.04 and ymax < 0.15 and zmin > 0.96 and zmax < 1.32:
            return "Door_FL" if cx > 0 else "Door_FR"
        if "Mat_GlossBlackTrim" in comp_mats and abs(cx) > 0.55 and ymin > 0.12 and ymax < 0.27 and zmin > 0.96 and zmax < 1.32:
            return "Door_RL" if cx > 0 else "Door_RR"
        if "Mat_GlossBlackTrim" in comp_mats and abs(cx) > 0.57 and ymin > 0.92 and ymax < 1.10 and zmin > 1.00 and zmax < 1.28:
            return "Door_RL" if cx > 0 else "Door_RR"
        # Trunk lid + inner trunk taillights/reverse lamps
        if any(m in ("Mat_TailLED", "Mat_TailReverse") for m in comp_mats):
            if xmax < 0.545 and xmin > -0.545 and ymin > 1.88 and 0.76 < cz < 0.96:
                return "Trunk_Lid"
        elif abs(cx) < 0.62 and xmax < 0.62 and xmin > -0.62 and ymin > 1.66 and zmin > 0.61 and zmax < 1.12:
            return "Trunk_Lid"

    if obj_name == "model_13":
        if xmax < 0.545 and xmin > -0.545 and ymin > 1.88 and 0.76 < cz < 0.96:
            return "Trunk_Lid"
    if obj_name == "model_14":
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
    import bpy

    def mk_turn(name):
        m = bpy.data.materials.get(name)
        if not m:
            m = bpy.data.materials.new(name)
            if hasattr(m, "use_nodes") and not m.use_nodes:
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


def rig_fullres_master():
    """Non-destructively rig doors, power-folding mirrors, trunk, 4 rotating wheels, and front steering."""
    import bpy
    import bmesh
    from mathutils import Vector

    t0 = time.time()
    mat_tl, mat_tr = ensure_turn_materials()

    # Clear pre-existing studio props so we install our Cycles Shadow Catcher rig cleanly
    for o in list(bpy.data.objects):
        if not o.name.startswith("model_"):
            bpy.data.objects.remove(o, do_unlink=True)

    for i in range(18):
        o = bpy.data.objects.get(f"model_{i}")
        if o:
            o.location.z += Z_SHIFT
    bpy.context.view_layer.update()

    # 1. Assign independent Left/Right turn signal materials (front corners, mirrors, rear clusters)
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

    # 2. Split islands into bmesh buckets
    bucket_names = (
        list(DOOR_PIVOTS.keys())
        + list(MIRROR_PIVOTS.keys())
        + ["WheelSpin_FL", "WheelSpin_FR", "WheelSpin_RL", "WheelSpin_RR", "Caliper_FL", "Caliper_FR"]
    )
    buckets = {k: bmesh.new() for k in bucket_names}
    bucket_mats = {k: [] for k in bucket_names}
    bucket_mat_map = {k: {} for k in bucket_names}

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
        "model_10", "model_11", "model_13", "model_14", "model_15", "model_16", "model_17",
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

            # Per-face B-pillar bridging chrome split across y=0.13
            if (
                oname in ("model_15", "model_16")
                and abs(0.5 * (xmin + xmax)) > 0.54
                and 0.00 < ymin < 0.14
                and 0.14 < ymax < 0.24
                and zmin > 0.95
                and any(m in ("Mat_Chrome", "Mat_GlossBlackTrim") for m in comp_mats)
            ):
                side_front = "Door_FL" if (xmin + xmax) > 0 else "Door_FR"
                side_rear = "Door_RL" if (xmin + xmax) > 0 else "Door_RR"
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

    # 3. Compute exact concentric rotational center for each of the 4 wheels
    wheel_centers = {}
    for wkey in ("FL", "FR", "RL", "RR"):
        bm = buckets[f"WheelSpin_{wkey}"]
        if len(bm.verts) > 0:
            xs = [v.co.x for v in bm.verts]
            ys = [v.co.y for v in bm.verts]
            zs = [v.co.z for v in bm.verts]
            wheel_centers[wkey] = Vector((0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), 0.5 * (min(zs) + max(zs))))
        else:
            wheel_centers[wkey] = Vector(WHEEL_PIVOTS_NOMINAL[wkey])

    scene = bpy.context.scene

    def finalize_mesh_obj(bname, world_pivot, parent=None, motion_steps=None):
        bm = buckets[bname]
        for v in bm.verts:
            v.co -= world_pivot
        mesh = bpy.data.meshes.new(bname + "_FullRes")
        bm.to_mesh(mesh)
        bm.free()
        for m in bucket_mats[bname]:
            mesh.materials.append(m)
        for p in mesh.polygons:
            p.use_smooth = True
        mesh.update()
        obj = bpy.data.objects.new(bname, mesh)
        scene.collection.objects.link(obj)
        if parent is not None:
            obj.parent = parent
            obj.location = world_pivot - parent.location
        else:
            obj.location = world_pivot
        obj.rotation_mode = 'XYZ'
        if motion_steps is not None and hasattr(obj, "cycles"):
            obj.cycles.use_motion_blur = True
            obj.cycles.motion_steps = motion_steps
        print(f"  [RIG] {bname:14s}: {len(mesh.polygons):6d} polys @ ({world_pivot.x:+.3f}, {world_pivot.y:+.3f}, {world_pivot.z:+.3f})")
        return obj

    # Doors & Trunk
    door_objs = {}
    for dname, pcoords in DOOR_PIVOTS.items():
        door_objs[dname] = finalize_mesh_obj(dname, Vector(pcoords))

    # Power-Folding Mirrors parented to Door_FL / Door_FR
    finalize_mesh_obj("Mirror_L", Vector(MIRROR_PIVOTS["Mirror_L"]), parent=door_objs["Door_FL"])
    finalize_mesh_obj("Mirror_R", Vector(MIRROR_PIVOTS["Mirror_R"]), parent=door_objs["Door_FR"])

    # Nested Front Steering Empties -> Rotating WheelSpin + Stationary Caliper
    for wkey in ("FL", "FR"):
        sp = bpy.data.objects.new(f"SteerPivot_{wkey}", None)
        sp.location = wheel_centers[wkey]
        sp.rotation_mode = 'XYZ'
        scene.collection.objects.link(sp)
        finalize_mesh_obj(f"WheelSpin_{wkey}", wheel_centers[wkey], parent=sp, motion_steps=7)
        finalize_mesh_obj(f"Caliper_{wkey}", wheel_centers[wkey], parent=sp)

    # Rear Rotating Wheels (stationary rear calipers remain in STATIC model_17)
    for wkey in ("RL", "RR"):
        finalize_mesh_obj(f"WheelSpin_{wkey}", wheel_centers[wkey], parent=None, motion_steps=7)

    bpy.context.view_layer.update()
    print(f"[RIG] Full-res 1.07M-poly master rigged (doors + mirrors + 4 wheels + calipers) in {time.time() - t0:.1f}s")
    return wheel_centers


def build_studio_world(scene):
    """Automotive Softbox Studio HDRI World (seen in reflections while film_transparent keeps BG pure alpha)."""
    import bpy

    world = bpy.data.worlds.new("RTX3090_AutoStudio_World")
    scene.world = world
    if hasattr(world, "use_nodes") and not world.use_nodes:
        world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tex_coord.outputs["Generated"], sep.inputs["Vector"])

    abs_x = nt.nodes.new("ShaderNodeMath")
    abs_x.operation = 'ABSOLUTE'
    nt.links.new(sep.outputs["X"], abs_x.inputs[0])

    # Overhead automotive studio softbox
    z_top = nt.nodes.new("ShaderNodeMapRange")
    z_top.clamp = True; z_top.interpolation_type = 'SMOOTHSTEP'
    z_top.inputs["From Min"].default_value = 0.52; z_top.inputs["From Max"].default_value = 0.82
    nt.links.new(sep.outputs["Z"], z_top.inputs["Value"])

    x_top = nt.nodes.new("ShaderNodeMapRange")
    x_top.clamp = True; x_top.interpolation_type = 'SMOOTHSTEP'
    x_top.inputs["From Min"].default_value = 0.14; x_top.inputs["From Max"].default_value = 0.42
    x_top.inputs["To Min"].default_value = 1.0; x_top.inputs["To Max"].default_value = 0.0
    nt.links.new(abs_x.outputs["Value"], x_top.inputs["Value"])

    top_mask = nt.nodes.new("ShaderNodeMath")
    top_mask.operation = 'MULTIPLY'
    nt.links.new(z_top.outputs["Result"], top_mask.inputs[0])
    nt.links.new(x_top.outputs["Result"], top_mask.inputs[1])

    # Horizon rim softbox strip for Y51 Essence side-crease highlights
    z_side_lo = nt.nodes.new("ShaderNodeMapRange")
    z_side_lo.clamp = True; z_side_lo.interpolation_type = 'SMOOTHSTEP'
    z_side_lo.inputs["From Min"].default_value = 0.04; z_side_lo.inputs["From Max"].default_value = 0.14
    nt.links.new(sep.outputs["Z"], z_side_lo.inputs["Value"])

    z_side_hi = nt.nodes.new("ShaderNodeMapRange")
    z_side_hi.clamp = True; z_side_hi.interpolation_type = 'SMOOTHSTEP'
    z_side_hi.inputs["From Min"].default_value = 0.18; z_side_hi.inputs["From Max"].default_value = 0.34
    z_side_hi.inputs["To Min"].default_value = 1.0; z_side_hi.inputs["To Max"].default_value = 0.0
    nt.links.new(sep.outputs["Z"], z_side_hi.inputs["Value"])

    side_mask = nt.nodes.new("ShaderNodeMath")
    side_mask.operation = 'MULTIPLY'
    nt.links.new(z_side_lo.outputs["Result"], side_mask.inputs[0])
    nt.links.new(z_side_hi.outputs["Result"], side_mask.inputs[1])

    mix1 = nt.nodes.new("ShaderNodeMix")
    mix1.data_type = 'RGBA'
    mix1.inputs["A"].default_value = (0.012, 0.018, 0.034, 1.0)
    mix1.inputs["B"].default_value = (0.58, 0.74, 0.98, 1.0)
    nt.links.new(side_mask.outputs["Value"], mix1.inputs["Factor"])

    mix2 = nt.nodes.new("ShaderNodeMix")
    mix2.data_type = 'RGBA'
    mix2.inputs["B"].default_value = (1.60, 1.70, 1.85, 1.0)
    nt.links.new(top_mask.outputs["Value"], mix2.inputs["Factor"])
    nt.links.new(mix1.outputs["Result"], mix2.inputs["A"])

    bg.inputs["Strength"].default_value = 1.15
    nt.links.new(mix2.outputs["Result"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    return bg


def setup_compositor_bloom(scene):
    """Cross-version (Blender 4.2 LTS – 5.3+) Fog Glow compositor setup."""
    import bpy

    if hasattr(scene, "use_nodes"):
        try:
            scene.use_nodes = True
        except Exception:
            pass
    scene.render.use_compositing = True

    nt = getattr(scene, "compositing_node_group", None) or getattr(scene, "node_tree", None)
    if nt is None and hasattr(scene, "compositing_node_group"):
        nt = bpy.data.node_groups.new("RTX3090_Bloom_Comp", 'CompositorNodeTree')
        scene.compositing_node_group = nt
    if nt is None:
        return None

    nt.nodes.clear()
    rl = nt.nodes.new("CompositorNodeRLayers")
    glare = nt.nodes.new("CompositorNodeGlare")

    # Blender 5.x socket API vs Blender 4.2–4.5 property API
    if "Type" in glare.inputs:
        glare.inputs["Type"].default_value = 'Fog Glow'
        if "Quality" in glare.inputs:
            glare.inputs["Quality"].default_value = 'High'
        if "Threshold" in glare.inputs:
            glare.inputs["Threshold"].default_value = 1.15
        if "Size" in glare.inputs:
            glare.inputs["Size"].default_value = 0.72
        if "Strength" in glare.inputs:
            glare.inputs["Strength"].default_value = 0.80
    else:
        glare.glare_type = 'FOG_GLOW'
        glare.quality = 'HIGH'
        glare.threshold = 1.15
        glare.size = 7
        glare.mix = 0.0

    comp = None
    for ntype in ("CompositorNodeComposite", "NodeGroupOutput"):
        try:
            comp = nt.nodes.new(ntype)
            break
        except Exception:
            pass
    if comp is None:
        return None

    nt.links.new(rl.outputs["Image"], glare.inputs["Image"])
    if len(comp.inputs) == 0 and hasattr(nt, "interface"):
        nt.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')
    nt.links.new(glare.outputs["Image"], comp.inputs[0])
    return glare


def build_eevee_shadow_catcher_material():
    """Build true transparent EEVEE contact-shadow catcher using ShaderToRGB + radial falloff."""
    import bpy

    mat = bpy.data.materials.new("Mat_EEVEEShadowCatcher")
    if hasattr(mat, "use_nodes") and not mat.use_nodes:
        mat.use_nodes = True
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = 'BLENDED'
    if hasattr(mat, "use_transparent_shadow"):
        mat.use_transparent_shadow = False

    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")

    # Measure diffuse illumination on floor (bright outside car, dark under chassis/tires)
    diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
    diff.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    diff.inputs["Roughness"].default_value = 1.0
    s2rgb = nt.nodes.new("ShaderNodeShaderToRGB")
    rgb2bw = nt.nodes.new("ShaderNodeRGBToBW")
    nt.links.new(diff.outputs["BSDF"], s2rgb.inputs["Shader"])
    nt.links.new(s2rgb.outputs["Color"], rgb2bw.inputs["Color"])

    # Convert darkness into smooth shadow opacity (tuned for our 6-light automotive studio)
    sh_map = nt.nodes.new("ShaderNodeMapRange")
    sh_map.clamp = True
    sh_map.interpolation_type = 'SMOOTHSTEP'
    sh_map.inputs["From Min"].default_value = 0.08
    sh_map.inputs["From Max"].default_value = 0.78
    sh_map.inputs["To Min"].default_value = 0.94
    sh_map.inputs["To Max"].default_value = 0.0
    nt.links.new(rgb2bw.outputs["Val"], sh_map.inputs["Value"])

    # Strict radial cutoff outside 3.6m so corners are mathematically guaranteed alpha == 0.0
    tcoord = nt.nodes.new("ShaderNodeTexCoord")
    vlen = nt.nodes.new("ShaderNodeVectorMath")
    vlen.operation = 'LENGTH'
    nt.links.new(tcoord.outputs["Object"], vlen.inputs[0])

    rad_map = nt.nodes.new("ShaderNodeMapRange")
    rad_map.clamp = True
    rad_map.interpolation_type = 'SMOOTHSTEP'
    rad_map.inputs["From Min"].default_value = 2.40
    rad_map.inputs["From Max"].default_value = 3.60
    rad_map.inputs["To Min"].default_value = 1.0
    rad_map.inputs["To Max"].default_value = 0.0
    nt.links.new(vlen.outputs["Value"], rad_map.inputs["Value"])

    fac_mul = nt.nodes.new("ShaderNodeMath")
    fac_mul.operation = 'MULTIPLY'
    nt.links.new(sh_map.outputs["Result"], fac_mul.inputs[0])
    nt.links.new(rad_map.outputs["Result"], fac_mul.inputs[1])

    # Pure black shadow mixed with 100% transparent BSDF
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    black_em = nt.nodes.new("ShaderNodeEmission")
    black_em.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    black_em.inputs["Strength"].default_value = 0.0

    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(fac_mul.outputs["Value"], mix_sh.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix_sh.inputs[1])
    nt.links.new(black_em.outputs["Emission"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    return mat


def setup_scene(args):
    import bpy
    from mathutils import Vector

    if not os.path.exists(args.blend):
        raise FileNotFoundError(
            f"Master .blend not found at: {args.blend}\n"
            "Pass --blend \"/path/to/Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend\""
        )

    print(f"[LOAD] Opening read-only 1.07M-poly master: {args.blend}")
    bpy.ops.wm.open_mainfile(filepath=args.blend)
    rig_fullres_master()

    scene = bpy.context.scene
    engine_mode, backend, gpu_names = configure_render_engine(scene, args)

    scene.render.resolution_x = args.res_x
    scene.render.resolution_y = args.res_y
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'

    scene.view_settings.view_transform = 'AgX'
    try:
        scene.view_settings.look = 'AgX - Punchy'
    except Exception:
        pass
    scene.view_settings.exposure = 0.14

    # Calibrate Obsidian Black clearcoat, tire rubber, and glass
    for m in bpy.data.materials:
        if not m.node_tree:
            continue
        bsdf = next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if not bsdf:
            continue
        if engine_mode == "eevee" and m.name in ("Mat_GlassClearLens", "Mat_GlassWindshield", "Mat_GlassTinted", "Mat_TailRedLens"):
            if hasattr(m, "surface_render_method"):
                m.surface_render_method = 'BLENDED'
            if hasattr(m, "show_transparent_back"):
                m.show_transparent_back = False
        if m.name == "Mat_ObsidianBlack":
            bsdf.inputs["Base Color"].default_value = (0.004, 0.006, 0.011, 1.0)
            bsdf.inputs["Metallic"].default_value = 0.25
            if "Coat Weight" in bsdf.inputs:
                bsdf.inputs["Coat Weight"].default_value = 1.0
                bsdf.inputs["Coat Roughness"].default_value = 0.022
        elif m.name == "Mat_TireRubber":
            bsdf.inputs["Base Color"].default_value = (0.016, 0.018, 0.021, 1.0)
            bsdf.inputs["Metallic"].default_value = 0.0
            if not bsdf.inputs["Roughness"].is_linked:
                bsdf.inputs["Roughness"].default_value = 0.88

    bg_env = build_studio_world(scene)
    setup_compositor_bloom(scene)

    # Transparent Shadow Catcher Floor (Cycles native is_shadow_catcher OR EEVEE ShaderToRGB shadow catcher)
    bpy.ops.mesh.primitive_circle_add(vertices=128, radius=24.0, fill_type='NGON', location=(0.0, 0.0, -0.002))
    floor = bpy.context.active_object
    floor.name = "RTX_ShadowCatcher_Floor"
    floor.is_shadow_catcher = (engine_mode == "cycles")
    if engine_mode == "eevee" and hasattr(floor, "visible_shadow"):
        floor.visible_shadow = False

    if engine_mode == "eevee":
        fmat_shadow = build_eevee_shadow_catcher_material()
    else:
        fmat_shadow = bpy.data.materials.new("Mat_ShadowCatcherFloor")
        if hasattr(fmat_shadow, "use_nodes") and not fmat_shadow.use_nodes:
            fmat_shadow.use_nodes = True
        fbsdf = next(n for n in fmat_shadow.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        fbsdf.inputs["Base Color"].default_value = (0.08, 0.08, 0.09, 1.0)
        fbsdf.inputs["Roughness"].default_value = 0.85

    fmat_light = bpy.data.materials.new("Mat_LightCatchFloor")
    if hasattr(fmat_light, "use_nodes") and not fmat_light.use_nodes:
        fmat_light.use_nodes = True
    lbsdf = next(n for n in fmat_light.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    lbsdf.inputs["Base Color"].default_value = (0.014, 0.018, 0.028, 1.0)
    lbsdf.inputs["Roughness"].default_value = 0.42
    if "Specular IOR Level" in lbsdf.inputs:
        lbsdf.inputs["Specular IOR Level"].default_value = 0.35

    floor.data.materials.append(fmat_shadow)

    # Optional turntable cyan rings (OFF by default so car floats cleanly!)
    ring_objs = []
    ring_mat = None
    if args.rings:
        ring_mat = bpy.data.materials.new("Mat_RTXTurntableRing")
        if hasattr(ring_mat, "use_nodes") and not ring_mat.use_nodes:
            ring_mat.use_nodes = True
        rbsdf = next(n for n in ring_mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        rbsdf.inputs["Base Color"].default_value = (0.02, 0.25, 0.45, 1.0)
        rbsdf.inputs["Emission Color"].default_value = (0.22, 0.74, 0.97, 1.0)
        rbsdf.inputs["Emission Strength"].default_value = 1.6
        rbsdf.inputs["Alpha"].default_value = 0.36
        for idx, radius in enumerate((2.75, 3.35)):
            bpy.ops.mesh.primitive_torus_add(
                major_radius=radius, minor_radius=0.008,
                major_segments=128, minor_segments=10,
                location=(0.0, 0.0, 0.003),
            )
            rg = bpy.context.active_object
            rg.name = f"Turntable_Ring_{idx}"
            rg.scale.z = 0.25
            rg.data.materials.append(ring_mat)
            ring_objs.append(rg)

    # Balanced automotive softbox area lights
    studio_lights = []
    light_specs = [
        ("RTX_Top",   ( 0.0,  0.0, 5.8), 480.0, 7.0, (0.92, 0.96, 1.00)),
        ("RTX_Key",   ( 4.8, -4.8, 3.3), 420.0, 5.2, (0.96, 0.98, 1.00)),
        ("RTX_Fill",  (-5.2, -2.6, 3.0), 280.0, 5.4, (0.64, 0.82, 1.00)),
        ("RTX_RimR",  ( 4.2,  5.0, 3.0), 400.0, 5.0, (0.80, 0.90, 1.00)),
        ("RTX_RimL",  (-4.2,  4.6, 2.8), 260.0, 4.8, (0.58, 0.76, 1.00)),
        ("RTX_Front", ( 0.0, -6.4, 1.9), 240.0, 4.5, (0.90, 0.95, 1.00)),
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

    # Dynamic Automotive FX Lights (headlights, fogs, brakes, reverse, blinkers, cabin dome, puddle lamps)
    fx_lights = {}

    def add_fx(name, ltype, loc, target, energy, color, spot_deg=65.0, radius=0.15, parent_obj=None):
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

    add_fx("FX_LowL",      'SPOT',  ( 0.68, -2.36, 0.70), ( 0.42, -4.60, 0.00), 2200.0, (0.74, 0.90, 1.00), 90.0, 0.16)
    add_fx("FX_LowR",      'SPOT',  (-0.68, -2.36, 0.70), (-0.42, -4.60, 0.00), 2200.0, (0.74, 0.90, 1.00), 90.0, 0.16)
    add_fx("FX_HeadGlowL", 'POINT', ( 0.74, -2.26, 0.72), None,                  240.0, (0.78, 0.92, 1.00), radius=0.14)
    add_fx("FX_HeadGlowR", 'POINT', (-0.74, -2.26, 0.72), None,                  240.0, (0.78, 0.92, 1.00), radius=0.14)
    add_fx("FX_FogL",      'SPOT',  ( 0.70, -2.32, 0.36), ( 0.65, -3.90, 0.00), 1350.0, (0.90, 0.96, 1.00), 96.0, 0.14)
    add_fx("FX_FogR",      'SPOT',  (-0.70, -2.32, 0.36), (-0.65, -3.90, 0.00), 1350.0, (0.90, 0.96, 1.00), 96.0, 0.14)
    add_fx("FX_HighL",     'SPOT',  ( 0.64, -2.38, 0.72), ( 0.35, -6.10, 0.04), 5600.0, (0.92, 0.97, 1.00), 100.0, 0.22)
    add_fx("FX_HighR",     'SPOT',  (-0.64, -2.38, 0.72), (-0.35, -6.10, 0.04), 5600.0, (0.92, 0.97, 1.00), 100.0, 0.22)
    add_fx("FX_HighGlowL", 'POINT', ( 0.74, -2.28, 0.73), None,                  600.0, (0.92, 0.97, 1.00), radius=0.18)
    add_fx("FX_HighGlowR", 'POINT', (-0.74, -2.28, 0.73), None,                  600.0, (0.92, 0.97, 1.00), radius=0.18)
    add_fx("FX_BrakeL",    'POINT', ( 0.60,  2.32, 0.85), None,                  340.0, (1.00, 0.015, 0.008), radius=0.14)
    add_fx("FX_BrakeR",    'POINT', (-0.60,  2.32, 0.85), None,                  340.0, (1.00, 0.015, 0.008), radius=0.14)
    add_fx("FX_RevL",      'POINT', ( 0.37,  2.30, 0.85), None,                  290.0, (0.95, 0.98, 1.00), radius=0.12, parent_obj=trunk_obj)
    add_fx("FX_RevR",      'POINT', (-0.37,  2.30, 0.85), None,                  290.0, (0.95, 0.98, 1.00), radius=0.12, parent_obj=trunk_obj)
    add_fx("FX_TurnLF",    'POINT', ( 0.82, -1.92, 0.72), None,                  130.0, (1.00, 0.42, 0.02), radius=0.14)
    add_fx("FX_TurnLM",    'POINT', ( 1.02, -0.58, 1.01), None,                   85.0, (1.00, 0.42, 0.02), radius=0.10, parent_obj=door_fl)
    add_fx("FX_TurnLR",    'POINT', ( 0.68,  2.26, 0.79), None,                   95.0, (1.00, 0.42, 0.02), radius=0.14)
    add_fx("FX_TurnRF",    'POINT', (-0.82, -1.92, 0.72), None,                  130.0, (1.00, 0.42, 0.02), radius=0.14)
    add_fx("FX_TurnRM",    'POINT', (-1.02, -0.58, 1.01), None,                   85.0, (1.00, 0.42, 0.02), radius=0.10, parent_obj=door_fr)
    add_fx("FX_TurnRR",    'POINT', (-0.68,  2.26, 0.79), None,                   95.0, (1.00, 0.42, 0.02), radius=0.14)
    # Warm luxury cabin interior dome lights (front + rear headliner)
    add_fx("FX_CabinF",    'POINT', ( 0.00, -0.15, 1.24), None,                  110.0, (1.00, 0.78, 0.48), radius=0.22)
    add_fx("FX_CabinR",    'POINT', ( 0.00,  0.68, 1.22), None,                   90.0, (1.00, 0.78, 0.48), radius=0.22)
    # Under-mirror / sill luxury courtesy puddle lamps
    add_fx("FX_PuddleL",   'SPOT',  ( 0.95, -0.56, 0.94), ( 1.12, -0.45, 0.00),  340.0, (0.86, 0.95, 1.00), 68.0, 0.08, parent_obj=door_fl)
    add_fx("FX_PuddleR",   'SPOT',  (-0.95, -0.56, 0.94), (-1.12, -0.45, 0.00),  340.0, (0.86, 0.95, 1.00), 68.0, 0.08, parent_obj=door_fr)

    # Flat unlit white/black materials for exact Cycles AA 3D occlusion-aware silhouette masks
    mask_mat = bpy.data.materials.new("__Mat_SilhouetteMask")
    if hasattr(mask_mat, "use_nodes") and not mask_mat.use_nodes:
        mask_mat.use_nodes = True
    nt = mask_mat.node_tree; nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    em.inputs["Strength"].default_value = 1.0
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])

    occ_mat = bpy.data.materials.new("__Mat_SilhouetteOcc")
    if hasattr(occ_mat, "use_nodes") and not occ_mat.use_nodes:
        occ_mat.use_nodes = True
    ont = occ_mat.node_tree; ont.nodes.clear()
    oout = ont.nodes.new("ShaderNodeOutputMaterial")
    oem = ont.nodes.new("ShaderNodeEmission")
    oem.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    oem.inputs["Strength"].default_value = 0.0
    ont.links.new(oem.outputs["Emission"], oout.inputs["Surface"])

    # Camera
    cdata = bpy.data.cameras.new("RTX_SpriteCam")
    cam = bpy.data.objects.new("RTX_SpriteCam", cdata)
    scene.collection.objects.link(cam)
    scene.camera = cam

    return {
        "scene": scene, "cam": cam, "floor": floor,
        "fmat_shadow": fmat_shadow, "fmat_light": fmat_light,
        "studio_lights": studio_lights, "fx_lights": fx_lights,
        "ring_objs": ring_objs, "ring_mat": ring_mat,
        "bg_env": bg_env, "mask_mat": mask_mat, "occ_mat": occ_mat,
        "engine_mode": engine_mode, "backend": backend, "gpu_names": gpu_names,
    }


def set_render_samples(ctx, samples):
    scene = ctx["scene"]
    if ctx["engine_mode"] == "cycles":
        scene.cycles.samples = samples
    elif hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = samples


# ---------------- Rig Control Helpers ----------------
def set_mat_emissive(name, strength, color=None):
    import bpy

    m = bpy.data.materials.get(name)
    if not m or not m.node_tree:
        return
    bsdf = next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if not bsdf:
        return
    if color is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*color, 1.0)
    if "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = strength


def set_studio_mode(ctx, studio_on=True):
    """Toggle between transparent studio mode (shadow catcher ON) and black-BG light-pass mode."""
    scene = ctx["scene"]
    floor = ctx["floor"]
    scene.render.film_transparent = bool(studio_on)
    floor.is_shadow_catcher = bool(studio_on and ctx["engine_mode"] == "cycles")
    floor.data.materials[0] = ctx["fmat_shadow"] if studio_on else ctx["fmat_light"]

    ctx["bg_env"].inputs["Strength"].default_value = 1.15 if studio_on else 0.0
    for lo, e in ctx["studio_lights"]:
        lo.data.energy = e if studio_on else 0.0
    for lo, _ in ctx["fx_lights"].values():
        lo.data.energy = 0.0
    if ctx["ring_mat"] is not None:
        rbsdf = next(n for n in ctx["ring_mat"].node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        rbsdf.inputs["Emission Strength"].default_value = 1.6 if studio_on else 0.0
        for rg in ctx["ring_objs"]:
            rg.hide_render = not studio_on

    set_mat_emissive("Mat_HeadlightDRL",   0.80 if studio_on else 0.0, (0.85, 0.94, 1.00))
    set_mat_emissive("Mat_HeadlightProj",  0.25 if studio_on else 0.0, (0.88, 0.95, 1.00))
    set_mat_emissive("Mat_FogLamp",        0.0,                        (0.90, 0.96, 1.00))
    set_mat_emissive("Mat_AmberReflector", 0.0,                        (1.00, 0.44, 0.02))
    set_mat_emissive("Mat_TailLED",        0.40 if studio_on else 0.0, (1.00, 0.02, 0.015))
    set_mat_emissive("Mat_TailRedLens",    0.10 if studio_on else 0.0, (0.80, 0.015, 0.015))
    set_mat_emissive("Mat_TailReverse",    0.0,                        (0.96, 0.98, 1.00))
    set_mat_emissive("Mat_TurnLeft",       0.0,                        (1.00, 0.44, 0.02))
    set_mat_emissive("Mat_TurnRight",      0.0,                        (1.00, 0.44, 0.02))
    set_mat_emissive("Mat_RearReflector",  0.08 if studio_on else 0.0, (0.48, 0.01, 0.01))


def clear_wheel_keyframes():
    import bpy

    for wname in ("WheelSpin_FL", "WheelSpin_FR", "WheelSpin_RL", "WheelSpin_RR"):
        obj = bpy.data.objects.get(wname)
        if obj and obj.animation_data:
            obj.animation_data_clear()


def reset_rig(scene):
    import bpy

    clear_wheel_keyframes()
    scene.render.use_motion_blur = False
    scene.frame_set(2)
    rig_names = (
        list(DOOR_PIVOTS.keys())
        + list(MIRROR_PIVOTS.keys())
        + ["SteerPivot_FL", "SteerPivot_FR", "WheelSpin_FL", "WheelSpin_FR", "WheelSpin_RL", "WheelSpin_RR"]
    )
    for name in rig_names:
        o = bpy.data.objects.get(name)
        if o:
            o.rotation_mode = 'XYZ'
            o.rotation_euler = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()


def pose_doors(scene, dkeys):
    import bpy

    reset_rig(scene)
    for dkey in dkeys:
        obj_name, axis, rad = DOOR_ANGLES[dkey]
        obj = bpy.data.objects.get(obj_name)
        if obj:
            obj.rotation_mode = 'XYZ'
            obj.rotation_euler = (rad, 0.0, 0.0) if axis == "X" else (0.0, 0.0, rad)
    bpy.context.view_layer.update()


def pose_mirrors_folded(scene):
    import bpy

    reset_rig(scene)
    for mname, rad in MIRROR_FOLD_RAD.items():
        obj = bpy.data.objects.get(mname)
        if obj:
            obj.rotation_mode = 'XYZ'
            obj.rotation_euler = (0.0, 0.0, rad)
    bpy.context.view_layer.update()


def pose_steering(scene, rad):
    import bpy

    reset_rig(scene)
    for sname in ("SteerPivot_FL", "SteerPivot_FR"):
        obj = bpy.data.objects.get(sname)
        if obj:
            obj.rotation_mode = 'XYZ'
            obj.rotation_euler = (0.0, 0.0, rad)
    bpy.context.view_layer.update()


def pose_wheel_roll(scene, roll_idx):
    import bpy

    reset_rig(scene)
    ang = roll_idx * WHEEL_ROLL_STEP_RAD
    for wname in ("WheelSpin_FL", "WheelSpin_FR", "WheelSpin_RL", "WheelSpin_RR"):
        obj = bpy.data.objects.get(wname)
        if obj:
            obj.rotation_mode = 'XYZ'
            obj.rotation_euler = (ang, 0.0, 0.0)
    bpy.context.view_layer.update()


def pose_wheel_spin_blur(scene, spin_rad, steer_rad=0.0, front_only=False):
    """Keyframe smooth linear X-rotation across frames 1..3 for true Cycles angular motion blur."""
    import bpy

    reset_rig(scene)
    if abs(steer_rad) > 1e-6:
        for sname in ("SteerPivot_FL", "SteerPivot_FR"):
            obj = bpy.data.objects.get(sname)
            if obj:
                obj.rotation_euler = (0.0, 0.0, steer_rad)

    targets = ("WheelSpin_FL", "WheelSpin_FR") if front_only else (
        "WheelSpin_FL", "WheelSpin_FR", "WheelSpin_RL", "WheelSpin_RR"
    )
    for wname in targets:
        obj = bpy.data.objects.get(wname)
        if not obj:
            continue
        obj.rotation_mode = 'XYZ'
        for frame, val in ((1, -0.5 * spin_rad), (2, 0.0), (3, 0.5 * spin_rad)):
            obj.rotation_euler = (val, 0.0, 0.0)
            obj.keyframe_insert(data_path="rotation_euler", index=0, frame=frame)
        # Ensure linear interpolation across shutter window
        if obj.animation_data and obj.animation_data.action:
            act = obj.animation_data.action
            fcurves = getattr(act, "fcurves", None)
            if fcurves is not None:
                for fc in fcurves:
                    for kp in fc.keyframe_points:
                        kp.interpolation = 'LINEAR'

    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 0.50
    scene.frame_set(2)
    bpy.context.view_layer.update()


def aim_camera(cam, loc, target, lens):
    import bpy
    from mathutils import Vector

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


# ---------------- Rendering, Compositing & Image Processing ----------------
_TMP_RENDER_SEQ = 0


def render_to_array(scene, tmp_png, res_x, res_y):
    import bpy
    import numpy as np
    global _TMP_RENDER_SEQ

    base_no_ext, ext = os.path.splitext(tmp_png)
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'

    last_err = None
    for attempt in range(4):
        _TMP_RENDER_SEQ += 1
        slot_path = f"{base_no_ext}_{_TMP_RENDER_SEQ % 8}{ext}"
        scene.render.filepath = slot_path
        try:
            bpy.ops.render.render(write_still=True)
            img = bpy.data.images.load(slot_path, check_existing=False)
            arr = np.array(img.pixels[:], dtype=np.float32).reshape((res_y, res_x, 4))
            bpy.data.images.remove(img)
            try:
                os.remove(slot_path)
            except OSError:
                pass
            return arr
        except RuntimeError as exc:
            last_err = exc
            time.sleep(0.25 * (attempt + 1))
    raise last_err


def render_cycles_silhouette_mask(ctx, target_names, pose_closed_fn, pose_open_fn, tmp_png, res_x, res_y, single_pose=False):
    """Cycles/EEVEE AA 3D occlusion-aware white silhouette mask with safe IN-PLACE material restore."""
    import bpy
    import numpy as np

    scene = ctx["scene"]
    floor = ctx["floor"]
    mask_mat = ctx["mask_mat"]
    occ_mat = ctx["occ_mat"]
    is_cycles = (ctx["engine_mode"] == "cycles")

    saved_mats = []
    saved_hide = {}
    prev_samples = scene.cycles.samples if is_cycles else (scene.eevee.taa_render_samples if hasattr(scene, "eevee") else EEVEE_BASE_SAMPLES)
    prev_denoise = scene.cycles.use_denoising if is_cycles else False
    prev_bounces = scene.cycles.max_bounces if is_cycles else 0
    prev_vt = scene.view_settings.view_transform
    prev_look = scene.view_settings.look
    prev_exp = scene.view_settings.exposure
    prev_comp = getattr(scene, "use_nodes", True)
    prev_use_comp = scene.render.use_compositing
    prev_film = scene.render.film_transparent
    prev_sc = floor.is_shadow_catcher
    prev_bg = ctx["bg_env"].inputs["Strength"].default_value

    if is_cycles:
        scene.cycles.samples = MASK_SAMPLES
        scene.cycles.use_denoising = False
        scene.cycles.max_bounces = 0
    elif hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = EEVEE_MASK_SAMPLES
    scene.render.film_transparent = False
    floor.is_shadow_catcher = False
    scene.render.use_compositing = False
    if hasattr(scene, "use_nodes"):
        try:
            scene.use_nodes = False
        except Exception:
            pass
    ctx["bg_env"].inputs["Strength"].default_value = 0.0
    scene.view_settings.view_transform = 'Standard'
    try:
        scene.view_settings.look = 'None'
    except Exception:
        pass
    scene.view_settings.exposure = 0.0

    seen_meshes = set()
    for o in bpy.data.objects:
        if o.type != 'MESH':
            continue
        saved_hide[o.name] = o.hide_render
        if o.name.startswith("Turntable_Ring_") or o.name == "RTX_ShadowCatcher_Floor":
            o.hide_render = True
            continue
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

    try:
        pose_closed_fn()
        sil_closed = render_to_array(scene, tmp_png, res_x, res_y)[:, :, 0]
        if single_pose:
            sil_open = sil_closed
        else:
            pose_open_fn()
            sil_open = render_to_array(scene, tmp_png, res_x, res_y)[:, :, 0]
    finally:
        # Restore material slots IN-PLACE (never clear() multi-material meshes -> preserves polygon material_index!)
        for mesh, orig in saved_mats:
            if len(orig) == 0:
                mesh.materials.clear()
            else:
                for idx, m in enumerate(orig):
                    mesh.materials[idx] = m
        for oname, h in saved_hide.items():
            o = bpy.data.objects.get(oname)
            if o:
                o.hide_render = h
        if is_cycles:
            scene.cycles.samples = prev_samples
            scene.cycles.use_denoising = prev_denoise
            scene.cycles.max_bounces = prev_bounces
        elif hasattr(scene, "eevee"):
            scene.eevee.taa_render_samples = prev_samples
        scene.render.film_transparent = prev_film
        floor.is_shadow_catcher = prev_sc
        scene.render.use_compositing = prev_use_comp
        if hasattr(scene, "use_nodes"):
            try:
                scene.use_nodes = prev_comp
            except Exception:
                pass
        ctx["bg_env"].inputs["Strength"].default_value = prev_bg
        scene.view_settings.view_transform = prev_vt
        try:
            scene.view_settings.look = prev_look
        except Exception:
            pass
        scene.view_settings.exposure = prev_exp

    sil = np.clip(np.maximum(sil_closed, sil_open), 0.0, 1.0)
    sil[sil < 0.004] = 0.0
    return sil


def render_spin_blur_array(ctx, spin_rad, steer_rad, front_only, tmp_png, res_x, res_y, base_samples, fast=True):
    """Render spinning wheels with Cycles native angular motion blur OR EEVEE multi-subframe radial averaging."""
    import bpy
    import numpy as np

    scene = ctx["scene"]
    if ctx["engine_mode"] == "cycles":
        set_render_samples(ctx, base_samples)
        set_studio_mode(ctx, studio_on=True)
        pose_wheel_spin_blur(scene, spin_rad, steer_rad, front_only=front_only)
        return render_to_array(scene, tmp_png, res_x, res_y)

    # EEVEE: render N evenly-spaced rotational subframes across a spoke period and average cleanly!
    n_sub = 6 if fast else 5
    arc_rad = (2.0 * math.pi / 5.0) if fast else math.radians(42.0)  # 72 deg full 5-spoke period for silky highway disc
    sub_samples = max(4, base_samples // 4)
    set_render_samples(ctx, sub_samples)
    set_studio_mode(ctx, studio_on=True)

    targets = ("WheelSpin_FL", "WheelSpin_FR") if front_only else (
        "WheelSpin_FL", "WheelSpin_FR", "WheelSpin_RL", "WheelSpin_RR"
    )
    accum_rgb = np.zeros((res_y, res_x, 3), dtype=np.float32)
    accum_a = np.zeros((res_y, res_x), dtype=np.float32)

    for s_idx in range(n_sub):
        reset_rig(scene)
        if abs(steer_rad) > 1e-6:
            for sname in ("SteerPivot_FL", "SteerPivot_FR"):
                o = bpy.data.objects.get(sname)
                if o:
                    o.rotation_euler = (0.0, 0.0, steer_rad)
        ang = (s_idx / float(n_sub)) * arc_rad
        for wname in targets:
            o = bpy.data.objects.get(wname)
            if o:
                o.rotation_euler = (ang, 0.0, 0.0)
        bpy.context.view_layer.update()
        sub = render_to_array(scene, tmp_png, res_x, res_y)
        accum_rgb += sub[:, :, :3] * sub[:, :, 3:4]
        accum_a += sub[:, :, 3]

    out = np.zeros((res_y, res_x, 4), dtype=np.float32)
    avg_a = np.clip(accum_a / float(n_sub), 0.0, 1.0)
    safe_a = np.maximum(accum_a, 1e-6)[:, :, None]
    out[:, :, :3] = np.where(avg_a[:, :, None] > 0.002, np.clip(accum_rgb / safe_a, 0.0, 1.0), 0.0)
    out[:, :, 3] = avg_a
    set_render_samples(ctx, base_samples)
    return out


def gaussian_blur_2d(arr2d, sigma):
    import numpy as np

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
    import numpy as np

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
    import numpy as np

    h, w, c = rgb.shape
    if sigma >= 10.0 and (h % 4 == 0) and (w % 4 == 0):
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


def apply_optical_bloom_and_edge_fade(l_arr, lkey, alpha_lights=False):
    """Multi-scale cinema optical bloom + smooth edge-fade vignette to exact 0.0 at frame borders."""
    import numpy as np

    rgb = l_arr[:, :, :3].copy()
    bright = np.maximum(rgb - 0.22, 0.0)
    if lkey == "highbeam":
        b1 = gaussian_blur_rgb(bright, 5.0) * 1.35
        b2 = gaussian_blur_rgb(bright, 18.0) * 1.10
        b3 = gaussian_blur_rgb(bright, 48.0) * 0.80
        k_streak = np.exp(-0.5 * (np.arange(-60, 61, dtype=np.float32) / 22.0) ** 2)
        k_streak /= k_streak.sum()
        pad_s = np.pad(bright, ((0, 0), (60, 60), (0, 0)), mode='constant')
        streak = np.zeros_like(rgb)
        for i, w in enumerate(k_streak):
            streak += w * pad_s[:, i:i + rgb.shape[1], :]
        streak = gaussian_blur_rgb(streak, 2.2) * 1.05
        res = rgb * 1.20 + b1 + b2 + b3 + streak
    elif lkey in ("lowbeam", "fog"):
        b1 = gaussian_blur_rgb(bright, 4.0) * 1.10
        b2 = gaussian_blur_rgb(bright, 14.0) * 0.80
        b3 = gaussian_blur_rgb(bright, 36.0) * 0.50
        res = rgb * 1.18 + b1 + b2 + b3
    elif lkey.startswith("brake"):
        b1 = gaussian_blur_rgb(bright, 4.5) * 1.10
        b2 = gaussian_blur_rgb(bright, 16.0) * 0.78
        b3 = gaussian_blur_rgb(bright, 36.0) * 0.42
        res = rgb * 1.15 + b1 + b2 + b3
    elif lkey in ("interior", "puddle_l", "puddle_r"):
        b1 = gaussian_blur_rgb(bright, 4.0) * 0.90
        b2 = gaussian_blur_rgb(bright, 14.0) * 0.65
        res = rgb * 1.12 + b1 + b2
    else:
        b1 = gaussian_blur_rgb(bright, 3.5) * 1.00
        b2 = gaussian_blur_rgb(bright, 12.0) * 0.72
        res = rgb * 1.15 + b1 + b2

    res = np.clip(res, 0.0, 1.0)

    # Smooth edge-fade vignette to exact 0.0 before frame edges (zero rectangular screen-blend edge!)
    h, w = res.shape[:2]
    fade = max(32, int(min(h, w) * 0.085))
    wy = np.ones(h, dtype=np.float32)
    wx = np.ones(w, dtype=np.float32)
    ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
    ramp = ramp * ramp * (3.0 - 2.0 * ramp)
    wy[:fade] = ramp; wy[-fade:] = ramp[::-1]
    wx[:fade] = ramp; wx[-fade:] = ramp[::-1]
    res *= (wy[:, None] * wx[None, :])[:, :, None]
    res = np.where(res < 0.008, 0.0, res)

    out = np.zeros((h, w, 4), dtype=np.float32)
    if alpha_lights:
        # True-alpha RGBA light sprite for normal-blended compositing
        a = np.clip(res.max(axis=2) * 1.15, 0.0, 1.0)
        a[a < 0.006] = 0.0
        safe_a = np.maximum(a, 1e-4)[:, :, None]
        out[:, :, :3] = np.where(a[:, :, None] > 0.0, np.clip(res / safe_a, 0.0, 1.0), 0.0)
        out[:, :, 3] = a
    else:
        out[:, :, :3] = res
        out[:, :, 3] = 1.0
    return out


def make_transparent_patch(base_arr, open_arr, sil_aa):
    """Build halo-free transparent RGBA patch from Cycles shadow-catcher base/open renders + AA mask."""
    import numpy as np

    # Dilate exterior shadow ROI 14px around moving silhouette to catch new door/wheel contact shadow
    roi = (sil_aa > 0.05).astype(np.float32)
    for _ in range(14):
        p = np.pad(roi, 1, mode='edge')
        roi = np.maximum.reduce([
            p[1:-1, 1:-1], p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]
        ])

    # Shadow catcher encodes floor contact shadow purely in alpha (RGB~0); capture new shadow delta
    sh_delta = np.maximum(0.0, open_arr[:, :, 3] - base_arr[:, :, 3])
    sh_raw = np.clip(sh_delta, 0.0, 1.0) * roi * (1.0 - sil_aa)
    sh_alpha = gaussian_blur_2d(sh_raw, 1.4) * (1.0 - sil_aa)
    sh_alpha = np.where(sh_alpha < 0.006, 0.0, sh_alpha)

    fg_alpha = sil_aa * open_arr[:, :, 3]
    alpha = np.clip(np.maximum(fg_alpha, sh_alpha), 0.0, 1.0)
    alpha[alpha < 0.004] = 0.0

    fg_weight = np.clip(fg_alpha / np.maximum(alpha, 1e-6), 0.0, 1.0)[:, :, None]
    out = np.zeros_like(open_arr)
    out[:, :, :3] = open_arr[:, :, :3] * fg_weight
    out[:, :, 3] = alpha
    zero = (alpha == 0.0)
    out[zero, :3] = 0.0
    return out


def save_array_as_file(arr, out_path, res_x, res_y, fmt='WEBP', quality=90, is_rgba=True):
    import bpy
    import numpy as np

    use_alpha = (arr.shape[2] == 4 and (fmt == 'PNG' or is_rgba))
    img = bpy.data.images.new("__tmp_save_rtx", width=res_x, height=res_y, alpha=use_alpha)
    img.pixels.foreach_set(arr.astype(np.float32).ravel())
    scene = bpy.context.scene
    scene.render.image_settings.file_format = fmt
    scene.render.image_settings.color_mode = 'RGBA' if use_alpha else 'RGB'
    scene.render.image_settings.quality = quality
    if fmt == 'PNG':
        scene.render.image_settings.compression = 85
    img.save_render(out_path, scene=scene)
    bpy.data.images.remove(img)


def should_skip(path, resume):
    return resume and os.path.isfile(path) and os.path.getsize(path) > 256


def apply_light_state(ctx, lkey):
    """Activate strictly partitioned emissives & FX lights for a single light layer."""
    scene = ctx["scene"]
    fx = ctx["fx_lights"]
    reset_rig(scene)
    set_studio_mode(ctx, studio_on=False)

    if lkey == "drl":
        set_mat_emissive("Mat_HeadlightDRL", 16.0, (0.86, 0.95, 1.00))
    elif lkey in ("parking", "parking_trunk"):
        if lkey == "parking_trunk":
            pose_doors(scene, ["trunk"])
        set_mat_emissive("Mat_HeadlightDRL",   14.0, (0.84, 0.94, 1.00))
        set_mat_emissive("Mat_AmberReflector",  5.5, (1.00, 0.42, 0.02))
        set_mat_emissive("Mat_TailLED",        10.0, (1.00, 0.02, 0.015))
        set_mat_emissive("Mat_TailRedLens",     2.2, (0.90, 0.015, 0.015))
        set_mat_emissive("Mat_RearReflector",   0.8, (0.75, 0.015, 0.015))
    elif lkey == "fog":
        set_mat_emissive("Mat_FogLamp", 24.0, (0.90, 0.96, 1.00))
        for fn in ("FX_FogL", "FX_FogR"):
            fx[fn][0].data.energy = fx[fn][1]
    elif lkey == "lowbeam":
        set_mat_emissive("Mat_HeadlightProj", 34.0, (0.86, 0.95, 1.00))
        for fn in ("FX_LowL", "FX_LowR", "FX_HeadGlowL", "FX_HeadGlowR"):
            fx[fn][0].data.energy = fx[fn][1]
    elif lkey == "highbeam":
        set_mat_emissive("Mat_HeadlightProj", 62.0, (0.96, 0.99, 1.00))
        for fn in ("FX_HighL", "FX_HighR", "FX_HighGlowL", "FX_HighGlowR"):
            fx[fn][0].data.energy = fx[fn][1]
    elif lkey in ("brake", "brake_trunk"):
        if lkey == "brake_trunk":
            pose_doors(scene, ["trunk"])
        set_mat_emissive("Mat_TailLED",    32.0, (1.00, 0.02, 0.015))
        set_mat_emissive("Mat_TailRedLens", 6.5, (0.95, 0.015, 0.015))
        for fn in ("FX_BrakeL", "FX_BrakeR"):
            fx[fn][0].data.energy = fx[fn][1]
    elif lkey in ("reverse", "reverse_trunk"):
        if lkey == "reverse_trunk":
            pose_doors(scene, ["trunk"])
        set_mat_emissive("Mat_TailReverse", 28.0, (0.96, 0.98, 1.00))
        for fn in ("FX_RevL", "FX_RevR"):
            fx[fn][0].data.energy = fx[fn][1]
    elif lkey in ("turn_l", "turn_l_door", "turn_l_trunk"):
        if lkey == "turn_l_door":
            pose_doors(scene, ["fl"])
        elif lkey == "turn_l_trunk":
            pose_doors(scene, ["trunk"])
        set_mat_emissive("Mat_TurnLeft", 30.0, (1.00, 0.45, 0.02))
        for fn in ("FX_TurnLF", "FX_TurnLM", "FX_TurnLR"):
            fx[fn][0].data.energy = fx[fn][1]
    elif lkey in ("turn_r", "turn_r_door", "turn_r_trunk"):
        if lkey == "turn_r_door":
            pose_doors(scene, ["fr"])
        elif lkey == "turn_r_trunk":
            pose_doors(scene, ["trunk"])
        set_mat_emissive("Mat_TurnRight", 30.0, (1.00, 0.45, 0.02))
        for fn in ("FX_TurnRF", "FX_TurnRM", "FX_TurnRR"):
            fx[fn][0].data.energy = fx[fn][1]
    elif lkey == "interior":
        for fn in ("FX_CabinF", "FX_CabinR"):
            fx[fn][0].data.energy = fx[fn][1]
    elif lkey == "puddle_l":
        fx["FX_PuddleL"][0].data.energy = fx["FX_PuddleL"][1]
    elif lkey == "puddle_r":
        fx["FX_PuddleR"][0].data.energy = fx["FX_PuddleR"][1]

    import bpy
    bpy.context.view_layer.update()


def main():
    args = parse_args()
    plan, manifest = build_render_plan(args)

    if args.dry_run:
        print_dry_run(plan, manifest, args)
        return

    import bpy

    t0 = time.time()
    os.makedirs(args.out, exist_ok=True)
    fmt = args.format.upper()
    tmp_png = os.path.join(args.out, f"_tmp_rtx3090_{os.getpid()}.png")

    ctx = setup_scene(args)
    scene = ctx["scene"]
    cam = ctx["cam"]
    rendered_files = 0
    total_bytes = 0

    try:
        for ang, ap in plan["angles"].items():
            spec = CAMERAS[ang]
            print(f"\n=== [{ang.upper()}] Cycles {ctx['backend']} {args.res_x}x{args.res_y} ===")
            aim_camera(cam, spec["loc"], spec["target"], spec["lens"])

            # Need base_arr if rendering base or any patch on this angle
            needs_base_mem = any([
                ap["base"] and not should_skip(os.path.join(args.out, ap["base"]), args.resume),
                any(not should_skip(os.path.join(args.out, fn), args.resume) for _, fn in ap["steer"]),
                any(not should_skip(os.path.join(args.out, fn), args.resume) for _, fn in ap["wheels_roll"]),
                any(not should_skip(os.path.join(args.out, fn), args.resume) for _, fn in ap["wheels_spin"]),
                any(not should_skip(os.path.join(args.out, fn), args.resume) for _, fn in ap["steer_spin"]),
                any(not should_skip(os.path.join(args.out, fn), args.resume) for _, fn in ap["mirrors"]),
                any(not should_skip(os.path.join(args.out, fn), args.resume) for _, fn in ap["doors"]),
            ])

            base_arr = None
            if needs_base_mem:
                set_render_samples(ctx, args.samples)
                reset_rig(scene)
                set_studio_mode(ctx, studio_on=True)
                base_arr = render_to_array(scene, tmp_png, args.res_x, args.res_y)
                if ap["base"]:
                    bp = os.path.join(args.out, ap["base"])
                    if not should_skip(bp, args.resume):
                        save_array_as_file(base_arr, bp, args.res_x, args.res_y, fmt=fmt, quality=args.quality, is_rgba=True)
                        sz = os.path.getsize(bp); rendered_files += 1; total_bytes += sz
                        print(f"  [OK] {ap['base']} ({sz // 1024} KB)")

            # 1. Stationary Front-Wheel Steering Patches (cache steer silhouettes for steer_*_spin!)
            front_wheel_targets = {"WheelSpin_FL", "WheelSpin_FR", "Caliper_FL", "Caliper_FR"}
            all_wheel_targets = {"WheelSpin_FL", "WheelSpin_FR", "WheelSpin_RL", "WheelSpin_RR"}
            steer_sil_cache = {}
            all_wheel_sil = None

            for skey, fn in ap["steer"]:
                out_p = os.path.join(args.out, fn)
                if should_skip(out_p, args.resume):
                    print(f"  [SKIP] {fn}")
                    continue
                rad = STEER_ANGLES_EXTENDED.get(skey, STEER_ANGLES_CORE.get(skey, 0.0))
                sil = render_cycles_silhouette_mask(
                    ctx, front_wheel_targets,
                    lambda: reset_rig(scene),
                    lambda r=rad: pose_steering(scene, r),
                    tmp_png, args.res_x, args.res_y,
                )
                steer_sil_cache[skey] = sil
                set_render_samples(ctx, args.samples)
                set_studio_mode(ctx, studio_on=True)
                pose_steering(scene, rad)
                arr = render_to_array(scene, tmp_png, args.res_x, args.res_y)
                patch = make_transparent_patch(base_arr, arr, sil)
                save_array_as_file(patch, out_p, args.res_x, args.res_y, fmt=fmt, quality=args.quality, is_rgba=True)
                sz = os.path.getsize(out_p); rendered_files += 1; total_bytes += sz
                print(f"  [OK] {fn} ({sz // 1024} KB)")

            for alias_fn, src_fn in ap["steer_aliases"]:
                src_p = os.path.join(args.out, src_fn)
                dst_p = os.path.join(args.out, alias_fn)
                if os.path.isfile(src_p) and not should_skip(dst_p, args.resume):
                    shutil.copy2(src_p, dst_p)
                    sz = os.path.getsize(dst_p); rendered_files += 1; total_bytes += sz
                    print(f"  [ALIAS] {alias_fn} <- {src_fn} ({sz // 1024} KB)")

            # 2. Rolling Wheel Patches (6 incremental X-roll angles across all 4 wheels; single shared silhouette!)
            for idx, fn in ap["wheels_roll"]:
                out_p = os.path.join(args.out, fn)
                if should_skip(out_p, args.resume):
                    print(f"  [SKIP] {fn}")
                    continue
                if all_wheel_sil is None:
                    all_wheel_sil = render_cycles_silhouette_mask(
                        ctx, all_wheel_targets,
                        lambda: reset_rig(scene),
                        lambda: reset_rig(scene),
                        tmp_png, args.res_x, args.res_y, single_pose=True,
                    )
                set_render_samples(ctx, args.samples)
                set_studio_mode(ctx, studio_on=True)
                pose_wheel_roll(scene, idx)
                arr = render_to_array(scene, tmp_png, args.res_x, args.res_y)
                patch = make_transparent_patch(base_arr, arr, all_wheel_sil)
                save_array_as_file(patch, out_p, args.res_x, args.res_y, fmt=fmt, quality=args.quality, is_rgba=True)
                sz = os.path.getsize(out_p); rendered_files += 1; total_bytes += sz
                print(f"  [OK] {fn} ({sz // 1024} KB)")

            # 3. Motion-Blur Spinning Wheels (Slow & Fast — Cycles native OR EEVEE multi-subframe radial blur!)
            for spkey, fn in ap["wheels_spin"]:
                out_p = os.path.join(args.out, fn)
                if should_skip(out_p, args.resume):
                    print(f"  [SKIP] {fn}")
                    continue
                if all_wheel_sil is None:
                    all_wheel_sil = render_cycles_silhouette_mask(
                        ctx, all_wheel_targets,
                        lambda: reset_rig(scene),
                        lambda: reset_rig(scene),
                        tmp_png, args.res_x, args.res_y, single_pose=True,
                    )
                spin_rad = SPIN_BLUR_RAD[spkey]
                arr = render_spin_blur_array(
                    ctx, spin_rad, 0.0, False, tmp_png, args.res_x, args.res_y,
                    args.samples, fast=(spkey == "wheel_spin_fast"),
                )
                patch = make_transparent_patch(base_arr, arr, all_wheel_sil)
                save_array_as_file(patch, out_p, args.res_x, args.res_y, fmt=fmt, quality=args.quality, is_rgba=True)
                sz = os.path.getsize(out_p); rendered_files += 1; total_bytes += sz
                print(f"  [OK] {fn} ({sz // 1024} KB)")

            # 4. Combined Steered + Spinning Front Wheels (reuses cached steer silhouette!)
            for ssk, fn in ap["steer_spin"]:
                out_p = os.path.join(args.out, fn)
                if should_skip(out_p, args.resume):
                    print(f"  [SKIP] {fn}")
                    continue
                srad = STEER_SPIN_ANGLES[ssk]
                sp_rad = SPIN_BLUR_RAD["steer_spin"]
                base_skey = ssk.replace("_spin", "")
                sil = steer_sil_cache.get(base_skey)
                if sil is None:
                    sil = render_cycles_silhouette_mask(
                        ctx, front_wheel_targets,
                        lambda: reset_rig(scene),
                        lambda st=srad: pose_steering(scene, st),
                        tmp_png, args.res_x, args.res_y,
                    )
                    steer_sil_cache[base_skey] = sil
                arr = render_spin_blur_array(
                    ctx, sp_rad, srad, True, tmp_png, args.res_x, args.res_y,
                    args.samples, fast=True,
                )
                patch = make_transparent_patch(base_arr, arr, sil)
                save_array_as_file(patch, out_p, args.res_x, args.res_y, fmt=fmt, quality=args.quality, is_rgba=True)
                sz = os.path.getsize(out_p); rendered_files += 1; total_bytes += sz
                print(f"  [OK] {fn} ({sz // 1024} KB)")

            # 5. Power-Folding Mirrors Patch
            for _, fn in ap["mirrors"]:
                out_p = os.path.join(args.out, fn)
                if should_skip(out_p, args.resume):
                    print(f"  [SKIP] {fn}")
                    continue
                sil = render_cycles_silhouette_mask(
                    ctx, {"Mirror_L", "Mirror_R"},
                    lambda: reset_rig(scene),
                    lambda: pose_mirrors_folded(scene),
                    tmp_png, args.res_x, args.res_y,
                )
                set_render_samples(ctx, args.samples)
                set_studio_mode(ctx, studio_on=True)
                pose_mirrors_folded(scene)
                arr = render_to_array(scene, tmp_png, args.res_x, args.res_y)
                patch = make_transparent_patch(base_arr, arr, sil)
                save_array_as_file(patch, out_p, args.res_x, args.res_y, fmt=fmt, quality=args.quality, is_rgba=True)
                sz = os.path.getsize(out_p); rendered_files += 1; total_bytes += sz
                print(f"  [OK] {fn} ({sz // 1024} KB)")

            # 6. Door & Trunk Patches (include child mirrors when FL/FR open!)
            for dkeys, fn in ap["doors"]:
                out_p = os.path.join(args.out, fn)
                if should_skip(out_p, args.resume):
                    print(f"  [SKIP] {fn}")
                    continue
                target_names = set(DOOR_ANGLES[k][0] for k in dkeys)
                if "fl" in dkeys:
                    target_names.add("Mirror_L")
                if "fr" in dkeys:
                    target_names.add("Mirror_R")
                sil = render_cycles_silhouette_mask(
                    ctx, target_names,
                    lambda: reset_rig(scene),
                    lambda dk=dkeys: pose_doors(scene, dk),
                    tmp_png, args.res_x, args.res_y,
                )
                set_render_samples(ctx, args.samples)
                set_studio_mode(ctx, studio_on=True)
                pose_doors(scene, dkeys)
                arr = render_to_array(scene, tmp_png, args.res_x, args.res_y)
                patch = make_transparent_patch(base_arr, arr, sil)
                save_array_as_file(patch, out_p, args.res_x, args.res_y, fmt=fmt, quality=args.quality, is_rgba=True)
                sz = os.path.getsize(out_p); rendered_files += 1; total_bytes += sz
                print(f"  [OK] {fn} ({sz // 1024} KB)")

            # 7. Partitioned Optical Light Passes (edge-faded screen black OR --alpha-lights RGBA)
            for lkey, fn in ap["lights"]:
                out_p = os.path.join(args.out, fn)
                if should_skip(out_p, args.resume):
                    print(f"  [SKIP] {fn}")
                    continue
                set_render_samples(ctx, args.light_samples)
                apply_light_state(ctx, lkey)
                l_arr = render_to_array(scene, tmp_png, args.res_x, args.res_y)
                l_out = apply_optical_bloom_and_edge_fade(l_arr, lkey, alpha_lights=args.alpha_lights)
                save_array_as_file(
                    l_out, out_p, args.res_x, args.res_y,
                    fmt=fmt, quality=max(85, args.quality - 2), is_rgba=bool(args.alpha_lights),
                )
                sz = os.path.getsize(out_p); rendered_files += 1; total_bytes += sz
                print(f"  [OK] {fn} ({sz // 1024} KB)")

        # 8. 360-Degree Transparent Turntable Orbit Frames (framed wide enough for bumper-to-bumper 90/270-deg sides)
        if plan["orbit"]:
            print(f"\n=== [ORBIT] Rendering {len(plan['orbit'])} transparent 360-deg frames ===")
            set_render_samples(ctx, args.samples)
            reset_rig(scene)
            set_studio_mode(ctx, studio_on=True)
            orbit_r = 7.75
            orbit_z = 1.54
            orbit_lens = 42.0
            base_az = math.atan2(4.05, -4.75)  # Start cleanly aligned with Hero 3/4 angle
            n_frames = len(plan["orbit"])
            for idx, fn in plan["orbit"]:
                out_p = os.path.join(args.out, fn)
                if should_skip(out_p, args.resume):
                    print(f"  [SKIP] {fn}")
                    continue
                az = base_az + (2.0 * math.pi * idx / n_frames)
                loc = (orbit_r * math.sin(az), orbit_r * math.cos(az), orbit_z)
                aim_camera(cam, loc, (0.0, 0.0, 0.60), orbit_lens)
                arr = render_to_array(scene, tmp_png, args.res_x, args.res_y)
                save_array_as_file(arr, out_p, args.res_x, args.res_y, fmt=fmt, quality=args.quality, is_rgba=True)
                sz = os.path.getsize(out_p); rendered_files += 1; total_bytes += sz
                print(f"  [OK] {fn} ({sz // 1024} KB)")

        # Write manifest.json for automatic dashboard discovery
        manifest_path = os.path.join(args.out, "manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump(manifest, mf, indent=2)
        print(f"\n[MANIFEST] Wrote {manifest_path}")
    finally:
        base_no_ext, ext = os.path.splitext(tmp_png)
        for cand in [tmp_png] + [f"{base_no_ext}_{i}{ext}" for i in range(8)]:
            if os.path.exists(cand):
                try:
                    os.remove(cand)
                except OSError:
                    pass

    elapsed = time.time() - t0
    print(f"\n=== DONE: {rendered_files} sprites rendered ({total_bytes / 1024:.0f} KB / {total_bytes / (1024 * 1024):.2f} MB) in {elapsed:.1f}s ===")


if __name__ == "__main__":
    main()
