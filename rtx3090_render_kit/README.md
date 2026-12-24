# Infiniti M37 / Q70 (Y51) — RTX 3090 Cycles GPU Transparent Sprite Render Kit

Self-contained, portable Blender **Cycles GPU (OptiX / CUDA)** render kit engineered for an **NVIDIA GeForce RTX 3090 (24 GB VRAM)** on Windows or Linux (including RunPod / Vast.ai / Lambda cloud GPU instances).

Renders a **true transparent-background** Full HD (`1920x1080`) studio sprite pack with:
- **Zero dark rectangular box**: `film_transparent = True` + Cycles `is_shadow_catcher = True` floor renders soft, ray-traced transparent contact shadows underneath the car so it floats naturally over the dashboard UI (turntable rings are **OFF** by default; pass `--rings` to opt in).
- **Cycles OptiX RT Cores + AI Denoiser**: Pure GPU rendering (`OPTIX` primary, automatic `CUDA` fallback, CPU disabled to eliminate slow-tile stalls) with `use_persistent_data = True` so the 1.07M-polygon BVH builds once in 24 GB VRAM.
- **Full 4-Wheel Rigging & Motion Blur**:
  - Auto-centered rotating `WheelSpin_FL/FR/RL/RR` (tire + alloy + rotor) separated from stationary `Mat_AkebonoCaliper` (front calipers steer with `SteerPivot_FL/FR` but never spin!).
  - Multi-angle steering: `steer_l2` (+20°), `steer_l1` (+10°), `steer_r1` (-10°), `steer_r2` (-20°), plus zero-cost `steer_l` / `steer_r` aliases.
  - 6-frame rolling wheels (`wheel_roll_0..5`) across 1 spoke period (12° steps).
  - Native Cycles angular motion-blur wheels (`wheel_spin_slow`, `wheel_spin_fast`, `motion_steps = 7`) + combined steered & spinning front wheels (`steer_l2_spin..steer_r2_spin`).
- **Expanded Angles, Body States & Lights**:
  - 6 studio angles (`hero`, `front`, `rear`, `top`, `side_l`, `side_r`) + **36-frame transparent 360° orbit** (`orbit_00..35.webp`).
  - Power-folding side mirrors (`mirrors_folded`).
  - Standalone `drl`, `parking`, `fog`, `lowbeam`, `highbeam`, `brake`, `reverse` (including `hero_reverse` / `hero_reverse_trunk`), `turn_l/r` (+ `_door` & `_trunk`), `rear_turn_r_door`, warm cabin `interior` dome light, and `puddle_l` / `puddle_r` under-mirror ground glow.
  - All light passes apply a smooth 5.5% border vignette to exact `0.0` (zero rectangular edge on `mix-blend-mode: screen`), or pass `--alpha-lights` for true-alpha RGBA light sprites.
- **Automatic `manifest.json` (Schema v2)**: Written directly into `--out` so `assets/m37_sprites.js` auto-discovers every new angle, wheel animation, mirror state, light pass, and 360° orbit frame with **zero 404s**.

---

## Contents of `rtx3090_render_kit/`

| File | Purpose |
|---|---|
| `render_m37_rtx3090.py` | Main Blender Cycles OptiX/CUDA sprite generator (Blender 4.2 LTS – 5.3+) |
| `run_rtx3090.ps1` | Windows PowerShell launcher (auto-detects Blender, checks `nvidia-smi`, validates `.blend`) |
| `run_rtx3090.sh` | Linux / Ubuntu / Cloud GPU bash launcher |
| `check_rtx3090_env.py` | Quick Blender GPU / OptiX / CUDA / VRAM preflight check |
| `sprite_manifest_spec.json` | Static reference catalog of all sprites in `core`, `extended`, and `full` presets |
| `README.md` | This guide |

---

## 1. Prerequisites on the RTX 3090 Machine

