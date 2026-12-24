#!/usr/bin/env bash
# Linux / Ubuntu / Cloud GPU Launcher for the Infiniti M37 (Y51) RTX 3090 Cycles GPU Sprite Kit.
# Auto-detects Blender (4.2 LTS - 5.3+), checks nvidia-smi, validates master .blend, and runs Cycles GPU.
#
# Examples:
#   ./run_rtx3090.sh --check-only
#   ./run_rtx3090.sh --preset full --dry-run
#   ./run_rtx3090.sh --blend ~/models/Infiniti_Q70_ObsidianBlack.blend --preset full --resume

set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RENDER_SCRIPT="${KIT_DIR}/render_m37_rtx3090.py"
CHECK_SCRIPT="${KIT_DIR}/check_rtx3090_env.py"

BLEND=""
OUT="${KIT_DIR}/output_sprites"
PRESET="full"
BACKEND="optix"
ONLY=""
CATEGORIES=""
ORBIT=""
SAMPLES="96"
LIGHT_SAMPLES="48"
RES="1920x1080"
FORMAT="webp"
QUALITY="90"
ALPHA_LIGHTS="0"
RINGS="0"
RESUME="0"
DRY_RUN="0"
CHECK_ONLY="0"
BLENDER_BIN="${BLENDER_BIN:-}"

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]
  --blend PATH          Path to read-only master .blend file
  --out DIR             Output directory (default: ./output_sprites)
  --preset NAME         core | extended | full (default: full)
  --backend NAME        optix | cuda (default: optix, auto-fallback cuda)
  --only ANGLES         Comma-separated angles (hero,front,rear,top,side_l,side_r)
  --categories LIST     Comma-separated categories (base,steer,wheels,doors,lights,mirrors,orbit)
  --orbit N             Number of 360-deg orbit frames (e.g. 36)
  --samples N           Cycles samples for base/patches/orbit (default: 96)
  --light-samples N     Cycles samples for light passes (default: 48)
  --res WxH             Resolution (default: 1920x1080)
  --format FMT          webp | png (default: webp)
  --quality N           WebP quality 1-100 (default: 90)
  --alpha-lights        Render RGBA true-alpha light sprites instead of screen-black
  --rings               Enable optional cyan turntable floor rings (OFF by default)
  --resume              Skip already-rendered non-empty sprite files
  --dry-run             Print manifest & timing/size estimate without rendering
  --check-only          Run check_rtx3090_env.py GPU/OptiX/CUDA preflight only
  --blender PATH        Explicit path to blender binary
  -h, --help            Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --blend)         BLEND="$2"; shift 2 ;;
    --out)           OUT="$2"; shift 2 ;;
    --preset)        PRESET="$2"; shift 2 ;;
    --backend)       BACKEND="$2"; shift 2 ;;
    --only)          ONLY="$2"; shift 2 ;;
    --categories)    CATEGORIES="$2"; shift 2 ;;
    --orbit)         ORBIT="$2"; shift 2 ;;
    --samples)       SAMPLES="$2"; shift 2 ;;
    --light-samples) LIGHT_SAMPLES="$2"; shift 2 ;;
    --res)           RES="$2"; shift 2 ;;
    --format)        FORMAT="$2"; shift 2 ;;
    --quality)       QUALITY="$2"; shift 2 ;;
    --alpha-lights)  ALPHA_LIGHTS="1"; shift ;;
    --rings)         RINGS="1"; shift ;;
    --resume)        RESUME="1"; shift ;;
    --dry-run)       DRY_RUN="1"; shift ;;
    --check-only)    CHECK_ONLY="1"; shift ;;
    --blender)       BLENDER_BIN="$2"; shift 2 ;;
    -h|--help)       usage; exit 0 ;;
    *)               echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

