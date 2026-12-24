// 2012/2015 Infiniti M37 / Q70 (Y51) Obsidian Black — Interactive Three.js GLB Showroom Viewer
// Loads the Blender 5.3 Obsidian Black PBR /assets/infiniti_m37_y51.glb and animates live CAN signals:
// Doors (FL/FR/RL/RR), Trunk Lid, Bi-Xenon Low/High Beams, LED DRL Eyebrows, Fog Lamps,
// 3D LED Tail/Brake Arrays, Reverse Lamps, Blinking Turn Signals (Front/Mirror), Steering & 4-Wheel Spin.

(function () {
  "use strict";

  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
  function lerp(a, b, t) { return a + (b - a) * t; }

  // Studio softbox PMREM environment for glossy Obsidian Black clearcoat & chrome reflections
  function createStudioEnv(renderer) {
    const pmrem = new THREE.PMREMGenerator(renderer);
    const envScene = new THREE.Scene();
    envScene.background = new THREE.Color(0x070b14);

    const strips = [
      // Main overhead automotive studio lightbar
      { size: [14, 2.4], pos: [0, 7.2, 0.3], rot: [Math.PI / 2, 0, 0], col: 0xeaf4ff },
      // Side rim lightbars (highlight the Y51 Essence wave fenders & doors!)
      { size: [12, 1.3], pos: [-7.6, 3.6, 0], rot: [0.22, Math.PI / 2, 0], col: 0x93c5fd },
      { size: [12, 1.3], pos: [ 7.6, 3.6, 0], rot: [0.22, -Math.PI / 2, 0], col: 0x7dd3fc },
      // Front & rear soft fill strips
      { size: [8.5, 1.5], pos: [0, 2.5,  8.6], rot: [0, Math.PI, 0], col: 0xdbeafe },
      { size: [8.5, 1.4], pos: [0, 2.7, -8.6], rot: [0, 0, 0], col: 0x94a3b8 }
    ];
    for (const s of strips) {
      const m = new THREE.Mesh(
        new THREE.PlaneGeometry(s.size[0], s.size[1]),
        new THREE.MeshBasicMaterial({ color: s.col, side: THREE.DoubleSide })
      );
      m.position.set(s.pos[0], s.pos[1], s.pos[2]);
      m.rotation.set(s.rot[0], s.rot[1], s.rot[2]);
      envScene.add(m);
    }

    const envRT = pmrem.fromScene(envScene, 0.04);
    pmrem.dispose();
    return envRT.texture;
  }

  function makeRadialTex(stops) {
    const c = document.createElement("canvas");
    c.width = 256; c.height = 256;
    const g = c.getContext("2d");
    const grad = g.createRadialGradient(128, 128, 4, 128, 128, 126);
    for (const [o, col] of stops) grad.addColorStop(o, col);
    g.fillStyle = grad;
    g.fillRect(0, 0, 256, 256);
    const tex = new THREE.CanvasTexture(c);
    tex.needsUpdate = true;
    return tex;
  }

  window.initInfinitiM37Scene = function (container) {
    if (!container || typeof THREE === "undefined") {
      console.warn("Three.js not loaded");
      return null;
    }

    const width = container.clientWidth || 540;
    const height = container.clientHeight || 310;

    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "high-performance" });
    } catch (e) {
      console.warn("WebGL unavailable:", e);
      return null;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.24;
    renderer.outputEncoding = THREE.sRGBEncoding;

    container.innerHTML = "";
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x060a14);
    scene.fog = new THREE.FogExp2(0x060a14, 0.065);
    scene.environment = createStudioEnv(renderer);

    const camera = new THREE.PerspectiveCamera(34, width / height, 0.1, 70);

    // Showroom Lighting Rig
    scene.add(new THREE.HemisphereLight(0xcce4ff, 0x09101e, 0.70));

    const keyLight = new THREE.DirectionalLight(0xf8fafc, 1.45);
    keyLight.position.set(4.5, 8.2, 5.2);
    scene.add(keyLight);

    const rimLightL = new THREE.DirectionalLight(0x38bdf8, 1.20);
    rimLightL.position.set(-6.0, 3.8, -2.5);
    scene.add(rimLightL);

    const rimLightR = new THREE.DirectionalLight(0x818cf8, 0.95);
    rimLightR.position.set(6.0, 3.2, -4.5);
    scene.add(rimLightR);

    // Dark Satin Showroom Floor + Telemetry Turntable Rings
    const floor = new THREE.Mesh(
      new THREE.CircleGeometry(18, 64),
      new THREE.MeshStandardMaterial({
        color: 0x04070e, metalness: 0.10, roughness: 0.80, envMapIntensity: 0.18
      })
    );
    floor.rotation.x = -Math.PI / 2;
    scene.add(floor);

    for (const r of [2.78, 3.38, 4.10]) {
      const ring = new THREE.Mesh(
        new THREE.RingGeometry(r - 0.010, r + 0.010, 96),
        new THREE.MeshBasicMaterial({
          color: 0x38bdf8, transparent: true, opacity: r === 2.78 ? 0.30 : 0.11, side: THREE.DoubleSide
        })
      );
      ring.rotation.x = -Math.PI / 2;
      ring.position.y = 0.004;
      scene.add(ring);
    }

    const shadowPlane = new THREE.Mesh(
      new THREE.PlaneGeometry(2.65, 5.55),
      new THREE.MeshBasicMaterial({
        map: makeRadialTex([[0, "rgba(0,0,0,0.92)"], [0.65, "rgba(0,0,0,0.58)"], [1, "rgba(0,0,0,0)"]]),
        transparent: true, depthWrite: false
      })
    );
    shadowPlane.rotation.x = -Math.PI / 2;
    shadowPlane.position.y = 0.008;
    scene.add(shadowPlane);

    // Dynamic Car Effects Group (volumetric Xenon beams, cabin dome light, floor light blooms)
    const fxGroup = new THREE.Group();
    scene.add(fxGroup);

    const cabinLight = new THREE.PointLight(0xf59e0b, 0, 2.6);
    cabinLight.position.set(0, 1.25, -0.15);
    fxGroup.add(cabinLight);

    const frontLightPool = new THREE.PointLight(0xbae6fd, 0, 7.8);
    frontLightPool.position.set(0, 0.65, 3.35);
    fxGroup.add(frontLightPool);

    const rearBrakePool = new THREE.PointLight(0xff2222, 0, 5.8);
    rearBrakePool.position.set(0, 0.82, -2.95);
    fxGroup.add(rearBrakePool);

    const lowBeamCones = [];
    const highBeamCones = [];
    for (const sx of [1, -1]) {
      const lbGeo = new THREE.ConeGeometry(0.72, 3.6, 24, 1, true);
      lbGeo.translate(0, -1.8, 0);
      lbGeo.rotateX(-Math.PI / 2);
      const lbMat = new THREE.MeshBasicMaterial({
        color: 0x7dd3fc, transparent: true, opacity: 0.0, side: THREE.DoubleSide,
        depthWrite: false, blending: THREE.AdditiveBlending
      });
      const lbCone = new THREE.Mesh(lbGeo, lbMat);
      lbCone.position.set(sx * 0.64, 0.67, 2.15);
      lbCone.rotation.x = 0.07;
      fxGroup.add(lbCone);
      lowBeamCones.push(lbMat);

      const hbGeo = new THREE.ConeGeometry(0.95, 5.2, 24, 1, true);
      hbGeo.translate(0, -2.6, 0);
      hbGeo.rotateX(-Math.PI / 2);
      const hbMat = new THREE.MeshBasicMaterial({
        color: 0xe0f2fe, transparent: true, opacity: 0.0, side: THREE.DoubleSide,
        depthWrite: false, blending: THREE.AdditiveBlending
      });
      const hbCone = new THREE.Mesh(hbGeo, hbMat);
      hbCone.position.set(sx * 0.58, 0.68, 2.18);
      fxGroup.add(hbCone);
      highBeamCones.push(hbMat);
    }

    // Rig handles populated when GLB finishes loading
    const rig = {
      doors: { fl: null, fr: null, rl: null, rr: null },
      doorAngle: { fl: 0, fr: 0, rl: 0, rr: 0 },
      trunk: null,
      trunkAngle: 0,
      wheelPivots: { fl: null, fr: null, rl: null, rr: null },
      wheelSpins: { fl: null, fr: null, rl: null, rr: null },
      mats: {}
    };

    // Load Blender 5.3 Obsidian Black PBR Infiniti Y51 GLB
    if (typeof THREE.GLTFLoader === "function") {
      const loader = new THREE.GLTFLoader();
      loader.load(
        "/assets/infiniti_m37_y51.glb?v=" + Date.now(),
        (gltf) => {
          const model = gltf.scene;
          model.traverse((obj) => {
            if (obj.isMesh && obj.material) {
              const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
              for (const m of mats) {
                if (m.name) {
                  if (!rig.mats[m.name]) rig.mats[m.name] = [];
                  if (rig.mats[m.name].indexOf(m) === -1) rig.mats[m.name].push(m);
                }
                // Calibrate Three.js r147 automotive clearcoat, metals & transparent lenses
                if (m.name === "Mat_ObsidianBlack") {
                  m.envMapIntensity = 2.0;
                  if ("clearcoat" in m) { m.clearcoat = 1.0; m.clearcoatRoughness = 0.03; }
                } else if (m.name === "Mat_GlossBlackTrim") {
                  m.envMapIntensity = 1.8;
                  if ("clearcoat" in m) { m.clearcoat = 0.9; m.clearcoatRoughness = 0.03; }
                } else if (m.name === "Mat_Chrome" || m.name === "Mat_ExhaustSteel" || m.name === "Mat_MirrorGlass") {
                  m.envMapIntensity = 2.0;
                } else if (m.name === "Mat_AlloyGunmetal" || m.name === "Mat_DarkChrome" || m.name === "Mat_BrakeRotor" || m.name === "Mat_AkebonoCaliper") {
                  m.envMapIntensity = 1.7;
                } else if (m.name === "Mat_GlassWindshield") {
                  m.envMapIntensity = 1.5;
                  m.transparent = true;
                  m.opacity = 0.56;
                  m.depthWrite = false;
                } else if (m.name === "Mat_GlassTinted") {
                  m.envMapIntensity = 1.5;
                  m.transparent = true;
                  m.opacity = 0.78;
                  m.depthWrite = false;
                } else if (m.name === "Mat_GlassClearLens") {
                  m.envMapIntensity = 1.9;
                  m.transparent = true;
                  m.opacity = 0.16;
                  m.depthWrite = false;
                  obj.renderOrder = 4;
                } else if (m.name === "Mat_TailRedLens") {
                  m.envMapIntensity = 1.7;
                  m.transparent = true;
                  m.opacity = 0.54;
                  m.depthWrite = false;
                  obj.renderOrder = 3;
                } else if (m.name === "Mat_TireRubber") {
                  m.roughness = 0.94;
                  m.metalness = 0.0;
                  m.envMapIntensity = 0.06;
                } else if (m.name === "Mat_UnderbodyMatte" || m.name === "Mat_InteriorLeather" || m.name === "Mat_InteriorHeadliner") {
                  m.envMapIntensity = 0.18;
                }
              }
            }
            // Bind named articulating hierarchy nodes
            if (obj.name === "Door_FL") rig.doors.fl = obj;
            else if (obj.name === "Door_FR") rig.doors.fr = obj;
            else if (obj.name === "Door_RL") rig.doors.rl = obj;
            else if (obj.name === "Door_RR") rig.doors.rr = obj;
            else if (obj.name === "Trunk_Lid") rig.trunk = obj;
            else if (obj.name === "WheelPivot_FL") rig.wheelPivots.fl = obj;
            else if (obj.name === "WheelPivot_FR") rig.wheelPivots.fr = obj;
            else if (obj.name === "WheelPivot_RL") rig.wheelPivots.rl = obj;
            else if (obj.name === "WheelPivot_RR") rig.wheelPivots.rr = obj;
            else if (obj.name === "WheelSpin_FL") rig.wheelSpins.fl = obj;
            else if (obj.name === "WheelSpin_FR") rig.wheelSpins.fr = obj;
            else if (obj.name === "WheelSpin_RL") rig.wheelSpins.rl = obj;
            else if (obj.name === "WheelSpin_RR") rig.wheelSpins.rr = obj;
          });
          scene.add(model);
        },
        undefined,
        (err) => {
          console.error("Failed to load infiniti_m37_y51.glb:", err);
        }
      );
    } else {
      console.error("THREE.GLTFLoader not available");
    }

    // --- Interactive Camera Orbit & Presets (framed cleanly with full car + turntable rings visible) ---
    const camState = {
      theta: 0.86,
      phi: 1.32,
      radius: 6.95,
      tgtTheta: 0.86,
      tgtPhi: 1.32,
      tgtRadius: 6.95,
      autoSpin: false,
      dragging: false,
      lastX: 0,
      lastY: 0
    };

    const dom = renderer.domElement;
    dom.style.touchAction = "none";
    dom.style.cursor = "grab";

    dom.addEventListener("pointerdown", (e) => {
      camState.dragging = true;
      camState.autoSpin = false;
      camState.lastX = e.clientX;
      camState.lastY = e.clientY;
      dom.style.cursor = "grabbing";
      try { dom.setPointerCapture(e.pointerId); } catch (_) {}
    });
    dom.addEventListener("pointermove", (e) => {
      if (!camState.dragging) return;
      const dx = e.clientX - camState.lastX;
      const dy = e.clientY - camState.lastY;
      camState.lastX = e.clientX;
      camState.lastY = e.clientY;
      camState.tgtTheta -= dx * 0.0085;
      camState.tgtPhi = clamp(camState.tgtPhi - dy * 0.0065, 0.14, 1.44);
    });
    function endDrag(e) {
      camState.dragging = false;
      dom.style.cursor = "grab";
      try { dom.releasePointerCapture(e.pointerId); } catch (_) {}
    }
    dom.addEventListener("pointerup", endDrag);
    dom.addEventListener("pointercancel", endDrag);
    dom.addEventListener("wheel", (e) => {
      e.preventDefault();
      camState.tgtRadius = clamp(camState.tgtRadius + e.deltaY * 0.0045, 3.8, 12.5);
    }, { passive: false });

    // Live Telemetry State fed from dashboard SSE
    const live = {
      doors: { fl: false, fr: false, rl: false, rr: false, trunk: false },
      lights: { parking: false, lowBeam: false, highBeam: false, turnLeft: false, turnRight: false },
      brake: false,
      reverse: false,
      steerDeg: 0,
      wheels: { fl: 0, fr: 0, rl: 0, rr: 0 }
    };

    function setEmissive(matName, intensity) {
      const list = rig.mats[matName];
      if (!list) return;
      for (const m of list) {
        if (m && "emissiveIntensity" in m) m.emissiveIntensity = intensity;
      }
    }

    let lastTime = performance.now();
    function animate(now) {
      requestAnimationFrame(animate);
      const dt = Math.min(0.05, (now - lastTime) / 1000);
      lastTime = now;

      if (camState.autoSpin && !camState.dragging) {
        camState.tgtTheta += dt * 0.36;
      }
      camState.theta = lerp(camState.theta, camState.tgtTheta, 0.14);
      camState.phi = lerp(camState.phi, camState.tgtPhi, 0.14);
      camState.radius = lerp(camState.radius, camState.tgtRadius, 0.14);

      const aspectFactor = camera.aspect < 1.55 ? (1.55 / Math.max(0.85, camera.aspect)) : 1.0;
      const effRadius = camState.radius * aspectFactor;
      camera.position.set(
        effRadius * Math.sin(camState.phi) * Math.sin(camState.theta),
        0.56 + effRadius * Math.cos(camState.phi),
        effRadius * Math.sin(camState.phi) * Math.cos(camState.theta)
      );
      camera.lookAt(0, 0.62, 0.02);

      // Animate 4 Doors smoothly (GLB Y-Up: Door_FL/RL swing negative Y, FR/RR positive Y)
      let anyDoorOpen = false;
      const doorSides = { fl: 1, fr: -1, rl: 1, rr: -1 };
      const warnMats = { fl: "Mat_DoorWarnFL", fr: "Mat_DoorWarnFR", rl: "Mat_DoorWarnRL", rr: "Mat_DoorWarnRR" };
      for (const k of ["fl", "fr", "rl", "rr"]) {
        const open = !!live.doors[k];
        if (open) anyDoorOpen = true;
        const tgt = open ? (doorSides[k] * -0.82) : 0;
        rig.doorAngle[k] = lerp(rig.doorAngle[k], tgt, 0.16);
        if (rig.doors[k]) rig.doors[k].rotation.y = rig.doorAngle[k];
        setEmissive(warnMats[k], open ? 3.5 : 0.0);
      }
      cabinLight.intensity = lerp(cabinLight.intensity, anyDoorOpen ? 2.6 : 0.0, 0.15);

      // Animate Hinged Trunk Lid smoothly (GLB Y-Up: +X lifts rear lid upward)
      const trunkTgt = live.doors.trunk ? 0.72 : 0;
      rig.trunkAngle = lerp(rig.trunkAngle, trunkTgt, 0.15);
      if (rig.trunk) rig.trunk.rotation.x = rig.trunkAngle;

      // Animate Front Wheel Steering (+/-32 deg; positive CAN angle = right turn -> -Y rotation in Three.js)
      const wheelSteerRad = clamp((-live.steerDeg / 15.0) * (Math.PI / 180), -0.56, 0.56);
      if (rig.wheelPivots.fl) rig.wheelPivots.fl.rotation.y = lerp(rig.wheelPivots.fl.rotation.y, wheelSteerRad, 0.22);
      if (rig.wheelPivots.fr) rig.wheelPivots.fr.rotation.y = lerp(rig.wheelPivots.fr.rotation.y, wheelSteerRad, 0.22);

      // Spin all 4 wheels according to live CAN wheel speeds
      for (const k of ["fl", "fr", "rl", "rr"]) {
        const ws = rig.wheelSpins[k];
        if (!ws) continue;
        const mps = (live.wheels[k] || 0) / 3.6;
        const omega = mps / 0.330;
        const dir = live.reverse ? -1 : 1;
        ws.rotation.x += omega * dt * dir;
      }

      // Animate Headlights, LED DRL Eyebrows, High Beams, Fog Lamps & Volumetric Beams
      const hi = !!live.lights.highBeam;
      const lo = !!live.lights.lowBeam;
      const pk = !!live.lights.parking;
      setEmissive("Mat_HeadlightDRL",  hi ? 3.4 : (lo ? 2.4 : (pk ? 1.5 : 0.95)));
      setEmissive("Mat_HeadlightProj", hi ? 4.8 : (lo ? 3.2 : (pk ? 0.9 : 0.30)));
      setEmissive("Mat_FogLamp",       (lo || pk) ? 2.2 : 0.10);
      for (const m of lowBeamCones) m.opacity = lerp(m.opacity, (!hi && lo) ? 0.18 : (pk && !hi ? 0.06 : 0.0), 0.2);
      for (const m of highBeamCones) m.opacity = lerp(m.opacity, hi ? 0.28 : 0.0, 0.2);
      frontLightPool.intensity = lerp(frontLightPool.intensity, hi ? 3.2 : (lo ? 1.7 : (pk ? 0.45 : 0)), 0.2);

      // Animate 3D LED Tail Lights, Brake Lights & Reverse Lamps
      const brk = !!live.brake;
      setEmissive("Mat_TailLED",     brk ? 4.6 : ((pk || lo || hi) ? 1.85 : 0.48));
      setEmissive("Mat_TailRedLens", brk ? 1.45 : ((pk || lo || hi) ? 0.48 : 0.14));
      rearBrakePool.intensity = lerp(rearBrakePool.intensity, brk ? 2.8 : ((pk || lo || hi) ? 0.70 : 0), 0.22);
      setEmissive("Mat_TailReverse", live.reverse ? 3.6 : 0.04);

      // Blinking Turn Signals (Front Amber Markers & Side Mirror Repeaters)
      const blinkOn = (Math.floor(now / 280) % 2) === 0;
      setEmissive("Mat_TurnLeft",  (live.lights.turnLeft  && blinkOn) ? 4.2 : 0.12);
      setEmissive("Mat_TurnRight", (live.lights.turnRight && blinkOn) ? 4.2 : 0.12);

      renderer.render(scene, camera);
    }
    requestAnimationFrame(animate);

    function syncRendererSize() {
      const w = container.clientWidth, h = container.clientHeight;
      if (w > 20 && h > 20) {
        camera.aspect = w / h;
        camera.updateProjectionMatrix();
        renderer.setSize(w, h);
      }
    }
    const resizeObs = new ResizeObserver(syncRendererSize);
    resizeObs.observe(container);

    const api = {
      resizeNow: syncRendererSize,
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
        live.steerDeg = Number(m.steeringDeg || 0);

        const wh = m.wheels || {};
        live.wheels.fl = Number(wh.fl || 0);
        live.wheels.fr = Number(wh.fr || 0);
        live.wheels.rl = Number(wh.rl || 0);
        live.wheels.rr = Number(wh.rr || 0);
      },
      setView(preset) {
        camState.autoSpin = false;
        if (preset === "hero")       { camState.tgtTheta = 0.86; camState.tgtPhi = 1.32; camState.tgtRadius = 6.95; }
        else if (preset === "top")   { camState.tgtTheta = 0.0;  camState.tgtPhi = 0.16; camState.tgtRadius = 8.60; }
        else if (preset === "front") { camState.tgtTheta = 0.24; camState.tgtPhi = 1.34; camState.tgtRadius = 6.20; }
        else if (preset === "rear")  { camState.tgtTheta = Math.PI - 0.34; camState.tgtPhi = 1.33; camState.tgtRadius = 6.50; }
        else if (preset === "spin")  { camState.autoSpin = true; camState.tgtPhi = 1.28; camState.tgtRadius = 7.20; }
      }
    };
    window.__m37Scene = api;
    return api;
  };
})();
