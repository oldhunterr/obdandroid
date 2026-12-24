// 2012 Infiniti M37 (Y51) — Android Car Head-Unit Touch & Swipe Controller
// Zero-dependency, 60 FPS GPU-accelerated 4-page swipe carousel, smart gesture arbitration,
// shared hero car / camera pills / steering wheel reparenting, touch simulator drawer,
// and automatic sprite capability discovery from `m37:manifest`.

(function () {
  "use strict";

  var PAGE_NAMES = ["cockpit", "controls", "diagnostics", "engineer"];
  var LEGACY_MAP = {
    "0": 0,
    "1": 1,
    "2": 2,
    "3": 3,
    cockpit: 0,
    headunit: 0,
    drive: 0,
    controls: 1,
    vehicle: 1,
    diagnostics: 2,
    vitals: 2,
    dtc: 2,
    engineer: 3,
    detail: 3,
    can: 3
  };

  // Reparenting slot table matching hmi_design_spec.md
  var PAGE_SLOTS = {
    0: { car: "hmiCockpitCarSlot",  cam: "hmiCockpitCamSlot",  steer: "hmiCockpitSteerSlot" },
    1: { car: "hmiControlsCarSlot", cam: "hmiControlsCamSlot", steer: null },
    2: { car: null,                 cam: null,                 steer: null },
    3: { car: "detail3dSlot",       cam: "detailCamSlot",      steer: "detailSteerSlot" }
  };

  // Gesture physics constants (tuned for 7"-12.3" automotive capacitive touchscreens)
  var LOCK_DIST_PX = 10;
  var LOCK_AXIS_RATIO = 1.25;
  var SNAP_WIDTH_RATIO = 0.18;
  var FLICK_VELOCITY_PX_MS = 0.42;
  var FLICK_MIN_DIST_PX = 24;
  var SIM_DISMISS_DIST_PX = 56;
  var SIM_DISMISS_VEL_PX_MS = 0.35;

  var shellEl = null;
  var trackEl = null;
  var pageEls = [];
  var dockEl = null;
  var simSheetEl = null;
  var simHandleEl = null;

  var initialized = false;
  var pageCount = PAGE_NAMES.length;
  var currentPage = 0;
  var simDrawerOpen = false;
  var syncingSim = false;
  var listeners = [];
  var lastManifestCaps = null;

  // Carousel drag state
  var dragActive = false;
  var dragPointerId = null;
  var dragIsTouch = false;
  var dragAxis = null; // null | "x" | "y"
  var dragStartX = 0;
  var dragStartY = 0;
  var dragLastX = 0;
  var dragDx = 0;
  var dragSamples = [];
  var dragRaf = 0;
  var dragCaptured = false;
  var suppressClickUntil = 0;
  var settleTimer = 0;
  var resizeTimer = 0;

  // Touch Simulator Sheet swipe-down state
  var simDragActive = false;
  var simDragPointerId = null;
  var simDragIsTouch = false;
  var simDragStartY = 0;
  var simDragStartX = 0;
  var simDragDy = 0;
  var simDragSamples = [];

  function resolvePageIndex(idxOrName) {
    if (typeof idxOrName === "number" && isFinite(idxOrName)) {
      return Math.max(0, Math.min(pageCount - 1, Math.round(idxOrName)));
    }
    if (typeof idxOrName === "string") {
      var key = idxOrName.trim().toLowerCase();
      if (Object.prototype.hasOwnProperty.call(LEGACY_MAP, key)) {
        return Math.max(0, Math.min(pageCount - 1, LEGACY_MAP[key]));
      }
      var parsed = Number(key);
      if (isFinite(parsed)) {
        return Math.max(0, Math.min(pageCount - 1, Math.round(parsed)));
      }
    }
    return currentPage;
  }

  function getPageName(idx) {
    if (pageEls[idx] && pageEls[idx].dataset && pageEls[idx].dataset.pageName) {
      return pageEls[idx].dataset.pageName;
    }
    return PAGE_NAMES[idx] || "cockpit";
  }

  function getShellWidth() {
    if (shellEl && shellEl.clientWidth > 0) return shellEl.clientWidth;
    return window.innerWidth || 1024;
  }

  function isHmiActive() {
    return !!(document.body && document.body.classList.contains("hmi-mode") && shellEl && trackEl);
  }

  // ==========================================================================
  // 1. GESTURE ARBITRATION (CRITICAL FOR SCROLL, SLIDERS, 360° ORBIT & 3D)
  // ==========================================================================

  function isOrbitOr3DActive(vpEl) {
    if (!vpEl) return false;
    if (vpEl.dataset && vpEl.dataset.orbit === "1") return true;
    if (vpEl.classList && vpEl.classList.contains("mode-3d")) return true;
    if (vpEl.querySelector && vpEl.querySelector('[data-orbit="1"]')) return true;
    var scene = window.__m37Scene;
    if (scene) {
      if (typeof scene.isOrbitMode === "function" && scene.isOrbitMode()) return true;
      if (scene.mode === "3d") return true;
    }
    return false;
  }

  function shouldYieldSwipe(target) {
    if (!target || target.nodeType !== 1) return false;

    // Never swipe behind open modals or inside the Touch Simulator sheet
    if (target.closest(".bt-modal-bg.open, #espPortalBg.open, #hmiSimSheet")) {
      return true;
    }

    // Never hijack range sliders, text inputs, selects, or editable fields
    if (target.closest('input, select, textarea, [contenteditable="true"]')) {
      return true;
    }

    // Explicit opt-out zones (e.g. CAN table wrap or horizontally overflowing pill strip)
    var noSwipe = target.closest("[data-no-swipe]");
    if (noSwipe) {
      var mode = noSwipe.getAttribute("data-no-swipe");
      if (mode === "scroll-only") {
        if (noSwipe.scrollWidth > noSwipe.clientWidth + 2) return true;
      } else {
        return true;
      }
    }

    // Allow horizontal scroll of camera pills if they actually overflow on narrow screens
    var camBar = target.closest(".hmi-hero-cam");
    if (camBar && camBar.scrollWidth > camBar.clientWidth + 2) {
      return true;
    }

    // Yield horizontal drags on #m37Viewport3D when in interactive 360° Orbit or 3D WebGL mode
    var vp = target.closest("#m37Viewport3D");
    if (vp && isOrbitOr3DActive(vp)) {
      return true;
    }

    return false;
  }

  function computeRubberBand(dx, width) {
    if ((currentPage === 0 && dx > 0) || (currentPage === pageCount - 1 && dx < 0)) {
      var abs = Math.abs(dx);
      var damped = (abs * 0.28) / (1 + abs / Math.max(240, width * 1.15));
      return dx < 0 ? -damped : damped;
    }
    return dx;
  }

  function recordSample(list, pos, ts) {
    list.push({ p: pos, t: ts });
    var cutoff = ts - 100;
    while (list.length > 2 && list[0].t < cutoff) {
      list.shift();
    }
    if (list.length > 6) {
      list.shift();
    }
  }

  function computeVelocity(list) {
    if (!list || list.length < 2) return 0;
    var first = list[0];
    var last = list[list.length - 1];
    var dt = last.t - first.t;
    if (dt < 4) return 0;
    return (last.p - first.p) / dt;
  }

  // ==========================================================================
  // 2. TRACK POSITIONING & ZERO-FLICKER SHARED COMPONENT REPARENTING
  // ==========================================================================

  function setTrackPercent(idx, animate) {
    if (!trackEl) return;
    if (settleTimer) {
      clearTimeout(settleTimer);
      settleTimer = 0;
    }
    if (!animate) {
      trackEl.classList.add("is-dragging");
      trackEl.style.transform = "translate3d(" + (-idx * 100) + "%, 0, 0)";
      // Force style flush before removing .is-dragging so transition stays suppressed
      void trackEl.offsetWidth;
      trackEl.classList.remove("is-dragging");
      return;
    }
    trackEl.classList.remove("is-dragging");
    trackEl.style.transform = "translate3d(" + (-idx * 100) + "%, 0, 0)";
  }

  function setTrackPx(px, animate) {
    if (!trackEl) return;
    if (settleTimer) {
      clearTimeout(settleTimer);
      settleTimer = 0;
    }
    if (animate) {
      trackEl.classList.remove("is-dragging");
      trackEl.style.transform = "translate3d(" + px.toFixed(1) + "px, 0, 0)";
      // Convert settled px transform to responsive % once slide animation completes
      settleTimer = setTimeout(function () {
        settleTimer = 0;
        if (!dragActive && trackEl) {
          setTrackPercent(currentPage, false);
          scheduleSceneResize();
        }
      }, 370);
    } else {
      trackEl.style.transform = "translate3d(" + px.toFixed(1) + "px, 0, 0)";
    }
  }

  function reparentSharedComponents(idx) {
    var slots = PAGE_SLOTS[idx];
    if (!slots) return;

    var movedCar = false;

    if (slots.car) {
      var vp = document.getElementById("m37Viewport3D");
      var carHost = document.getElementById(slots.car);
      if (vp && carHost && vp.parentElement !== carHost) {
        carHost.insertBefore(vp, carHost.firstChild);
        movedCar = true;
      }
    }

    if (slots.cam) {
      var camPills = document.getElementById("camPills");
      var camHost = document.getElementById(slots.cam);
      if (camPills && camHost && camPills.parentElement !== camHost) {
        camHost.appendChild(camPills);
      }
    }

    if (slots.steer) {
      var steerBox = document.getElementById("steerWheelBox");
      var steerHost = document.getElementById(slots.steer);
      if (steerBox && steerHost && steerBox.parentElement !== steerHost) {
        steerHost.appendChild(steerBox);
      }
    }

    if (movedCar || slots.car) {
      scheduleSceneResize();
    }
  }

  function scheduleSceneResize() {
    requestAnimationFrame(function () {
      if (window.__m37Scene && typeof window.__m37Scene.resizeNow === "function") {
        window.__m37Scene.resizeNow();
      }
      if (currentPage === 3 && typeof window.drawChart === "function") {
        try { window.drawChart(); } catch (_) {}
      }
    });
  }

  function syncDockAndBodyState(idx) {
    var name = getPageName(idx);
    if (document.body) {
      document.body.setAttribute("data-hmi-page", String(idx));
    }
    if (trackEl) {
      trackEl.setAttribute("data-active-page", String(idx));
    }

    var tabs = document.querySelectorAll(".hmi-tab[data-page]");
    for (var i = 0; i < tabs.length; i++) {
      var t = tabs[i];
      var active = Number(t.dataset.page) === idx;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", active ? "true" : "false");
      if (active) t.setAttribute("aria-current", "page");
      else t.removeAttribute("aria-current");
    }

    var dots = document.querySelectorAll(".hmi-dot[data-page]");
    for (var j = 0; j < dots.length; j++) {
      var d = dots[j];
      d.classList.toggle("active", Number(d.dataset.page) === idx);
    }

    // Also keep any legacy .view-btn pills synced if present
    var legacyBtns = document.querySelectorAll(".view-btn[data-view]");
    for (var k = 0; k < legacyBtns.length; k++) {
      var lb = legacyBtns[k];
      var lv = (lb.dataset.view || "").toLowerCase();
      var lActive = (idx === 0 && (lv === "headunit" || lv === "drive" || lv === "cockpit")) ||
                    (idx === 1 && lv === "controls") ||
                    (idx === 2 && lv === "diagnostics") ||
                    (idx === 3 && (lv === "detail" || lv === "engineer"));
      lb.classList.toggle("active", lActive);
    }

    // Update page aria-hidden safely without hiding a focused descendant
    var activeEl = document.activeElement;
    for (var p = 0; p < pageEls.length; p++) {
      var pg = pageEls[p];
      var isCur = p === idx;
      if (!isCur && activeEl && pg.contains(activeEl) && typeof activeEl.blur === "function") {
        activeEl.blur();
      }
      pg.setAttribute("aria-hidden", isCur ? "false" : "true");
    }

    return name;
  }

  function notifyPageChange(idx, name, prevIdx) {
    for (var i = 0; i < listeners.length; i++) {
      try {
        listeners[i](idx, name, prevIdx);
      } catch (err) {
        if (window.console && console.error) console.error("[HmiCarousel] onChange error:", err);
      }
    }
    try {
      window.dispatchEvent(new CustomEvent("hmi:pagechange", {
        detail: { index: idx, name: name, prevIndex: prevIdx }
      }));
    } catch (_) {}
  }

  function goTo(idxOrName, opts) {
    var options = opts || {};
    var animate = options.animate !== false;
    var persist = options.persist !== false;
    var silent = !!options.silent;
    var fromPx = !!options.fromPx;

    var targetIdx = resolvePageIndex(idxOrName);
    var prevIdx = currentPage;
    currentPage = targetIdx;

    if (isHmiActive()) {
      reparentSharedComponents(targetIdx);
      if (fromPx) {
        setTrackPx(-targetIdx * getShellWidth(), animate);
      } else {
        setTrackPercent(targetIdx, animate);
      }
      var name = syncDockAndBodyState(targetIdx);
      if (persist) {
        try { localStorage.setItem("m37_hmi_page", name); } catch (_) {}
      }
      scheduleSceneResize();
      if (animate) {
        setTimeout(scheduleSceneResize, 360);
      }
      if (!silent && targetIdx !== prevIdx) {
        notifyPageChange(targetIdx, name, prevIdx);
      }
    }
    return { index: currentPage, name: getPageName(currentPage) };
  }

  function next() {
    return goTo(Math.min(pageCount - 1, currentPage + 1), { animate: true });
  }

  function prev() {
    return goTo(Math.max(0, currentPage - 1), { animate: true });
  }

  function getPage() {
    return { index: currentPage, name: getPageName(currentPage) };
  }

  function onChange(fn) {
    if (typeof fn !== "function") return function () {};
    listeners.push(fn);
    return function unsubscribe() {
      var idx = listeners.indexOf(fn);
      if (idx !== -1) listeners.splice(idx, 1);
    };
  }

  function refreshLayout() {
    if (!isHmiActive()) return;
    if (!dragActive) {
      setTrackPercent(currentPage, false);
    }
    reparentSharedComponents(currentPage);
    scheduleSceneResize();
  }

  // ==========================================================================
  // 3. SWIPE POINTER & TOUCH EVENT ENGINE
  // ==========================================================================

  function beginDrag(x, y, target, pointerId, isTouch) {
    if (!isHmiActive()) return false;
    if (shouldYieldSwipe(target)) return false;

    dragActive = true;
    dragPointerId = pointerId;
    dragIsTouch = isTouch;
    dragAxis = null;
    dragStartX = x;
    dragStartY = y;
    dragLastX = x;
    dragDx = 0;
    dragCaptured = false;
    dragSamples = [{ p: x, t: performance.now() }];
    return true;
  }

  function moveDrag(x, y, ev) {
    if (!dragActive) return;

    var dx = x - dragStartX;
    var dy = y - dragStartY;
    var absX = Math.abs(dx);
    var absY = Math.abs(dy);

    if (dragAxis === null) {
      // Yield immediately if gesture is predominantly vertical (scroll diagnostics/engineer)
      if (absY > LOCK_DIST_PX && absY >= absX) {
        dragAxis = "y";
        dragActive = false;
        return;
      }
      // Lock horizontal swipe only when clearly horizontal (|dx| > 10px && |dx| > |dy| * 1.25)
      if (absX > LOCK_DIST_PX && absX > absY * LOCK_AXIS_RATIO) {
        dragAxis = "x";
        if (settleTimer) {
          clearTimeout(settleTimer);
          settleTimer = 0;
        }
        if (trackEl) trackEl.classList.add("is-dragging");
        if (!dragIsTouch && shellEl && dragPointerId !== null && typeof shellEl.setPointerCapture === "function") {
          try {
            shellEl.setPointerCapture(dragPointerId);
            dragCaptured = true;
          } catch (_) {}
        }
      } else {
        return;
      }
    }

    if (dragAxis !== "x") return;

    if (ev && ev.cancelable) {
      ev.preventDefault();
    }

    dragLastX = x;
    dragDx = dx;
    recordSample(dragSamples, x, performance.now());

    if (!dragRaf) {
      dragRaf = requestAnimationFrame(function () {
        dragRaf = 0;
        if (!dragActive || dragAxis !== "x" || !trackEl) return;
        var w = getShellWidth();
        var effDx = computeRubberBand(dragDx, w);
        var tx = -currentPage * w + effDx;
        trackEl.style.transform = "translate3d(" + tx.toFixed(1) + "px, 0, 0)";
      });
    }
  }

  function endDrag(cancelled) {
    if (!dragActive) return;

    var wasHorizontal = dragAxis === "x";
    var finalDx = dragDx;
    var vel = computeVelocity(dragSamples);
    var pid = dragPointerId;
    var wasCaptured = dragCaptured;

    dragActive = false;
    dragAxis = null;
    dragPointerId = null;
    dragCaptured = false;
    dragSamples = [];

    if (dragRaf) {
      cancelAnimationFrame(dragRaf);
      dragRaf = 0;
    }

    if (wasCaptured && shellEl && pid !== null && typeof shellEl.releasePointerCapture === "function") {
      try { shellEl.releasePointerCapture(pid); } catch (_) {}
    }

    if (!wasHorizontal) return;

    suppressClickUntil = performance.now() + 320;

    var w = getShellWidth();
    var targetIdx = currentPage;

    if (!cancelled) {
      var distPassed = Math.abs(finalDx) >= w * SNAP_WIDTH_RATIO;
      var flickPassed = Math.abs(vel) >= FLICK_VELOCITY_PX_MS && Math.abs(finalDx) >= FLICK_MIN_DIST_PX;

      if (distPassed || flickPassed) {
        if (finalDx < 0 && currentPage < pageCount - 1) {
          targetIdx = currentPage + 1;
        } else if (finalDx > 0 && currentPage > 0) {
          targetIdx = currentPage - 1;
        }
      }
    }

    goTo(targetIdx, { animate: true, fromPx: true });
  }

  function bindCarouselGestures() {
    if (!shellEl) return;

    // Prevent synthetic tap clicks immediately after completing a horizontal drag
    shellEl.addEventListener("click", function (e) {
      if (performance.now() < suppressClickUntil) {
        e.preventDefault();
        e.stopPropagation();
      }
    }, true);

    if (typeof window.PointerEvent === "function") {
      shellEl.addEventListener("pointerdown", function (e) {
        if (!e.isPrimary) return;
        if (e.pointerType === "mouse" && e.button !== 0) return;
        beginDrag(e.clientX, e.clientY, e.target, e.pointerId, false);
      }, { passive: true });

      shellEl.addEventListener("pointermove", function (e) {
        if (!dragActive || e.pointerId !== dragPointerId) return;
        moveDrag(e.clientX, e.clientY, e);
      }, { passive: false });

      shellEl.addEventListener("pointerup", function (e) {
        if (!dragActive || e.pointerId !== dragPointerId) return;
        endDrag(false);
      }, { passive: true });

      shellEl.addEventListener("pointercancel", function (e) {
        if (!dragActive || e.pointerId !== dragPointerId) return;
        endDrag(true);
      }, { passive: true });
    } else {
      // TouchEvent fallback for legacy Android WebViews without PointerEvent
      shellEl.addEventListener("touchstart", function (e) {
        if (!e.touches || e.touches.length !== 1) return;
        var t = e.touches[0];
        beginDrag(t.clientX, t.clientY, e.target, t.identifier, true);
      }, { passive: true });

      shellEl.addEventListener("touchmove", function (e) {
        if (!dragActive || !e.touches || e.touches.length !== 1) return;
        var t = e.touches[0];
        if (t.identifier !== dragPointerId) return;
        moveDrag(t.clientX, t.clientY, e);
      }, { passive: false });

      shellEl.addEventListener("touchend", function () {
        if (!dragActive) return;
        endDrag(false);
      }, { passive: true });

      shellEl.addEventListener("touchcancel", function () {
        if (!dragActive) return;
        endDrag(true);
      }, { passive: true });

      // Mouse fallback when PointerEvent is unavailable
      shellEl.addEventListener("mousedown", function (e) {
        if (e.button !== 0) return;
        beginDrag(e.clientX, e.clientY, e.target, "mouse", false);
      });
      window.addEventListener("mousemove", function (e) {
        if (!dragActive || dragPointerId !== "mouse") return;
        moveDrag(e.clientX, e.clientY, e);
      });
      window.addEventListener("mouseup", function () {
        if (!dragActive || dragPointerId !== "mouse") return;
        endDrag(false);
      });
    }
  }

  // ==========================================================================
  // 4. TOUCH SIMULATOR DRAWER (OPEN/CLOSE + SWIPE-DOWN TO DISMISS)
  // ==========================================================================

  function applySimDrawerVisual(open) {
    simDrawerOpen = Boolean(open);
    if (simSheetEl) {
      simSheetEl.style.transition = "";
      simSheetEl.style.transform = "";
      simSheetEl.classList.toggle("open", simDrawerOpen);
      simSheetEl.setAttribute("aria-hidden", simDrawerOpen ? "false" : "true");
    }
    if (document.body) {
      document.body.classList.toggle("hmi-sim-open", simDrawerOpen);
    }
    var btn = document.getElementById("btnSimToggle");
    if (btn) {
      btn.classList.toggle("active", simDrawerOpen);
      btn.setAttribute("aria-expanded", simDrawerOpen ? "true" : "false");
    }
    var toggles = document.querySelectorAll("[data-hmi-sim-toggle]");
    for (var i = 0; i < toggles.length; i++) {
      toggles[i].classList.toggle("active", simDrawerOpen);
      toggles[i].setAttribute("aria-expanded", simDrawerOpen ? "true" : "false");
    }
    scheduleSceneResize();
    return simDrawerOpen;
  }

  function setSimDrawerOpen(open) {
    var nextState = Boolean(open);
    if (typeof window.toggleSimMode === "function" && !syncingSim) {
      window.toggleSimMode(nextState);
    } else {
      applySimDrawerVisual(nextState);
    }
    return simDrawerOpen;
  }

  function isSimDrawerOpen() {
    return simDrawerOpen;
  }

  function bindSimDrawer() {
    simSheetEl = document.getElementById("hmiSimSheet");
    simHandleEl = simSheetEl ? simSheetEl.querySelector(".hmi-sim-handle, [data-sim-handle]") : null;

    // Wrap global toggleSimMode so header TEST SIM button, Close button, and HmiCarousel.setSimDrawerOpen stay 100% synced
    if (typeof window.toggleSimMode === "function" && !window.toggleSimMode.__hmiWrapped) {
      var origToggleSim = window.toggleSimMode;
      var wrappedToggleSim = function (force) {
        var nextState = (typeof force === "boolean") ? force : !simDrawerOpen;
        if (!syncingSim) {
          syncingSim = true;
          try {
            origToggleSim(nextState);
          } finally {
            syncingSim = false;
          }
        }
        applySimDrawerVisual(nextState);
      };
      wrappedToggleSim.__hmiWrapped = true;
      window.toggleSimMode = wrappedToggleSim;
    }

    // Declarative sim drawer toggle buttons
    document.addEventListener("click", function (e) {
      var toggleBtn = e.target && e.target.closest ? e.target.closest("[data-hmi-sim-toggle]") : null;
      if (!toggleBtn) return;
      var mode = toggleBtn.getAttribute("data-hmi-sim-toggle");
      if (mode === "open") setSimDrawerOpen(true);
      else if (mode === "close") setSimDrawerOpen(false);
      else setSimDrawerOpen(!simDrawerOpen);
    });

    // Swipe-down to close on the Touch Simulator handle
    if (!simSheetEl || !simHandleEl) return;

    function beginSimDrag(x, y, target, pid, isTouch) {
      if (!simDrawerOpen) return;
      if (target && target.closest && target.closest("button, a, input, select")) return;
      simDragActive = true;
      simDragPointerId = pid;
      simDragIsTouch = isTouch;
      simDragStartX = x;
      simDragStartY = y;
      simDragDy = 0;
      simDragSamples = [{ p: y, t: performance.now() }];
      simSheetEl.style.transition = "none";
      if (!isTouch && typeof simHandleEl.setPointerCapture === "function") {
        try { simHandleEl.setPointerCapture(pid); } catch (_) {}
      }
    }

    function moveSimDrag(x, y, ev) {
      if (!simDragActive) return;
      var dy = y - simDragStartY;
      var dx = x - simDragStartX;
      if (Math.abs(dy) < 4 && Math.abs(dx) > 12) return;
      if (ev && ev.cancelable) ev.preventDefault();
      simDragDy = Math.max(0, dy);
      recordSample(simDragSamples, y, performance.now());
      simSheetEl.style.transform = "translate3d(0, " + simDragDy.toFixed(1) + "px, 0)";
    }

    function endSimDrag() {
      if (!simDragActive) return;
      var dy = simDragDy;
      var vel = computeVelocity(simDragSamples);
      var pid = simDragPointerId;
      var wasTouch = simDragIsTouch;

      simDragActive = false;
      simDragPointerId = null;
      simDragSamples = [];

      if (!wasTouch && pid !== null && typeof simHandleEl.releasePointerCapture === "function") {
        try { simHandleEl.releasePointerCapture(pid); } catch (_) {}
      }

      simSheetEl.style.transition = "";
      if (dy >= SIM_DISMISS_DIST_PX || (vel >= SIM_DISMISS_VEL_PX_MS && dy >= 20)) {
        setSimDrawerOpen(false);
      } else {
        simSheetEl.style.transform = "";
      }
    }

    if (typeof window.PointerEvent === "function") {
      simHandleEl.addEventListener("pointerdown", function (e) {
        if (!e.isPrimary) return;
        if (e.pointerType === "mouse" && e.button !== 0) return;
        beginSimDrag(e.clientX, e.clientY, e.target, e.pointerId, false);
      }, { passive: true });

      simHandleEl.addEventListener("pointermove", function (e) {
        if (!simDragActive || e.pointerId !== simDragPointerId) return;
        moveSimDrag(e.clientX, e.clientY, e);
      }, { passive: false });

      simHandleEl.addEventListener("pointerup", function (e) {
        if (!simDragActive || e.pointerId !== simDragPointerId) return;
        endSimDrag();
      }, { passive: true });

      simHandleEl.addEventListener("pointercancel", function (e) {
        if (!simDragActive || e.pointerId !== simDragPointerId) return;
        endSimDrag();
      }, { passive: true });
    } else {
      simHandleEl.addEventListener("touchstart", function (e) {
        if (!e.touches || e.touches.length !== 1) return;
        var t = e.touches[0];
        beginSimDrag(t.clientX, t.clientY, e.target, t.identifier, true);
      }, { passive: true });

      simHandleEl.addEventListener("touchmove", function (e) {
        if (!simDragActive || !e.touches || e.touches.length !== 1) return;
        var t = e.touches[0];
        if (t.identifier !== simDragPointerId) return;
        moveSimDrag(t.clientX, t.clientY, e);
      }, { passive: false });

      simHandleEl.addEventListener("touchend", endSimDrag, { passive: true });
      simHandleEl.addEventListener("touchcancel", endSimDrag, { passive: true });
    }
  }

  // ==========================================================================
  // 5. AUTO-ENABLE NEW SPRITE CONTROLS FROM `m37:manifest`
  // ==========================================================================

  function setCapVisibility(selector, visible) {
    var nodes = document.querySelectorAll(selector);
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (visible) {
        el.classList.remove("hmi-cap-hidden");
        if (el.style.display === "none") {
          el.style.display = "";
        }
      } else {
        el.classList.add("hmi-cap-hidden");
      }
    }
  }

  function applyManifestCapabilities(caps) {
    if (!caps || typeof caps !== "object") return;
    lastManifestCaps = caps;

    var angles = Array.isArray(caps.angles) ? caps.angles : [];
    var hasSideL = angles.indexOf("side_l") !== -1;
    var hasSideR = angles.indexOf("side_r") !== -1;
    var hasOrbit = !!caps.hasOrbit;
    var hasDrl = !!caps.hasDrl;
    var hasFog = !!caps.hasFog;
    var hasInterior = !!caps.hasInterior;
    var hasPuddle = !!caps.hasPuddle;
    var hasFoldMirrors = !!caps.hasFoldMirrors;

    // Camera angles: Side L / Side R
    setCapVisibility('[data-cap="angle:side_l"], [data-cam="side_l"], [data-sim-cam="side_l"]', hasSideL);
    setCapVisibility('[data-cap="angle:side_r"], [data-cam="side_r"], [data-sim-cam="side_r"]', hasSideR);

    // 360° Orbit tiles (data-cap="orbit" hidden until orbit frames exist; cam pill label upgrades to "360°")
    setCapVisibility('[data-cap="orbit"]', hasOrbit);
    var spinPills = document.querySelectorAll('[data-cam="spin"], [data-sim-cam="spin"]');
    for (var i = 0; i < spinPills.length; i++) {
      var sp = spinPills[i];
      sp.setAttribute("data-has-orbit", hasOrbit ? "1" : "0");
      if (hasOrbit) {
        if (sp.dataset && sp.dataset.orbitLabel) {
          sp.textContent = sp.dataset.orbitLabel;
        } else if (sp.classList.contains("cam-pill")) {
          sp.textContent = "360\u00B0";
        } else {
          sp.textContent = "360\u00B0 Orbit";
        }
      }
    }

    // Exterior & cabin lights + folded mirrors
    setCapVisibility('[data-cap="light:drl"], [data-sim="drl"]', hasDrl);
    setCapVisibility('[data-cap="light:fog"], [data-sim="fog"]', hasFog);
    setCapVisibility('[data-cap="light:interior"], [data-sim="interior"]', hasInterior);
    setCapVisibility('[data-cap="light:puddle"], [data-sim="puddle"]', hasPuddle);
    setCapVisibility('[data-cap="mirrors:folded"], [data-sim="mirrorsFolded"], [data-sim="mirrors_folded"]', hasFoldMirrors);

    // Notify any interested listener on body attribute for CSS enhancements
    if (document.body) {
      document.body.setAttribute("data-m37-orbit", hasOrbit ? "1" : "0");
      document.body.setAttribute("data-m37-transparent", caps.transparentBase ? "1" : "0");
    }
  }

  // Capture m37:manifest even if it fires before DOMContentLoaded
  window.addEventListener("m37:manifest", function (e) {
    if (e && e.detail) {
      applyManifestCapabilities(e.detail);
    }
  });

  // ==========================================================================
  // 6. DOCK NAVIGATION, KEYBOARD SHORTCUTS & LEGACY COMPATIBILITY
  // ==========================================================================

  function bindNavigationAndKeyboard() {
    // Dock tabs, dots, and any [data-hmi-goto] shortcut
    document.addEventListener("click", function (e) {
      var t = e.target && e.target.closest ? e.target.closest(".hmi-tab[data-page], .hmi-dot[data-page], [data-hmi-goto]") : null;
      if (!t) return;
      if (t.hasAttribute("data-hmi-goto")) {
        goTo(t.getAttribute("data-hmi-goto"), { animate: true });
      } else if (t.dataset && t.dataset.page !== undefined) {
        goTo(Number(t.dataset.page), { animate: true });
      }
    });

    // Keyboard Left / Right arrow swipe + Escape to close Touch Simulator
    window.addEventListener("keydown", function (e) {
      if (!isHmiActive()) return;
      if (e.altKey || e.ctrlKey || e.metaKey) return;

      var active = document.activeElement;
      if (active) {
        var tag = active.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || active.isContentEditable) {
          return;
        }
      }

      if (document.querySelector(".bt-modal-bg.open")) return;

      if (e.key === "ArrowRight") {
        e.preventDefault();
        next();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        prev();
      } else if (e.key === "Escape" && simDrawerOpen) {
        e.preventDefault();
        setSimDrawerOpen(false);
      }
    });

    // Keep track alignment & sprite sizing crisp on resize / orientation change
    function onViewportResize() {
      if (!isHmiActive()) return;
      if (!dragActive) {
        setTrackPercent(currentPage, false);
      }
      if (resizeTimer) clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        resizeTimer = 0;
        scheduleSceneResize();
      }, 60);
    }
    window.addEventListener("resize", onViewportResize);
    window.addEventListener("orientationchange", onViewportResize);
  }

  function installLegacyCompatibility() {
    if (!isHmiActive()) return;

    window.setDashboardView = function (view) {
      goTo(view, { animate: true });
    };

    window.jumpToDiagnostics = function () {
      goTo(2, { animate: true });
      setTimeout(function () {
        var diagEl = document.getElementById("diagSection");
        if (diagEl && typeof diagEl.scrollIntoView === "function") {
          diagEl.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      }, 120);
    };
  }

  function determineInitialPage() {
    try {
      var params = new URLSearchParams(window.location.search);
      var qpPage = params.get("page");
      if (qpPage !== null && qpPage !== "") {
        return resolvePageIndex(qpPage);
      }
      var qpView = params.get("view");
      if (qpView !== null && qpView !== "") {
        return resolvePageIndex(qpView);
      }
    } catch (_) {}

    try {
      var saved = localStorage.getItem("m37_hmi_page");
      if (saved) return resolvePageIndex(saved);
    } catch (_) {}

    return 0;
  }

  function init() {
    if (initialized) return;
    initialized = true;

    shellEl = document.getElementById("hmiShell") || document.querySelector(".hmi-shell");
    trackEl = document.getElementById("hmiTrack") || (shellEl ? shellEl.querySelector(".hmi-track") : null);
    dockEl = document.getElementById("hmiDock") || document.querySelector(".hmi-dock");

    if (trackEl) {
      pageEls = [];
      for (var c = 0; c < trackEl.children.length; c++) {
        var child = trackEl.children[c];
        if (child.classList && child.classList.contains("hmi-page")) {
          pageEls.push(child);
        }
      }
      if (pageEls.length > 0) {
        pageCount = pageEls.length;
      }
    }

    if (isHmiActive()) {
      bindCarouselGestures();
      bindSimDrawer();
      bindNavigationAndKeyboard();
      installLegacyCompatibility();

      var initial = determineInitialPage();
      goTo(initial, { animate: false, persist: false, silent: true });
    } else {
      // Still bind sim drawer & manifest discovery even if .hmi-mode isn't set yet
      bindSimDrawer();
    }

    // Apply any manifest that arrived before init, or probe active sprite scene directly
    if (lastManifestCaps) {
      applyManifestCapabilities(lastManifestCaps);
    } else if (window.__m37Scene && typeof window.__m37Scene.getCapabilities === "function") {
      applyManifestCapabilities(window.__m37Scene.getCapabilities());
    }
  }

  // Public API
  window.HmiCarousel = {
    goTo: goTo,
    next: next,
    prev: prev,
    getPage: getPage,
    onChange: onChange,
    setSimDrawerOpen: setSimDrawerOpen,
    isSimDrawerOpen: isSimDrawerOpen,
    refreshLayout: refreshLayout,
    applyManifest: applyManifestCapabilities
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