- **GPU**: NVIDIA GeForce RTX 3090 (24 GB VRAM) — also works on RTX 3080/4080/4090/A5000/A6000.
- **NVIDIA Driver**: **535+** (Windows Game Ready / Studio Driver or Linux `nvidia-driver-535` / `550`+) with OptiX / CUDA runtime.
- **Blender**: **Blender 4.2 LTS through Blender 5.3+** (no external pip packages required; uses Blender's bundled NumPy).
- **Master `.blend` file** (read-only — never modified by the script):
  - `Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend` (~38.6 MB)
  - Copy this `.blend` either directly into `rtx3090_render_kit/` (auto-detected!) or anywhere on disk and pass `--blend` / `-Blend`.

---

## 2. Quick Start — Windows (PowerShell)

```powershell
cd path\to\rtx3090_render_kit

# Step 1: Verify RTX 3090 OptiX/CUDA detection and .blend path (renders nothing)
.\run_rtx3090.ps1 -CheckOnly -Blend "D:\Models\Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend"

# Step 2: Dry-run to inspect the exact sprite manifest, counts, and RTX 3090 ETA
.\run_rtx3090.ps1 -Preset full -DryRun

# Step 3: Render the complete transparent pack (280 Full HD sprites + manifest.json)
.\run_rtx3090.ps1 -Blend "D:\Models\Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend" -Preset full -Resume
```

---

## 3. Quick Start — Linux / Ubuntu / Cloud GPU

```bash
cd /path/to/rtx3090_render_kit
chmod +x run_rtx3090.sh

# Step 1: Verify RTX 3090 OptiX/CUDA detection
./run_rtx3090.sh --check-only --blend /data/Infiniti_Q70_ObsidianBlack.blend

# Step 2: Dry-run manifest & timing estimate
./run_rtx3090.sh --preset full --dry-run

# Step 3: Render the complete transparent pack (resumable if interrupted)
./run_rtx3090.sh --blend /data/Infiniti_Q70_ObsidianBlack.blend --preset full --resume
```

*(Headless Ubuntu tip: Blender background Cycles OptiX/CUDA requires no X11 display; install `libxrender1 libxi6 libxkbcommon0 libgl1` if using a minimal cloud container.)*

---

## 4. Presets, Expected Render Times & Bundle Sizes (RTX 3090 OptiX)

| Preset | Angles | Features Included | Output Files | Unique GPU Renders | Est. RTX 3090 Time (OptiX, 96/48 spp) | Est. WebP Bundle |
|---|---|---|---:|---:|---:|---:|
| **`core`** | `hero`, `front`, `rear`, `top` | Transparent bases + shadow catcher, `steer_l/r`, all doors/trunk, core lights | **73** | 73 | **~3–4 min** | ~3.0 MB |
| **`extended`** | `hero`, `front`, `rear`, `top` | Everything in `core` + multi-angle steer (`l2/l1/r1/r2`), 6 rolling wheel frames, Cycles motion-blur spin (`slow/fast` + `steer_*_spin`), `mirrors_folded`, `drl`, `fog`, `interior`, `puddle_l/r`, `hero_reverse`, `rear_turn_r_door`, `turn_*_trunk` | **168** | 160 | **~7–8 min** | ~6.8 MB |
| **`full`** | `hero`, `front`, `rear`, `top`, `side_l`, `side_r` + **360° Orbit (36)** | Everything in `extended` + left/right side profile angles + 36 transparent 360° turntable frames (`orbit_00..35.webp`) | **280** | 268 | **~11–13 min** | ~11.5 MB |

### Useful CLI Examples

```bash
# Run on an Intel Iris Xe / AMD Vulkan iGPU using EEVEE transparent shadow catcher
./run_rtx3090.ps1 -Engine eevee -Preset full -Orbit 24 -Resume

# Force CUDA backend instead of OptiX on NVIDIA GPU
./run_rtx3090.sh --engine cycles --preset full --backend cuda --resume

# Render only hero + front angles with higher sample count (128 spp)
./run_rtx3090.sh --preset extended --only hero,front --samples 128

# Render ONLY the 36-frame transparent 360-deg orbit turntable
./run_rtx3090.sh --only hero --categories orbit --orbit 36

# Render true-alpha RGBA light sprites instead of screen-blended black
./run_rtx3090.sh --preset extended --alpha-lights

# Re-enable the optional cyan floor turntable rings
./run_rtx3090.sh --preset core --rings
```

---

## 5. Installing the Rendered Pack into `obddash` (Web + Android APK)

Once rendering completes, `output_sprites/` will contain all `.webp` sprites plus `manifest.json` (`"transparentBase": true`).

### Windows PowerShell Copy Commands

```powershell
$src = "path\to\rtx3090_render_kit\output_sprites"
$repo = "c:\Users\Sayed Ali\Desktop\obddash"

# 1. Replace desktop dashboard sprites (clean old files first so no stale assets remain)
Remove-Item "$repo\assets\sprites\*" -Force
Copy-Item "$src\*.webp", "$src\manifest.json" "$repo\assets\sprites\" -Force

# 2. Sync to Android head-unit APK assets
Remove-Item "$repo\android\app\src\main\assets\sprites\*" -Force
Copy-Item "$src\*.webp", "$src\manifest.json" "$repo\android\app\src\main\assets\sprites\" -Force
```

Then reload `http://localhost:8765/` (or rebuild the Android APK via `android/build.sh`):
- `assets/m37_sprites.js` automatically reads `manifest.json`, detects `"transparentBase": true`, disables the legacy dark-box edge mask so the car floats natively with its Cycles shadow catcher directly on the dashboard card, enables `Side L` / `Side R` camera pills, animates rolling/spinning wheels with vehicle speed, enables multi-angle steering + folded mirrors + interior/puddle/DRL/fog lights, and upgrades the `Orbit` button to smooth 360° turntable playback & pointer-drag scrubbing!
