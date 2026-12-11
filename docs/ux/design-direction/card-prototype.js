/* ==========================================================================
   行动卡原型交互脚本（仅用于静态设计原型验证，无网络请求）
   ========================================================================== */
(() => {
  const STORAGE_KEY = "pw_card_right_collapsed";
  const grid = document.getElementById("card-workspace-grid");
  const collapseBtn = document.getElementById("collapse-right-btn");
  const expandRail = document.getElementById("expand-right-rail");

  function setRightCollapsed(collapsed, persist) {
    if (!grid) return;
    grid.classList.toggle("is-right-collapsed", collapsed);
    if (collapseBtn) collapseBtn.setAttribute("aria-expanded", String(!collapsed));
    if (expandRail) expandRail.setAttribute("aria-expanded", String(!collapsed));
    if (persist) {
      try {
        localStorage.setItem(STORAGE_KEY, collapsed ? "1" : "0");
      } catch {
        // 隐私模式或禁用存储时静默回退
      }
    }
  }

  let savedCollapse = null;
  try {
    savedCollapse = localStorage.getItem(STORAGE_KEY);
  } catch {
    savedCollapse = null;
  }

  if (savedCollapse === "1" || savedCollapse === "0") {
    setRightCollapsed(savedCollapse === "1", false);
  } else if (window.innerWidth >= 960 && window.innerWidth < 1440) {
    setRightCollapsed(true, false);
  } else {
    setRightCollapsed(false, false);
  }

  collapseBtn?.addEventListener("click", () => setRightCollapsed(true, true));
  expandRail?.addEventListener("click", () => setRightCollapsed(false, true));

  // 标签页切换：行动图 / 派单（切换不触发未保存离开提示）
  const tabGraph = document.getElementById("tab-graph");
  const tabDispatch = document.getElementById("tab-dispatch");
  const panelGraph = document.getElementById("panel-graph");
  const panelDispatch = document.getElementById("panel-dispatch");

  function activateTab(which) {
    const isGraph = which === "graph";
    tabGraph?.setAttribute("aria-selected", String(isGraph));
    tabDispatch?.setAttribute("aria-selected", String(!isGraph));
    if (panelGraph) panelGraph.hidden = !isGraph;
    if (panelDispatch) panelDispatch.hidden = isGraph;
  }

  tabGraph?.addEventListener("click", () => activateTab("graph"));
  tabDispatch?.addEventListener("click", () => activateTab("dispatch"));
  document.getElementById("btn-dispatch-selected")?.addEventListener("click", () => activateTab("dispatch"));

  // 行动图全屏切换（含步骤编辑栏，Esc 退出）
  const graphCard = document.getElementById("graph-panel-card");
  const fullscreenBtn = document.getElementById("btn-fullscreen-graph");

  function setFullscreen(on) {
    if (!graphCard || !fullscreenBtn) return;
    graphCard.classList.toggle("is-fullscreen", on);
    fullscreenBtn.setAttribute("aria-pressed", String(on));
    fullscreenBtn.textContent = on ? "退出全屏" : "全屏";
  }

  fullscreenBtn?.addEventListener("click", () => {
    const next = !graphCard?.classList.contains("is-fullscreen");
    setFullscreen(Boolean(next));
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && graphCard?.classList.contains("is-fullscreen")) {
      setFullscreen(false);
    }
  });

  // 置顶开关：满 3 张时弹出 Top Layer Toast，不变灰
  const pinSwitch = document.getElementById("pin-switch");
  const pinToast = document.getElementById("pin-limit-toast");
  let toastTimer = null;

  pinSwitch?.addEventListener("click", () => {
    const checked = pinSwitch.getAttribute("aria-checked") === "true";
    if (!checked) {
      // 模拟已满 3 张场景，弹出 Top Layer Toast
      if (pinToast && typeof pinToast.showPopover === "function") {
        pinToast.showPopover();
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => {
          try {
            pinToast.hidePopover();
          } catch {
            // ignore
          }
        }, 3200);
      }
      return;
    }
    pinSwitch.setAttribute("aria-checked", "false");
  });

  // 未保存修改状态与离开提醒对话框
  let isDirty = false;
  let pendingLeaveHref = null;
  const dirtyBadge = document.getElementById("dirty-badge");
  const saveBtn = document.getElementById("save-card-btn");
  const saveReason = document.getElementById("save-disabled-reason");
  const leaveDialog = document.getElementById("leave-confirm-dialog");

  function setDirty(nextDirty) {
    isDirty = nextDirty;
    if (dirtyBadge) dirtyBadge.hidden = !isDirty;
    if (saveBtn) saveBtn.disabled = !isDirty;
    if (saveReason) saveReason.hidden = isDirty;
  }

  document.querySelectorAll("[data-dirty-track]").forEach((el) => {
    el.addEventListener("input", () => setDirty(true));
    el.addEventListener("change", () => setDirty(true));
  });

  saveBtn?.addEventListener("click", () => {
    setDirty(false);
  });

  // 快速记进展禁用态联动
  const quickInput = document.getElementById("quick-progress");
  const quickBtn = document.getElementById("quick-progress-btn");
  const quickReason = document.getElementById("quick-progress-reason");

  function syncQuickProgress() {
    const hasText = Boolean(quickInput?.value.trim());
    if (quickBtn) quickBtn.disabled = !hasText;
    if (quickReason) quickReason.hidden = hasText;
  }
  quickInput?.addEventListener("input", syncQuickProgress);
  syncQuickProgress();

  // 导航与返回看板拦截（有未保存修改时打开 <dialog>）
  document.querySelectorAll("a[data-leave-guard]").forEach((link) => {
    link.addEventListener("click", (e) => {
      if (!isDirty || !leaveDialog) return;
      e.preventDefault();
      pendingLeaveHref = link.getAttribute("href");
      leaveDialog.showModal();
    });
  });

  leaveDialog?.addEventListener("close", () => {
    const val = leaveDialog.returnValue;
    leaveDialog.returnValue = "";
    if (val === "save-leave") {
      setDirty(false);
      if (pendingLeaveHref) window.location.href = pendingLeaveHref;
    } else if (val === "discard-leave") {
      setDirty(false);
      if (pendingLeaveHref) window.location.href = pendingLeaveHref;
    }
    pendingLeaveHref = null;
  });

  window.addEventListener("beforeunload", (e) => {
    if (isDirty) {
      e.preventDefault();
    }
  });
})();
