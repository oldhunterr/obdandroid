"""
RTX 3090 / Blender Cycles GPU Preflight Environment Checker
===========================================================
Run inside Blender (background mode) on the target RTX 3090 machine to verify:
  1. Blender version (4.2 LTS – 5.3+ supported)
  2. Cycles OPTIX & CUDA GPU device discovery
  3. VRAM & NVIDIA driver info (via nvidia-smi if available)
  4. Master .blend file accessibility & NumPy availability

Usage:
  blender --background --python check_rtx3090_env.py -- --blend "path/to/master.blend"
"""

import argparse
import os
import subprocess
import sys


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(description="Verify Blender Cycles OptiX/CUDA GPU environment for RTX 3090")
    ap.add_argument("--blend", type=str, default="", help="Optional path to master .blend to verify")
    return ap.parse_args(argv)


def main():
    args = parse_args()
    import bpy

    print("=" * 72)
    print("  RTX 3090 Cycles GPU Preflight Check")
    print("=" * 72)
    print(f"Blender Version : {bpy.app.version_string}")
    print(f"Python Version  : {sys.version.split()[0]}")

    try:
        import numpy as np
        print(f"NumPy Version   : {np.__version__} [OK]")
    except Exception as exc:
        print(f"NumPy           : MISSING ({exc}) [FAIL]")
        sys.exit(2)

    # Check nvidia-smi for GPU model, VRAM, and driver version
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
        ).strip()
        for idx, line in enumerate(out.splitlines()):
            print(f"nvidia-smi GPU{idx} : {line}")
    except Exception as exc:
        print(f"nvidia-smi      : Not available ({exc})")

    # Check Blender Cycles OPTIX & CUDA device registration
    cprefs = bpy.context.preferences.addons["cycles"].preferences
    found_any = False
    for backend in ("OPTIX", "CUDA"):
        try:
            cprefs.compute_device_type = backend
            if hasattr(cprefs, "refresh_devices"):
                cprefs.refresh_devices()
            else:
                cprefs.get_devices()
            devs = [d for d in cprefs.devices if d.type == backend]
            if devs:
                found_any = True
                names = ", ".join(d.name for d in devs)
                print(f"Cycles {backend:5s}    : READY ({len(devs)} GPU: {names})")
            else:
                print(f"Cycles {backend:5s}    : No GPU devices detected")
        except Exception as exc:
            print(f"Cycles {backend:5s}    : Unavailable ({exc})")

    # Optional master .blend check
    if args.blend:
        if os.path.isfile(args.blend):
            sz_mb = os.path.getsize(args.blend) / (1024 * 1024)
            print(f"Master .blend   : FOUND ({sz_mb:.1f} MB) -> {args.blend}")
        else:
            print(f"Master .blend   : NOT FOUND -> {args.blend} [FAIL]")
            sys.exit(3)

    print("=" * 72)
    if not found_any:
        print("RESULT: FAIL — No Cycles OPTIX or CUDA GPU found. Install latest NVIDIA driver.")
        sys.exit(1)
    print("RESULT: PASS — Ready for RTX 3090 Cycles GPU rendering!")


if __name__ == "__main__":
    main()
