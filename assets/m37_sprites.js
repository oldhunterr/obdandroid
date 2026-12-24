// 2012 Infiniti M37 (Y51) Obsidian Black — Zero-WebGL 60 FPS Full HD Layered Studio Sprite Viewer
// Auto-discovers /assets/sprites/manifest.json (zero 404s, instant fallback to built-in 73-sprite pack):
// - Transparent-background RGBA Cycles sprites (transparentBase: true) float natively over dashboard cards
// - Opaque studio sprites (transparentBase: false) apply a feathered 4-edge + corner CSS alpha mask so
//   there is zero hard dark rectangular box inside the dashboard card
// - Supports multi-angle steering (l2/l1/r1/r2 + steer_*_spin + legacy l/r), moving/rolling & motion-blur
//   spinning wheels (wheel_roll_0..5, wheel_spin_slow/fast), side_l/side_r angles, real 360° turntable
//   orbit playback with pointer-drag scrubbing (orbit_00..35), folded mirrors, and all exterior/cabin lights!

(function () {
  "use strict";

  const DEFAULT_Z = {
    hero:   { steerZ: 6, wheelZ: 5, doors: { trunk: 2, rr: 3, fr: 3, fr_rr: 3, rl: 4, fl: 5, fl_rl: 5 } },
    front:  { steerZ: 5, wheelZ: 4, doors: { rr: 2, rl: 2, fr: 3, fr_rr: 3, fl: 4, fl_rl: 4, trunk: 2 } },
    rear:   { steerZ: 2, wheelZ: 2, doors: { fr: 3, rr: 3, fr_rr: 3, fl: 4, rl: 5, fl_rl: 5, trunk: 6 } },
    top:    { steerZ: 2, wheelZ: 2, doors: { fl: 3, fr: 3, rl: 3, rr: 3, fl_rl: 3, fr_rr: 3, trunk: 4 } },
    side_l: { steerZ: 6, wheelZ: 5, doors: { trunk: 2, fr: 2, rr: 2, fr_rr: 2, rl: 4, fl: 5, fl_rl: 5 } },
    side_r: { steerZ: 6, wheelZ: 5, doors: { trunk: 2, fl: 2, rl: 2, fl_rl: 2, rr: 4, fr: 5, fr_rr: 5 } }
  };

  const DEFAULT_MANIFEST = {
    version: 2,
    format: "webp",
    resolution: [1920, 1080],
    transparentBase: false,
    alphaLights: false,
    angles: {
      hero: {
        base: "hero_base.webp",
        steerZ: 6,
        wheelZ: 6,
        steer: { l: "hero_steer_l.webp", r: "hero_steer_r.webp" },
        wheels: {},
        mirrors: {},
        doors: {
          trunk: { file: "hero_trunk.webp",      z: 2 },
          rr:    { file: "hero_door_rr.webp",    z: 3 },
          fr:    { file: "hero_door_fr.webp",    z: 3 },
          fr_rr: { file: "hero_door_fr_rr.webp", z: 3 },
          rl:    { file: "hero_door_rl.webp",    z: 4 },
          fl:    { file: "hero_door_fl.webp",    z: 5 },
          fl_rl: { file: "hero_door_fl_rl.webp", z: 5 }
        },
        lights: {
          parking:     "hero_parking.webp",
          lowbeam:     "hero_lowbeam.webp",
          highbeam:    "hero_highbeam.webp",
          brake:       "hero_brake.webp",
          turn_l:      "hero_turn_l.webp",
          turn_l_door: "hero_turn_l_door.webp",
          turn_r:      "hero_turn_r.webp",
          turn_r_door: "hero_turn_r_door.webp"
        }
      },
      front: {
        base: "front_base.webp",
        steerZ: 5,
        wheelZ: 5,
        steer: { l: "front_steer_l.webp", r: "front_steer_r.webp" },
        wheels: {},
        mirrors: {},
        doors: {
          rr:    { file: "front_door_rr.webp",    z: 2 },
          rl:    { file: "front_door_rl.webp",    z: 2 },
          fr:    { file: "front_door_fr.webp",    z: 3 },
          fr_rr: { file: "front_door_fr_rr.webp", z: 3 },
          fl:    { file: "front_door_fl.webp",    z: 4 },
          fl_rl: { file: "front_door_fl_rl.webp", z: 4 }
        },
        lights: {
          parking:     "front_parking.webp",
          lowbeam:     "front_lowbeam.webp",
          highbeam:    "front_highbeam.webp",
          turn_l:      "front_turn_l.webp",
          turn_l_door: "front_turn_l_door.webp",
          turn_r:      "front_turn_r.webp",
          turn_r_door: "front_turn_r_door.webp"
        }
      },
      rear: {
        base: "rear_base.webp",
        steerZ: 2,
        wheelZ: 2,
        steer: { l: "rear_steer_l.webp", r: "rear_steer_r.webp" },
        wheels: {},
        mirrors: {},
        doors: {
          fr:    { file: "rear_door_fr.webp",    z: 3 },
          rr:    { file: "rear_door_rr.webp",    z: 3 },
          fr_rr: { file: "rear_door_fr_rr.webp", z: 3 },
          fl:    { file: "rear_door_fl.webp",    z: 4 },
          rl:    { file: "rear_door_rl.webp",    z: 5 },
          fl_rl: { file: "rear_door_fl_rl.webp", z: 5 },
          trunk: { file: "rear_trunk.webp",      z: 6 }
        },
        lights: {
          parking:       "rear_parking.webp",
          parking_trunk: "rear_parking_trunk.webp",
          brake:         "rear_brake.webp",
          brake_trunk:   "rear_brake_trunk.webp",
          reverse:       "rear_reverse.webp",
          reverse_trunk: "rear_reverse_trunk.webp",
          turn_l:        "rear_turn_l.webp",
          turn_l_door:   "rear_turn_l_door.webp",
          turn_r:        "rear_turn_r.webp"
        }
      },
      top: {
        base: "top_base.webp",
        steerZ: 2,
        wheelZ: 2,
        steer: { l: "top_steer_l.webp", r: "top_steer_r.webp" },
        wheels: {},
        mirrors: {},
        doors: {
          fl:    { file: "top_door_fl.webp", z: 3 },
          fr:    { file: "top_door_fr.webp", z: 3 },
          rl:    { file: "top_door_rl.webp", z: 3 },
          rr:    { file: "top_door_rr.webp", z: 3 },
          trunk: { file: "top_trunk.webp",   z: 4 }
        },
        lights: {
          parking:       "top_parking.webp",
          parking_trunk: "top_parking_trunk.webp",
          lowbeam:       "top_lowbeam.webp",
          highbeam:      "top_highbeam.webp",
          brake:         "top_brake.webp",
          brake_trunk:   "top_brake_trunk.webp",
          reverse:       "top_reverse.webp",
          reverse_trunk: "top_reverse_trunk.webp",
          turn_l:        "top_turn_l.webp",
          turn_l_door:   "top_turn_l_door.webp",
          turn_r:        "top_turn_r.webp",
          turn_r_door:   "top_turn_r_door.webp"
        }
      }
    },
    orbit: []
  };

  const STEER_KEYS = [
    "l", "r", "l1", "l2", "r1", "r2",
    "l1_spin", "l2_spin", "r1_spin", "r2_spin"
  ];
  const DOOR_KEYS = ["fl", "fr", "rl", "rr", "fl_rl", "fr_rr", "trunk"];
  const LIGHT_KEYS = [
    "drl",
    "parking", "parking_trunk",
    "fog",
    "lowbeam", "highbeam",
    "brake", "brake_trunk",
    "reverse", "reverse_trunk",
    "turn_l", "turn_l_door", "turn_l_trunk",
    "turn_r", "turn_r_door", "turn_r_trunk",
    "interior",
    "puddle_l", "puddle_r"
  ];
  const MAX_ROLL_FRAMES = 8;

  function normalizeManifest(raw) {
    if (!raw || typeof raw !== "object" || !raw.angles || typeof raw.angles !== "object") {
      return DEFAULT_MANIFEST;
    }
    const res = Array.isArray(raw.resolution) && raw.resolution.length === 2
      ? [Number(raw.resolution[0]) || 1920, Number(raw.resolution[1]) || 1080]
      : [1920, 1080];

    const outAngles = {};
    for (const ang of Object.keys(raw.angles)) {
      const src = raw.angles[ang];
      if (!src || !src.base) continue;
      const defZ = DEFAULT_Z[ang] || DEFAULT_Z.hero;

      // Normalize steer map (accepts "l2" or "steer_l2")
      const steer = {};
      if (src.steer && typeof src.steer === "object") {
        for (const k of Object.keys(src.steer)) {
          const nk = k.replace(/^steer_/, "");
          if (src.steer[k]) steer[nk] = src.steer[k];
        }
      }

      // Normalize wheels (accepts wheels.roll[] or wheels.wheel_roll_0..N + spin_slow/spin_fast)
      const wheels = { roll: [], spin_slow: null, spin_fast: null };
      if (src.wheels && typeof src.wheels === "object") {
        if (Array.isArray(src.wheels.roll)) {
          wheels.roll = src.wheels.roll.filter(Boolean).slice(0, MAX_ROLL_FRAMES);
        } else {
          const rollPairs = [];
          for (const k of Object.keys(src.wheels)) {
            const m = k.match(/^(?:wheel_)?roll_(\d+)$/);
            if (m && src.wheels[k]) rollPairs.push([Number(m[1]), src.wheels[k]]);
          }
          rollPairs.sort((a, b) => a[0] - b[0]);
          wheels.roll = rollPairs.map((p) => p[1]).slice(0, MAX_ROLL_FRAMES);
        }
        wheels.spin_slow = src.wheels.spin_slow || src.wheels.wheel_spin_slow || null;
        wheels.spin_fast = src.wheels.spin_fast || src.wheels.wheel_spin_fast || null;
      }

      // Normalize mirrors
      const mirrors = {};
      if (src.mirrors && typeof src.mirrors === "object") {
        if (src.mirrors.folded) mirrors.folded = src.mirrors.folded;
      } else if (typeof src.mirrors_folded === "string") {
        mirrors.folded = src.mirrors_folded;
      }

      // Normalize doors (accepts { file, z } or plain filename string)
      const doors = {};
      if (src.doors && typeof src.doors === "object") {
        for (const dk of Object.keys(src.doors)) {
          const val = src.doors[dk];
          if (!val) continue;
          if (dk === "mirrors_folded") {
            mirrors.folded = typeof val === "string" ? val : val.file;
            continue;
          }
          if (typeof val === "string") {
            doors[dk] = { file: val, z: defZ.doors[dk] || 3 };
          } else if (val.file) {
            doors[dk] = { file: val.file, z: Number(val.z) || defZ.doors[dk] || 3 };
          }
        }
      }

      // Normalize lights
      const lights = {};
      if (src.lights && typeof src.lights === "object") {
        for (const lk of Object.keys(src.lights)) {
          if (src.lights[lk]) lights[lk] = src.lights[lk];
        }
      }

      outAngles[ang] = {
        base: src.base,
        steerZ: Number(src.steerZ) || defZ.steerZ,
        wheelZ: Number(src.wheelZ) || defZ.wheelZ,
        steer,
        wheels,
        mirrors,
        doors,
        lights
      };
    }

    if (Object.keys(outAngles).length === 0) return DEFAULT_MANIFEST;

    let orbit = [];
    if (Array.isArray(raw.orbit)) {
      orbit = raw.orbit.filter(Boolean);
    } else if (raw.orbit && Array.isArray(raw.orbit.frames)) {
      orbit = raw.orbit.frames.filter(Boolean);
    } else if (raw.orbit && Array.isArray(raw.orbit.files)) {
      orbit = raw.orbit.files.filter(Boolean);
    }

    return {
      version: raw.version || 2,
      format: raw.format || "webp",
      resolution: res,
      transparentBase: !!raw.transparentBase,
      alphaLights: !!raw.alphaLights,
      angles: outAngles,
      orbit
    };
  }

  // Smooth 4-edge + corner CSS alpha feather for opaque #040812 studio sprites (dissolves hard dark box)
  const OPAQUE_EDGE_MASK =
    "linear-gradient(to right, transparent 0%, #000 7%, #000 93%, transparent 100%), " +
    "linear-gradient(to bottom, transparent 0%, #000 9%, #000 91%, transparent 100%), " +
    "radial-gradient(ellipse 76% 74% at 50% 52%, #000 66%, transparent 100%)";

  window.initInfinitiM37Sprites = function (container) {
    if (!container) return null;

    container.innerHTML = "";
    const stage = document.createElement("div");
    stage.style.cssText =
      "position:relative;width:100%;height:100%;background:transparent;overflow:hidden;" +
      "display:flex;align-items:center;justify-content:center;user-select:none;";

    const frame = document.createElement("div");
    frame.style.cssText = "position:relative;width:100%;height:100%;flex-shrink:0;";
    stage.appendChild(frame);
    container.appendChild(stage);

    function makeImg(zIdx, blend) {
      const img = document.createElement("img");
      img.draggable = false;
      img.alt = "";
      img.style.cssText =
        "position:absolute;inset:0;width:100%;height:100%;object-fit:contain;pointer-events:none;" +
        "transition:none;will-change:opacity;z-index:" + zIdx + ";" +
        (blend ? ("mix-blend-mode:" + blend + ";") : "");
      return img;
    }

    const baseImg = makeImg(1, null);
    frame.appendChild(baseImg);

    const orbitImg = makeImg(7, null);
    orbitImg.style.opacity = "0";
    frame.appendChild(orbitImg);

    // Wheel roll frames + motion-blur slow/fast layers
    const wheelRollEls = [];
    for (let i = 0; i < MAX_ROLL_FRAMES; i++) {
      const el = makeImg(2, null);
      el.style.opacity = "0";
      frame.appendChild(el);
      wheelRollEls.push(el);
    }
    const wheelSpinSlowEl = makeImg(2, null);
    wheelSpinSlowEl.style.opacity = "0";
    frame.appendChild(wheelSpinSlowEl);

    const wheelSpinFastEl = makeImg(2, null);
    wheelSpinFastEl.style.opacity = "0";
    frame.appendChild(wheelSpinFastEl);

    // Multi-angle front-wheel steering layers
    const steerEls = {};
    for (const k of STEER_KEYS) {
      const el = makeImg(5, null);
      el.style.opacity = "0";
      frame.appendChild(el);
      steerEls[k] = el;
    }

    // Power-folded side mirrors layer
    const mirrorFoldEl = makeImg(2, null);
    mirrorFoldEl.style.opacity = "0";
    frame.appendChild(mirrorFoldEl);

    // Doors & trunk layers
    const doorEls = {};
    for (const k of DOOR_KEYS) {
      const el = makeImg(3, null);
      el.style.opacity = "0";
      frame.appendChild(el);
      doorEls[k] = el;
    }

    // Exterior & cabin light layers
    const lightEls = {};
    for (const k of LIGHT_KEYS) {
      const el = makeImg(8, "screen");
      el.style.opacity = "0";
      frame.appendChild(el);
      lightEls[k] = el;
    }

    let manifest = DEFAULT_MANIFEST;
    let currentAngle = "hero";
    let orbitMode = false;
    let spinActive = false;
    let orbitIdx = 0;
    let orbitTimer = null;
    let orbitResumeTimer = null;
    let autoCycleTimer = null;
    let blinkOn = true;
    let blinkTimer = null;
    let rollRaf = null;
    let rollPhase = 0;
    let rollLastTs = 0;
    let preloadTimer = null;
    let destroyed = false;
    const preloadedImgs = [];
    const preloadedNames = new Set();
    const cacheBust = "?v=" + Date.now();

    const live = {
      doors: { fl: false, fr: false, rl: false, rr: false, trunk: false },
      lights: {
        drl: false, parking: false, fog: false, lowBeam: false, highBeam: false,
        turnLeft: false, turnRight: false, interior: false, puddle: false, ign: false
      },
      brake: false,
      reverse: false,
      engineRunning: false,
      mirrorsFolded: false,
      steerDeg: 0,
      speedKmh: 0
    };

    function srcFor(fname) {
      return "/assets/sprites/" + fname + cacheBust;
    }

    function fitFrame() {
      const sw = stage.clientWidth;
      const sh = stage.clientHeight;
      if (sw <= 0 || sh <= 0) return;
      const ar = (manifest.resolution[0] || 1920) / Math.max(1, manifest.resolution[1] || 1080);
      let fw = sw;
      let fh = sw / ar;
      if (fh > sh) {
        fh = sh;
        fw = sh * ar;
      }
      frame.style.width = Math.round(fw) + "px";
      frame.style.height = Math.round(fh) + "px";
    }

    let resizeObs = null;
    if (typeof ResizeObserver === "function") {
      resizeObs = new ResizeObserver(fitFrame);
      resizeObs.observe(stage);
    }

    function applyVisualChrome() {
      const blend = manifest.alphaLights ? "normal" : "screen";
      for (const k of LIGHT_KEYS) {
        lightEls[k].style.mixBlendMode = blend;
      }
      if (manifest.transparentBase) {
        stage.style.isolation = "auto";
        stage.style.zIndex = "auto";
        frame.style.webkitMaskImage = "none";
        frame.style.maskImage = "none";
        frame.style.webkitMaskComposite = "";
        frame.style.maskComposite = "";
        frame.style.isolation = "auto";
        frame.style.zIndex = "auto";
      } else {
        stage.style.isolation = "auto";
        stage.style.zIndex = "auto";
        frame.style.webkitMaskImage = OPAQUE_EDGE_MASK;
        frame.style.maskImage = OPAQUE_EDGE_MASK;
        frame.style.webkitMaskComposite = "source-in, source-in";
        frame.style.maskComposite = "intersect";
        frame.style.isolation = "isolate";
        frame.style.zIndex = "auto";
      }
      fitFrame();
    }

    function setLayer(el, opacity) {
      if (!el || el.dataset.avail !== "1") {
        if (el) el.style.opacity = "0";
        return;
      }
      el.style.opacity = String(opacity);
    }

    function bindImg(el, fname, zIdx) {
      if (fname) {
        el.dataset.avail = "1";
        if (zIdx !== undefined) el.style.zIndex = String(zIdx);
        el.src = srcFor(fname);
      } else {
        el.dataset.avail = "0";
        el.style.opacity = "0";
        el.removeAttribute("src");
      }
    }

    function stopOrbitTimers() {
      if (orbitTimer) { clearInterval(orbitTimer); orbitTimer = null; }
      if (orbitResumeTimer) { clearTimeout(orbitResumeTimer); orbitResumeTimer = null; }
      if (autoCycleTimer) { clearInterval(autoCycleTimer); autoCycleTimer = null; }
    }

    function stopRollLoop() {
      if (rollRaf) { cancelAnimationFrame(rollRaf); rollRaf = null; }
      rollLastTs = 0;
    }

    function showOrbitFrame(idx) {
      const frames = manifest.orbit;
      if (!frames || frames.length === 0) return;
      orbitIdx = ((idx % frames.length) + frames.length) % frames.length;
      orbitImg.dataset.avail = "1";
      orbitImg.src = srcFor(frames[orbitIdx]);
      orbitImg.style.opacity = "1";
    }

    function exitOrbitMode() {
      if (!orbitMode) return;
      orbitMode = false;
      if (!spinActive) {
        stage.dataset.orbit = "0";
        container.dataset.orbit = "0";
      }
      stopOrbitTimers();
      orbitImg.style.opacity = "0";
      baseImg.style.opacity = "1";
      stage.style.cursor = "";
      stage.style.touchAction = "";
    }

    function applyAngle(angle) {
      exitOrbitMode();
      if (!manifest.angles[angle]) {
        angle = manifest.angles.hero ? "hero" : Object.keys(manifest.angles)[0];
      }
      currentAngle = angle;
      const cfg = manifest.angles[angle];
      if (!cfg) return;

      baseImg.style.opacity = "1";
      baseImg.src = srcFor(cfg.base);

      const wz = cfg.wheelZ || cfg.steerZ || 2;
      const rolls = (cfg.wheels && cfg.wheels.roll) ? cfg.wheels.roll : [];
      for (let i = 0; i < MAX_ROLL_FRAMES; i++) {
        bindImg(wheelRollEls[i], rolls[i] || null, wz);
      }
      bindImg(wheelSpinSlowEl, cfg.wheels ? cfg.wheels.spin_slow : null, wz);
      bindImg(wheelSpinFastEl, cfg.wheels ? cfg.wheels.spin_fast : null, wz);

      for (const k of STEER_KEYS) {
        bindImg(steerEls[k], (cfg.steer && cfg.steer[k]) ? cfg.steer[k] : null, cfg.steerZ);
      }

      bindImg(mirrorFoldEl, (cfg.mirrors && cfg.mirrors.folded) ? cfg.mirrors.folded : null, Math.max(2, (cfg.doors.fl ? cfg.doors.fl.z : 3) - 1));

      for (const k of DOOR_KEYS) {
        const spec = cfg.doors[k];
        bindImg(doorEls[k], spec ? spec.file : null, spec ? spec.z : 3);
      }

      for (const k of LIGHT_KEYS) {
        bindImg(lightEls[k], (cfg.lights && cfg.lights[k]) ? cfg.lights[k] : null);
      }

      syncVisuals();
    }

    function pickSteerKey(cfg, deg, spinning) {
      const s = cfg.steer || {};
      const pick = (candidates) => {
        for (const k of candidates) {
          if (s[k]) return k;
        }
        return null;
      };
      if (deg <= -95) {
        return pick(spinning ? ["l2_spin", "l1_spin", "l2", "l1", "l"] : ["l2", "l1", "l"]);
      }
      if (deg < -12) {
        return pick(spinning ? ["l1_spin", "l2_spin", "l1", "l2", "l"] : ["l1", "l2", "l"]);
      }
      if (deg >= 95) {
        return pick(spinning ? ["r2_spin", "r1_spin", "r2", "r1", "r"] : ["r2", "r1", "r"]);
      }
      if (deg > 12) {
        return pick(spinning ? ["r1_spin", "r2_spin", "r1", "r2", "r"] : ["r1", "r2", "r"]);
      }
      return null;
    }

    function renderWheelLayers(cfg) {
      const spd = live.speedKmh;
      const rolls = (cfg.wheels && cfg.wheels.roll) ? cfg.wheels.roll : [];
      const hasSpinSlow = !!(cfg.wheels && cfg.wheels.spin_slow);
      const hasSpinFast = !!(cfg.wheels && cfg.wheels.spin_fast);
      const hasRoll = rolls.length > 0;

      let mode = "still";
      if (spd > 1.0) {
        if (spd >= 55 && hasSpinFast) mode = "spin_fast";
        else if (spd >= 22 && (hasSpinSlow || hasSpinFast)) mode = hasSpinSlow ? "spin_slow" : "spin_fast";
        else if (hasRoll) mode = "roll";
        else if (hasSpinSlow) mode = "spin_slow";
        else if (hasSpinFast) mode = "spin_fast";
      }

      setLayer(wheelSpinSlowEl, mode === "spin_slow" ? 1 : 0);
      setLayer(wheelSpinFastEl, mode === "spin_fast" ? 1 : 0);

      const activeRollIdx = mode === "roll" ? (Math.floor(rollPhase) % rolls.length) : -1;
      for (let i = 0; i < MAX_ROLL_FRAMES; i++) {
        setLayer(wheelRollEls[i], i === activeRollIdx ? 1 : 0);
      }

      if (mode === "roll" && !orbitMode) {
        if (!rollRaf) {
          rollLastTs = performance.now();
          const tick = (now) => {
            if (destroyed || orbitMode) { stopRollLoop(); return; }
            const dt = Math.min(0.1, Math.max(0, (now - rollLastTs) / 1000));
            rollLastTs = now;
            const c = manifest.angles[currentAngle];
            const nRolls = (c && c.wheels && c.wheels.roll) ? c.wheels.roll.length : 0;
            if (!c || live.speedKmh <= 1.0 || nRolls === 0 || (live.speedKmh >= 22 && (c.wheels.spin_slow || c.wheels.spin_fast))) {
              stopRollLoop();
              renderWheelLayers(c || cfg);
              return;
            }
            // Y51 18"/20" tire radius ~0.34m, 10 spokes -> cadence proportional to speed
            const mps = live.speedKmh / 3.6;
            const revsPerSec = mps / (2 * Math.PI * 0.34);
            const fps = Math.max(3, Math.min(48, revsPerSec * 10 * nRolls));
            const dir = live.reverse ? -1 : 1;
            rollPhase = ((rollPhase + dir * fps * dt) % nRolls + nRolls) % nRolls;
            const rIdx = Math.floor(rollPhase) % nRolls;
            for (let i = 0; i < MAX_ROLL_FRAMES; i++) {
              setLayer(wheelRollEls[i], i === rIdx ? 1 : 0);
            }
            rollRaf = requestAnimationFrame(tick);
          };
          rollRaf = requestAnimationFrame(tick);
        }
      } else {
        stopRollLoop();
      }

      return mode === "spin_slow" || mode === "spin_fast";
    }

    function syncVisuals() {
      if (orbitMode) {
        stopRollLoop();
        baseImg.style.opacity = "0";
        for (const el of wheelRollEls) el.style.opacity = "0";
        wheelSpinSlowEl.style.opacity = "0";
        wheelSpinFastEl.style.opacity = "0";
        for (const k of STEER_KEYS) steerEls[k].style.opacity = "0";
        mirrorFoldEl.style.opacity = "0";
        for (const k of DOOR_KEYS) doorEls[k].style.opacity = "0";
        for (const k of LIGHT_KEYS) lightEls[k].style.opacity = "0";
        return;
      }

      const cfg = manifest.angles[currentAngle];
      if (!cfg) return;

      // Moving / rolling / motion-blur spinning wheels
      const wheelsSpinning = renderWheelLayers(cfg);

      // Front-wheel steering turns (multi-angle l2/l1/r1/r2 + spin variants + legacy l/r)
      const activeSteer = pickSteerKey(cfg, live.steerDeg, wheelsSpinning);
      for (const k of STEER_KEYS) {
        setLayer(steerEls[k], k === activeSteer ? 1 : 0);
      }

      // Folded side mirrors (only when front doors are closed)
      const showFolded = live.mirrorsFolded && !live.doors.fl && !live.doors.fr;
      setLayer(mirrorFoldEl, showFolded ? 1 : 0);

      // Doors & Trunk (mutually exclusive left-side & right-side slots on angles with dual combos)
      const bothLeft  = live.doors.fl && live.doors.rl && !!cfg.doors.fl_rl;
      const bothRight = live.doors.fr && live.doors.rr && !!cfg.doors.fr_rr;

      setLayer(doorEls.fl_rl, bothLeft ? 1 : 0);
      setLayer(doorEls.fl,    (!bothLeft && live.doors.fl) ? 1 : 0);
      setLayer(doorEls.rl,    (!bothLeft && live.doors.rl) ? 1 : 0);

      setLayer(doorEls.fr_rr, bothRight ? 1 : 0);
      setLayer(doorEls.fr,    (!bothRight && live.doors.fr) ? 1 : 0);
      setLayer(doorEls.rr,    (!bothRight && live.doors.rr) ? 1 : 0);

      setLayer(doorEls.trunk, live.doors.trunk ? 1 : 0);

      // Exterior & cabin lights (partitioned so screen-blending never double-exposes DRLs or taillights)
      const hi = live.lights.highBeam;
      const lo = live.lights.lowBeam;
      const pk = live.lights.parking;
      const trunkOpen = live.doors.trunk;
      const anyDoorOpen = live.doors.fl || live.doors.fr || live.doors.rl || live.doors.rr;

      const parkActive = pk || lo || hi;
      // On rear view (no front DRLs visible), brake already renders full tail LEDs so skip parking to avoid double-stacking
      const showPark = parkActive && !(currentAngle === "rear" && live.brake);
      const useParkTrunk = trunkOpen && !!cfg.lights.parking_trunk;
      setLayer(lightEls.parking_trunk, (showPark && useParkTrunk) ? 1 : 0);
      setLayer(lightEls.parking,       (showPark && !useParkTrunk) ? 1 : 0);

      // Standalone DRL (shown when ignition/engine/drl is on and full parking/headlights aren't already illuminating DRL)
      const showDrl = !parkActive && (live.lights.drl || live.engineRunning || live.lights.ign);
      setLayer(lightEls.drl, showDrl ? 1 : 0);

      // Standalone front fog lamps
      setLayer(lightEls.fog, live.lights.fog ? 1 : 0);

      setLayer(lightEls.lowbeam,  (!hi && lo) ? 1 : 0);
      setLayer(lightEls.highbeam, hi ? 1 : 0);

      const useBrakeTrunk = trunkOpen && !!cfg.lights.brake_trunk;
      setLayer(lightEls.brake_trunk, (live.brake && useBrakeTrunk) ? 1 : 0);
      setLayer(lightEls.brake,       (live.brake && !useBrakeTrunk) ? 1 : 0);

      const useRevTrunk = trunkOpen && !!cfg.lights.reverse_trunk;
      setLayer(lightEls.reverse_trunk, (live.reverse && useRevTrunk) ? 1 : 0);
      setLayer(lightEls.reverse,       (live.reverse && !useRevTrunk) ? 1 : 0);

      // Interior dome glow & under-door courtesy puddle lights
      setLayer(lightEls.interior, (live.lights.interior || anyDoorOpen) ? 1 : 0);
      setLayer(lightEls.puddle_l, (live.lights.puddle || live.doors.fl || live.doors.rl) ? 1 : 0);
      setLayer(lightEls.puddle_r, (live.lights.puddle || live.doors.fr || live.doors.rr) ? 1 : 0);

      // Blinking turn signals (synchronized phase + automatic _door / _trunk swaps)
      const tl = live.lights.turnLeft;
      const tr = live.lights.turnRight;
      const showTL = tl && blinkOn;
      const showTR = tr && blinkOn;

      const useTurnLTrunk = trunkOpen && !!cfg.lights.turn_l_trunk && !(live.doors.fl && (currentAngle === "hero" || currentAngle === "front"));
      const useTurnLDoor  = !useTurnLTrunk && live.doors.fl && !!cfg.lights.turn_l_door;
      const useTurnRTrunk = trunkOpen && !!cfg.lights.turn_r_trunk && !(live.doors.fr && (currentAngle === "hero" || currentAngle === "front"));
      const useTurnRDoor  = !useTurnRTrunk && live.doors.fr && !!cfg.lights.turn_r_door;

      setLayer(lightEls.turn_l_trunk, (showTL && useTurnLTrunk) ? 1 : 0);
      setLayer(lightEls.turn_l_door,  (showTL && useTurnLDoor) ? 1 : 0);
      setLayer(lightEls.turn_l,       (showTL && !useTurnLTrunk && !useTurnLDoor) ? 1 : 0);

      setLayer(lightEls.turn_r_trunk, (showTR && useTurnRTrunk) ? 1 : 0);
      setLayer(lightEls.turn_r_door,  (showTR && useTurnRDoor) ? 1 : 0);
      setLayer(lightEls.turn_r,       (showTR && !useTurnRTrunk && !useTurnRDoor) ? 1 : 0);

      if ((tl || tr) && !blinkTimer) {
        blinkTimer = setInterval(() => {
          if (destroyed) return;
          blinkOn = !blinkOn;
          syncVisuals();
        }, 320);
      } else if (!tl && !tr && blinkTimer) {
        clearInterval(blinkTimer);
        blinkTimer = null;
        blinkOn = true;
      }
    }

    // Pointer-drag 360° orbit scrubbing (active when in Orbit mode with RTX 3090 orbit frames!)
    let draggingOrbit = false;
    let dragStartX = 0;
    let dragStartIdx = 0;

    function onPointerDown(e) {
      if (!orbitMode || !manifest.orbit || manifest.orbit.length < 2) return;
      draggingOrbit = true;
      dragStartX = e.clientX;
      dragStartIdx = orbitIdx;
      if (orbitTimer) { clearInterval(orbitTimer); orbitTimer = null; }
      if (orbitResumeTimer) { clearTimeout(orbitResumeTimer); orbitResumeTimer = null; }
      stage.style.cursor = "grabbing";
      try { stage.setPointerCapture(e.pointerId); } catch (_) {}
    }
    function onPointerMove(e) {
      if (!draggingOrbit || !orbitMode) return;
      const dx = e.clientX - dragStartX;
      const pxPerFrame = Math.max(8, (stage.clientWidth || 400) / Math.max(12, manifest.orbit.length));
      const delta = Math.round(dx / pxPerFrame);
      showOrbitFrame(dragStartIdx + delta);
    }
    function onPointerEnd(e) {
      if (!draggingOrbit) return;
      draggingOrbit = false;
      stage.style.cursor = orbitMode ? "grab" : "";
      try { stage.releasePointerCapture(e.pointerId); } catch (_) {}
      if (orbitMode && manifest.orbit.length >= 2) {
        orbitResumeTimer = setTimeout(() => {
          if (!destroyed && orbitMode && !draggingOrbit && !orbitTimer) {
            orbitTimer = setInterval(() => showOrbitFrame(orbitIdx + 1), 75);
          }
        }, 2500);
      }
    }
    stage.addEventListener("pointerdown", onPointerDown);
    stage.addEventListener("pointermove", onPointerMove);
    stage.addEventListener("pointerup", onPointerEnd);
    stage.addEventListener("pointercancel", onPointerEnd);

    function schedulePreload(delayMs) {
      if (preloadTimer) { clearTimeout(preloadTimer); preloadTimer = null; }
      preloadTimer = setTimeout(() => {
        if (destroyed) return;
        const queue = [];
        const enqueue = (fname) => {
          if (fname && !preloadedNames.has(fname)) {
            preloadedNames.add(fname);
            queue.push(fname);
          }
        };
        for (const ang of Object.keys(manifest.angles)) {
          const cfg = manifest.angles[ang];
          enqueue(cfg.base);
          if (cfg.steer) for (const k of Object.keys(cfg.steer)) enqueue(cfg.steer[k]);
          if (cfg.wheels) {
            if (Array.isArray(cfg.wheels.roll)) for (const f of cfg.wheels.roll) enqueue(f);
            enqueue(cfg.wheels.spin_slow);
            enqueue(cfg.wheels.spin_fast);
          }
          if (cfg.mirrors) enqueue(cfg.mirrors.folded);
          for (const k of Object.keys(cfg.doors)) enqueue(cfg.doors[k].file);
          for (const k of Object.keys(cfg.lights)) enqueue(cfg.lights[k]);
        }
        if (Array.isArray(manifest.orbit)) {
          for (const f of manifest.orbit) enqueue(f);
        }
        for (const fname of queue) {
          const img = new Image();
          img.src = srcFor(fname);
          if (typeof img.decode === "function") img.decode().catch(() => {});
          preloadedImgs.push(img);
        }
      }, delayMs);
    }

    function getCapabilities() {
      const angles = Object.keys(manifest.angles);
      const anyLight = (lk) => angles.some((a) => manifest.angles[a].lights && manifest.angles[a].lights[lk]);
      const anyMirror = angles.some((a) => manifest.angles[a].mirrors && manifest.angles[a].mirrors.folded);
      return {
        angles,
        hasOrbit: Array.isArray(manifest.orbit) && manifest.orbit.length >= 2,
        orbitCount: Array.isArray(manifest.orbit) ? manifest.orbit.length : 0,
        transparentBase: manifest.transparentBase,
        alphaLights: manifest.alphaLights,
        hasDrl: anyLight("drl"),
        hasFog: anyLight("fog"),
        hasInterior: anyLight("interior"),
        hasPuddle: anyLight("puddle_l") || anyLight("puddle_r"),
        hasFoldMirrors: anyMirror
      };
    }

    function notifyManifestReady() {
      try {
        window.dispatchEvent(new CustomEvent("m37:manifest", { detail: getCapabilities() }));
      } catch (_) {}
    }

    // Immediate zero-latency render with built-in config, then silently upgrade from /assets/sprites/manifest.json
    applyVisualChrome();
    applyAngle("hero");
    schedulePreload(220);

    if (typeof fetch === "function") {
      fetch("/assets/sprites/manifest.json" + cacheBust, { cache: "no-store" })
        .then((r) => (r && r.ok ? r.json() : null))
        .then((raw) => {
          if (destroyed || !raw) return;
          manifest = normalizeManifest(raw);
          applyVisualChrome();
          if (!orbitMode) applyAngle(currentAngle);
          schedulePreload(120);
          notifyManifestReady();
        })
        .catch(() => {
          notifyManifestReady();
        });
    } else {
      notifyManifestReady();
    }

    const api = {
      mode: "sprites",
      resizeNow: fitFrame,
      getCapabilities,
      isOrbitMode() { return orbitMode || spinActive; },
      destroy() {
        destroyed = true;
        preloadedImgs.length = 0;
        preloadedNames.clear();
        stopRollLoop();
        stopOrbitTimers();
        if (preloadTimer) { clearTimeout(preloadTimer); preloadTimer = null; }
        if (blinkTimer) { clearInterval(blinkTimer); blinkTimer = null; }
        if (resizeObs) { resizeObs.disconnect(); resizeObs = null; }
        stage.removeEventListener("pointerdown", onPointerDown);
        stage.removeEventListener("pointermove", onPointerMove);
        stage.removeEventListener("pointerup", onPointerEnd);
        stage.removeEventListener("pointercancel", onPointerEnd);
      },
      updateTelemetry(m) {
        if (!m) return;
        const d = m.doors || {};
        live.doors.fl = !!d.fl; live.doors.fr = !!d.fr;
        live.doors.rl = !!d.rl; live.doors.rr = !!d.rr;
        live.doors.trunk = !!d.trunk;

        const lt = m.lights || {};
        live.lights.drl = !!lt.drl;
        live.lights.parking = !!lt.parking;
        live.lights.fog = !!lt.fog;
        live.lights.lowBeam = !!lt.lowBeam;
        live.lights.highBeam = !!lt.highBeam;
        live.lights.turnLeft = !!lt.turnLeft;
        live.lights.turnRight = !!lt.turnRight;
        live.lights.interior = !!lt.interior;
        live.lights.puddle = !!lt.puddle;
        live.lights.ign = !!lt.ign;

        live.brake = !!(m.brakePedal !== undefined ? m.brakePedal : m.brake);
        live.reverse = (m.gear === "R");
        live.engineRunning = !!m.engineRunning;
        live.mirrorsFolded = !!m.mirrorsFolded;

        const sd = Number(m.steeringDeg);
        live.steerDeg = Number.isFinite(sd) ? sd : 0;

        let spd = Number(m.speedKmh);
        if (!Number.isFinite(spd) || spd <= 0) {
          const wh = m.wheels;
          if (wh) {
            const avg = (Number(wh.fl || 0) + Number(wh.fr || 0) + Number(wh.rl || 0) + Number(wh.rr || 0)) / 4;
            spd = Number.isFinite(avg) ? avg : 0;
          } else {
            spd = 0;
          }
        }
        live.speedKmh = Math.max(0, spd);
        syncVisuals();
      },
      setView(preset) {
        stopOrbitTimers();
        if (preset === "spin") {
          spinActive = true;
          stage.dataset.orbit = "1";
          container.dataset.orbit = "1";
          if (manifest.orbit && manifest.orbit.length >= 2) {
            orbitMode = true;
            stage.style.cursor = "grab";
            stage.style.touchAction = "pan-y";
            syncVisuals();
            showOrbitFrame(orbitIdx);
            orbitTimer = setInterval(() => {
              if (!destroyed && orbitMode && !draggingOrbit) showOrbitFrame(orbitIdx + 1);
            }, 75);
          } else {
            exitOrbitMode();
            const order = ["hero", "front", "side_l", "top", "rear", "side_r"].filter((a) => !!manifest.angles[a]);
            if (order.length > 0) {
              let idx = (order.indexOf(currentAngle) + 1) % order.length;
              applyAngle(order[idx]);
              autoCycleTimer = setInterval(() => {
                if (destroyed) return;
                idx = (idx + 1) % order.length;
                applyAngle(order[idx]);
              }, 3500);
            }
          }
          return;
        }
        spinActive = false;
        stage.dataset.orbit = "0";
        container.dataset.orbit = "0";
        if (manifest.angles[preset]) {
          applyAngle(preset);
        } else {
          applyAngle("hero");
        }
      }
    };

    window.__m37Scene = api;
    return api;
  };
})();