# Auto-detect Blender binary
if [[ -z "${BLENDER_BIN}" ]]; then
  for cand in "$(command -v blender 2>/dev/null || true)" \
              "/usr/local/bin/blender" \
              "/snap/bin/blender" \
              "/opt/blender/blender" \
              "/usr/bin/blender"; do
    if [[ -n "${cand}" && -x "${cand}" ]]; then
      BLENDER_BIN="${cand}"
      break
    fi
  done
fi

if [[ -z "${BLENDER_BIN}" || ! -x "${BLENDER_BIN}" ]]; then
  echo "ERROR: Blender (4.2 LTS - 5.3+) not found. Install Blender or pass --blender /path/to/blender" >&2
  exit 1
fi

# Auto-locate master .blend if omitted
if [[ -z "${BLEND}" ]]; then
  if [[ -f "${KIT_DIR}/Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend" ]]; then
    BLEND="${KIT_DIR}/Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend"
  else
    BLEND="${HOME}/Downloads/Infiniti Q70 Hybrid L (Y51) 2015/Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend"
  fi
fi

echo "=== Infiniti M37 (Y51) RTX 3090 Cycles GPU Render Kit ==="
echo "Blender : ${BLENDER_BIN} ($("${BLENDER_BIN}" --version | head -n 1))"

if command -v nvidia-smi >/dev/null 2>&1; then
  GPU_LINE="$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader | head -n 1 || true)"
  echo "GPU     : ${GPU_LINE}"
else
  echo "WARNING : nvidia-smi not found — verify NVIDIA GPU drivers are installed." >&2
fi

if [[ "${CHECK_ONLY}" == "1" ]]; then
  CHECK_ARGS=(--background --python "${CHECK_SCRIPT}" --)
  if [[ -n "${BLEND}" ]]; then
    CHECK_ARGS+=(--blend "${BLEND}")
  fi
  exec "${BLENDER_BIN}" "${CHECK_ARGS[@]}"
fi

if [[ "${DRY_RUN}" != "1" && ! -f "${BLEND}" ]]; then
  echo "ERROR: Master .blend not found at: ${BLEND}" >&2
  echo "Copy the .blend into ${KIT_DIR}/ or pass --blend /path/to/master.blend" >&2
  exit 2
fi

PY_ARGS=(
  --blend "${BLEND}"
  --out "${OUT}"
  --preset "${PRESET}"
  --backend "${BACKEND}"
  --samples "${SAMPLES}"
  --light-samples "${LIGHT_SAMPLES}"
  --res "${RES}"
  --format "${FORMAT}"
  --quality "${QUALITY}"
)
[[ -n "${ONLY}" ]]         && PY_ARGS+=(--only "${ONLY}")
[[ -n "${CATEGORIES}" ]]   && PY_ARGS+=(--categories "${CATEGORIES}")
[[ -n "${ORBIT}" ]]        && PY_ARGS+=(--orbit "${ORBIT}")
[[ "${ALPHA_LIGHTS}" == "1" ]] && PY_ARGS+=(--alpha-lights)
[[ "${RINGS}" == "1" ]]    && PY_ARGS+=(--rings)
[[ "${RESUME}" == "1" ]]   && PY_ARGS+=(--resume)
[[ "${DRY_RUN}" == "1" ]]  && PY_ARGS+=(--dry-run)

echo "Preset  : ${PRESET} | Backend: ${BACKEND^^} | Out: ${OUT}"
"${BLENDER_BIN}" --background --python "${RENDER_SCRIPT}" -- "${PY_ARGS[@]}"

if [[ "${DRY_RUN}" != "1" && -d "${OUT}" ]]; then
  COUNT="$(find "${OUT}" -maxdepth 1 -type f -name "*.${FORMAT}" | wc -l | tr -d ' ')"
  SIZE_HR="$(du -sh "${OUT}" | awk '{print $1}')"
  echo ""
  echo "Completed: ${COUNT} .${FORMAT} sprites + manifest.json (${SIZE_HR}) in ${OUT}"
fi
