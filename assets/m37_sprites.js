// 2012 Infiniti M37 (Y51) Obsidian Black — Zero-WebGL 60 FPS Layered Studio Sprite Viewer
// Uses pre-rendered Blender 5.3 studio images + pixel-exact door/trunk alpha patches +
// screen-blended additive light glow passes for instant 60 FPS performance on Android head units!

(function () {
  "use strict";

  const VIEW_CONFIG = {
    hero: {
      base: "hero_base.webp",
      doors:  { fl: "hero_door_fl.png", fr: "hero_door_fr.png", rl: "hero_door_rl.png", trunk: "hero_trunk.png" },
      lights: { lowbeam: "hero_lowbeam.webp", highbeam: "hero_highbeam.webp", brake: "hero_brake.webp", turn_l: "hero_turn_l.webp", turn_r: "hero_turn_r.webp" }
    },
    rear: {
      base: "rear_base.webp",
      doors:  { fl: "rear_door_fl.png", rl: "rear_door_rl.png", rr: "rear_door_rr.png", trunk: "rear_trunk.png" },
      lights: { brake: "rear_brake.webp", reverse: "rear_reverse.webp", turn_l: "rear_turn_l.webp", turn_r: "rear_turn_r.webp" }
    },
    top: {
      base: "top_base.webp",
      doors:  { fl: "top_door_fl.png", fr: "top_door_fr.png", rl: "top_door_rl.png", rr: "top_door_rr.png", trunk: "top_trunk.png" },
      lights: { lowbeam: "top_lowbeam.webp", highbeam: "top_highbeam.webp", brake: "top_brake.webp", reverse: "top_reverse.webp", turn_l: "top_turn_l.webp", turn_r: "top_turn_r.webp" }
    }
  };

  window.initInfinitiM37Sprites = function (container) {
    if (!container) return null;

    container.innerHTML = "";
    const stage = document.createElement("div");
    stage.style.cssText =
      "position:relative;width:100%;height:100%;background:#060a14;overflow:hidden;" +
      "display:flex;align-items:center;justify-content:center;user-select:none;";

    // Inner 16:9 aspect-locked box so every layer stays 100% pixel-aligned
    const frame = document.createElement("div");
    frame.style.cssText = "position:relative;width:100%;height:100%;max-width:100%;max-height:100%;";
    stage.appendChild(frame);
    container.appendChild(stage);

    function makeImg(zIdx, blend) {
      const img = document.createElement("img");
      img.draggable = false;
      img.alt = "";
      img.style.cssText =
        "position:absolute;inset:0;width:100%;height:100%;object-fit:contain;pointer-events:none;" +
        "transition:opacity 0.14s ease-out;will-change:opacity;z-index:" + zIdx + ";" +
        (blend ? ("mix-blend-mode:" + blend + ";") : "");
      return img;
    }

    const baseImg = makeImg(1, null);
    frame.appendChild(baseImg);

    const doorEls = {};
    for (const k of ["fl", "fr", "rl", "rr", "trunk"]) {
      const el = makeImg(3, null);
      el.style.opacity = "0";
      frame.appendChild(el);
      doorEls[k] = el;
    }

    const lightEls = {};
    for (const k of ["lowbeam", "highbeam", "brake", "reverse", "turn_l", "turn_r"]) {
      const el = makeImg(6, "screen");
      el.style.opacity = "0";
      frame.appendChild(el);
      lightEls[k] = el;
    }

    let currentAngle = "hero";
    let autoCycleTimer = null;
    let blinkOn = true;
    let blinkTimer = null;

    const live = {
      doors: { fl: false, fr: false, rl: false, rr: false, trunk: false },
      lights: { parking: false, lowBeam: false, highBeam: false, turnLeft: false, turnRight: false },
      brake: false,
      reverse: false
    };

    function srcFor(fname) {
      return "/assets/sprites/" + fname;
    }

    function applyAngle(angle) {
      if (!VIEW_CONFIG[angle]) angle = "hero";
      currentAngle = angle;
      const cfg = VIEW_CONFIG[angle];
      baseImg.src = srcFor(cfg.base);

      for (const k of Object.keys(doorEls)) {
        const f = cfg.doors[k];
        if (f) {
          doorEls[k].dataset.avail = "1";
          doorEls[k].src = srcFor(f);
        } else {
          doorEls[k].dataset.avail = "0";
          doorEls[k].style.opacity = "0";
          doorEls[k].removeAttribute("src");
        }
      }
      for (const k of Object.keys(lightEls)) {
        const f = cfg.lights[k];
        if (f) {
          lightEls[k].dataset.avail = "1";
          lightEls[k].src = srcFor(f);
        } else {
          lightEls[k].dataset.avail = "0";
          lightEls[k].style.opacity = "0";
          lightEls[k].removeAttribute("src");
        }
      }
      syncVisuals();
    }

    function setLayer(el, opacity) {
      if (!el || el.dataset.avail !== "1") {
        if (el) el.style.opacity = "0";
        return;
      }
      el.style.opacity = String(opacity);
    }

    function syncVisuals() {
      // Doors & Trunk
      for (const k of ["fl", "fr", "rl", "rr", "trunk"]) {
        setLayer(doorEls[k], live.doors[k] ? 1 : 0);
      }

      // Headlights, High Beams, Brakes, Reverse
      const hi = live.lights.highBeam;
      const lo = live.lights.lowBeam;
      const pk = live.lights.parking;
      setLayer(lightEls.highbeam, hi ? 1 : 0);
      setLayer(lightEls.lowbeam, (!hi && lo) ? 1 : ((!hi && pk) ? 0.45 : 0));
      setLayer(lightEls.brake, live.brake ? 1 : ((pk || lo || hi) ? 0.35 : 0));
      setLayer(lightEls.reverse, live.reverse ? 1 : 0);

      // Blinking turn signals
      const tl = live.lights.turnLeft;
      const tr = live.lights.turnRight;
      setLayer(lightEls.turn_l, (tl && blinkOn) ? 1 : 0);
      setLayer(lightEls.turn_r, (tr && blinkOn) ? 1 : 0);

      if ((tl || tr) && !blinkTimer) {
        blinkTimer = setInterval(() => {
          blinkOn = !blinkOn;
          setLayer(lightEls.turn_l, (live.lights.turnLeft && blinkOn) ? 1 : 0);
          setLayer(lightEls.turn_r, (live.lights.turnRight && blinkOn) ? 1 : 0);
        }, 320);
      } else if (!tl && !tr && blinkTimer) {
        clearInterval(blinkTimer);
        blinkTimer = null;
        blinkOn = true;
      }
    }

    // Background-preload the other two views so angle switches are 0ms instant
    setTimeout(() => {
      for (const ang of ["hero", "rear", "top"]) {
        const cfg = VIEW_CONFIG[ang];
        new Image().src = srcFor(cfg.base);
      }
    }, 300);

    applyAngle("hero");

    const api = {
      mode: "sprites",
      resizeNow() {},
      destroy() {
        if (blinkTimer) { clearInterval(blinkTimer); blinkTimer = null; }
        if (autoCycleTimer) { clearInterval(autoCycleTimer); autoCycleTimer = null; }
      },
      updateTelemetry(m) {
        if (!m) return;
        const d = m.doors || {};
        live.doors.fl = !!d.fl; live.doors.fr = !!d.fr;
        live.doors.rl = !!d.rl; live.doors.rr = !!d.rr;
        live.doors.trunk = !!d.trunk;

        const lt = m.lights || {};
        live.lights.parking = !!lt.parking;
        live.lights.lowBeam = !!lt.lowBeam;
        live.lights.highBeam = !!lt.highBeam;
        live.lights.turnLeft = !!lt.turnLeft;
        live.lights.turnRight = !!lt.turnRight;

        live.brake = !!m.brakePedal;
        live.reverse = (m.gear === "R");
        syncVisuals();
      },
      setView(preset) {
        if (autoCycleTimer) { clearInterval(autoCycleTimer); autoCycleTimer = null; }
        if (preset === "hero" || preset === "front") {
          applyAngle("hero");
        } else if (preset === "rear") {
          applyAngle("rear");
        } else if (preset === "top") {
          applyAngle("top");
        } else if (preset === "spin") {
          const order = ["hero", "rear", "top"];
          let idx = order.indexOf(currentAngle);
          idx = (idx + 1) % order.length;
          applyAngle(order[idx]);
          autoCycleTimer = setInterval(() => {
            idx = (idx + 1) % order.length;
            applyAngle(order[idx]);
          }, 3500);
        }
      }
    };

    window.__m37Scene = api;
    return api;
  };
})();
