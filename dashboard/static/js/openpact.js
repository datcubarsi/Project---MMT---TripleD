/* ==========================================================================
   OpenPact — Interactive Engine (Spotlight, Sliding Pill, Themes, Pomodoro, API)
   ========================================================================== */

(function () {
  "use strict";

  const CSRF_TOKEN = () => {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  };

  /* ---------- 1. Aurora Theme Studio ---------- */
  const THEME_KEY = "openpact_aurora_theme";
  const THEME_LABELS = {
    aurora: "Cực Quang Sương Mai",
    dawn: "Bình Minh Lụa Ấm",
    nordic: "Sương Hồ Bắc Âu",
    forest: "Rừng Sương Mờ",
  };

  function applyTheme(theme, silent = true) {
    const valid = THEME_LABELS[theme] ? theme : "aurora";
    document.documentElement.setAttribute("data-theme", valid);
    localStorage.setItem(THEME_KEY, valid);
    document.querySelectorAll("[data-theme-option]").forEach((btn) => {
      const isActive = btn.getAttribute("data-theme-option") === valid;
      btn.classList.toggle("ring-2", isActive);
      btn.classList.toggle("ring-slate-900", isActive);
      btn.classList.toggle("bg-slate-100/80", isActive);
      const check = btn.querySelector(".theme-check");
      if (check) check.classList.toggle("opacity-0", !isActive);
    });
    if (!silent) {
      window.showToast("Đã đổi phông nền", THEME_LABELS[valid], "info");
    }
  }

  window.setAuroraTheme = (theme) => applyTheme(theme, false);

  /* ---------- 2. Sonner-style Glass Toast ---------- */
  window.showToast = function (title, desc = "", type = "success") {
    const host = document.getElementById("toast-host");
    if (!host) return;
    const colors = {
      success: "bg-emerald-500",
      info: "bg-indigo-500",
      warn: "bg-amber-500",
      error: "bg-rose-500",
    };
    const el = document.createElement("div");
    el.className = "sonner-toast flex items-start gap-3 px-4 py-3 rounded-2xl max-w-sm pointer-events-auto";
    el.innerHTML = `
      <span class="w-2.5 h-2.5 rounded-full mt-1.5 shrink-0 ${colors[type] || colors.info}"></span>
      <div class="min-w-0">
        <p class="text-sm font-semibold text-slate-900 leading-tight">${escapeHtml(title)}</p>
        ${desc ? `<p class="text-xs text-slate-500 mt-0.5 leading-snug">${escapeHtml(desc)}</p>` : ""}
      </div>
    `;
    host.appendChild(el);
    setTimeout(() => {
      el.style.transition = "all 0.3s cubic-bezier(0.22, 1, 0.36, 1)";
      el.style.opacity = "0";
      el.style.transform = "translateY(8px) scale(0.96)";
      setTimeout(() => el.remove(), 320);
    }, 3200);
  };

  function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, (m) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[m]));
  }

  /* ---------- 3. Mouse Spotlight Tracking ---------- */
  function bindSpotlights() {
    document.querySelectorAll(".pro-card, .dark-pro-card").forEach((card) => {
      card.addEventListener("mousemove", (e) => {
        const rect = card.getBoundingClientRect();
        card.style.setProperty("--mx", `${e.clientX - rect.left}px`);
        card.style.setProperty("--my", `${e.clientY - rect.top}px`);
      });
    });
  }

  /* ---------- 4. Sliding Pill Indicator ---------- */
  function updateAllPills() {
    document.querySelectorAll("[data-pill-track]").forEach((track) => {
      const indicator = track.querySelector(".pill-indicator");
      const active = track.querySelector("[data-pill-active='true']");
      if (!indicator || !active) return;
      const trackRect = track.getBoundingClientRect();
      const activeRect = active.getBoundingClientRect();
      indicator.style.width = `${activeRect.width}px`;
      indicator.style.transform = `translateX(${activeRect.left - trackRect.left - 4}px)`;
    });
  }
  window.updateAllPills = updateAllPills;

  /* ---------- 5. Dropdowns & Modals ---------- */
  window.toggleDropdown = function (id) {
    document.querySelectorAll("[data-dropdown-panel]").forEach((p) => {
      if (p.id !== id) p.classList.add("hidden");
    });
    const el = document.getElementById(id);
    if (el) el.classList.toggle("hidden");
  };

  window.openModal = function (id) {
    const m = document.getElementById(id);
    if (!m) return;
    m.classList.remove("hidden");
    m.classList.add("flex");
  };

  window.closeModal = function (id) {
    const m = document.getElementById(id);
    if (!m) return;
    m.classList.add("hidden");
    m.classList.remove("flex");
  };

  window.copyText = function (text, label = "Đã sao chép") {
    navigator.clipboard.writeText(text).then(() => {
      window.showToast(label, text, "success");
    });
  };

  document.addEventListener("click", (e) => {
    if (!e.target.closest("[data-dropdown-root]")) {
      document.querySelectorAll("[data-dropdown-panel]").forEach((p) => p.classList.add("hidden"));
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.querySelectorAll("[data-modal]").forEach((m) => {
        m.classList.add("hidden");
        m.classList.remove("flex");
      });
    }
  });

  /* ---------- 6. Unified API Helper (FastAPI + CSRF) ---------- */
  async function apiPost(url, payload = {}) {
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": CSRF_TOKEN(),
      },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || "Không thể cập nhật dữ liệu");
    }
    return res.json();
  }

  /* Parent Actions */
  window.toggleAppRule = async function (el, childId, appId) {
    const next = el.getAttribute("data-checked") !== "true";
    el.setAttribute("data-checked", String(next));
    try {
      const data = await apiPost(`/api/parent/children/${childId}/apps/${appId}/toggle`, { allowed: next });
      window.showToast(next ? "Đã cho phép ứng dụng" : "Đã khóa ứng dụng", data.app_name || "", next ? "success" : "warn");
    } catch (e) {
      el.setAttribute("data-checked", String(!next));
      window.showToast("Lỗi kết nối", e.message, "error");
    }
  };

  window.setWebFilterState = async function (childId, catId, state, btn) {
    const group = btn.closest("[data-filter-group]");
    try {
      await apiPost(`/api/parent/children/${childId}/filters/${catId}`, { state });
      if (group) {
        group.querySelectorAll("button").forEach((b) => {
          b.className = "px-3 py-1.5 text-xs font-semibold rounded-lg transition-all text-slate-500 hover:text-slate-900";
        });
        const activeStyles = {
          block: "px-3 py-1.5 text-xs font-semibold rounded-lg transition-all bg-rose-600 text-white shadow-sm",
          limit: "px-3 py-1.5 text-xs font-semibold rounded-lg transition-all bg-amber-500 text-white shadow-sm",
          allow: "px-3 py-1.5 text-xs font-semibold rounded-lg transition-all bg-emerald-600 text-white shadow-sm",
        };
        btn.className = activeStyles[state];
      }
      const labels = { block: "Chặn hoàn toàn", limit: "Hạn chế theo khung giờ", allow: "Cho phép truy cập" };
      window.showToast("Đã cập nhật lọc web", labels[state], "success");
    } catch (e) {
      window.showToast("Lỗi cập nhật", e.message, "error");
    }
  };

  window.toggleSafeSearch = async function (el, childId) {
    const next = el.getAttribute("data-checked") !== "true";
    el.setAttribute("data-checked", String(next));
    try {
      await apiPost(`/api/parent/children/${childId}/safesearch`, { enabled: next });
      window.showToast("SafeSearch & YouTube Hạn chế", next ? "Đã bật bảo vệ DNS" : "Đã tắt", "info");
    } catch (e) {
      el.setAttribute("data-checked", String(!next));
    }
  };

  window.saveDailyBudget = async function (childId) {
    const input = document.getElementById("daily-budget-range");
    if (!input) return;
    const minutes = parseInt(input.value, 10);
    try {
      await apiPost(`/api/parent/children/${childId}/budget`, { daily_limit_minutes: minutes });
      window.showToast("Đã lưu hạn mức mỗi ngày", `${Math.floor(minutes / 60)}g ${minutes % 60}p / ngày`, "success");
    } catch (e) {
      window.showToast("Lỗi lưu hạn mức", e.message, "error");
    }
  };

  window.sendRemoteCommand = async function (childId, command, label) {
    try {
      await apiPost(`/api/parent/children/${childId}/remote`, { command });
      window.showToast("Đã gửi lệnh công khai", `${label} — Con sẽ thấy thông báo ngay trên máy.`, "info");
      setTimeout(() => window.location.reload(), 650);
    } catch (e) {
      window.showToast("Không thể gửi lệnh", e.message, "error");
    }
  };

  window.handleRequestDecision = async function (reqId, decision) {
    const noteEl = document.getElementById(`reply-note-${reqId}`);
    const note = noteEl ? noteEl.value.trim() : "";
    try {
      await apiPost(`/api/parent/requests/${reqId}/decide`, { decision, parent_note: note });
      window.showToast(
        decision === "approved" ? "Đã duyệt yêu cầu" : "Đã từ chối yêu cầu",
        "Đã đồng bộ ngay sang máy của con.",
        decision === "approved" ? "success" : "warn"
      );
      setTimeout(() => window.location.reload(), 550);
    } catch (e) {
      window.showToast("Lỗi xử lý yêu cầu", e.message, "error");
    }
  };

  window.applyAgePreset = async function (childId, preset) {
    try {
      await apiPost(`/api/parent/children/${childId}/preset`, { preset });
      window.showToast("Đã áp dụng gói độ tuổi", "Quy tắc & thời lượng đã được cập nhật.", "success");
      setTimeout(() => window.location.reload(), 550);
    } catch (e) {
      window.showToast("Lỗi cập nhật gói", e.message, "error");
    }
  };

  window.deleteChildProfile = async function (childId, childName) {
    if (!confirm(`Xác nhận xóa hồ sơ "${childName}" khỏi gia đình?`)) return;
    try {
      await apiPost(`/api/parent/children/${childId}/delete`, {});
      window.showToast("Đã xóa hồ sơ", childName, "warn");
      setTimeout(() => { window.location.href = "/parent/overview"; }, 500);
    } catch (e) {
      window.showToast("Không thể xóa", e.message, "error");
    }
  };

  /* ---------- 7. Pomodoro Timer (Child Focus Station) ---------- */
  function initPomodoro() {
    const display = document.getElementById("pomo-time");
    const ring = document.getElementById("pomo-ring");
    if (!display || !ring) return;

    const CIRCUMFERENCE = 2 * Math.PI * 86;
    ring.style.strokeDasharray = CIRCUMFERENCE;

    let totalSeconds = 25 * 60;
    let remaining = totalSeconds;
    let timerId = null;

    function render() {
      const m = String(Math.floor(remaining / 60)).padStart(2, "0");
      const s = String(remaining % 60).padStart(2, "0");
      display.textContent = `${m}:${s}`;
      const progress = (totalSeconds - remaining) / totalSeconds;
      ring.style.strokeDashoffset = CIRCUMFERENCE * (1 - progress);
    }

    window.setPomoMinutes = function (mins, btn) {
      clearInterval(timerId);
      timerId = null;
      totalSeconds = mins * 60;
      remaining = totalSeconds;
      document.querySelectorAll("[data-pomo-preset]").forEach((b) => {
        b.classList.remove("bg-white/20", "text-white");
        b.classList.add("bg-white/5", "text-slate-400");
      });
      if (btn) {
        btn.classList.add("bg-white/20", "text-white");
        btn.classList.remove("bg-white/5", "text-slate-400");
      }
      const toggleBtn = document.getElementById("pomo-toggle-label");
      if (toggleBtn) toggleBtn.textContent = "Bắt đầu tập trung";
      render();
    };

    window.togglePomodoro = function () {
      const toggleBtn = document.getElementById("pomo-toggle-label");
      if (timerId) {
        clearInterval(timerId);
        timerId = null;
        if (toggleBtn) toggleBtn.textContent = "Tiếp tục";
        return;
      }
      if (toggleBtn) toggleBtn.textContent = "Tạm dừng";
      timerId = setInterval(() => {
        if (remaining > 0) {
          remaining--;
          render();
        } else {
          clearInterval(timerId);
          timerId = null;
          if (toggleBtn) toggleBtn.textContent = "Bắt đầu lại";
          window.showToast("Hoàn thành phiên tập trung!", "Tuyệt vời! Hãy nghỉ mắt 5 phút nhé.", "success");
        }
      }, 1000);
    };

    window.resetPomodoro = function () {
      clearInterval(timerId);
      timerId = null;
      remaining = totalSeconds;
      const toggleBtn = document.getElementById("pomo-toggle-label");
      if (toggleBtn) toggleBtn.textContent = "Bắt đầu tập trung";
      render();
    };

    render();
  }

  /* ---------- 8. Auth Helpers (PIN Auto-Focus + Password Strength) ---------- */
  function initAuthHelpers() {
    const pins = Array.from(document.querySelectorAll(".pin-box"));
    const hiddenPin = document.getElementById("child-pin-hidden");

    function syncPin() {
      if (hiddenPin) hiddenPin.value = pins.map((p) => p.value).join("");
    }

    pins.forEach((box, idx) => {
      box.addEventListener("input", () => {
        box.value = box.value.replace(/\D/g, "").slice(0, 1);
        syncPin();
        if (box.value && idx < pins.length - 1) pins[idx + 1].focus();
      });
      box.addEventListener("keydown", (e) => {
        if (e.key === "Backspace" && !box.value && idx > 0) {
          pins[idx - 1].focus();
        }
      });
    });

    const pwd = document.getElementById("reg-password");
    const meterBars = document.querySelectorAll("[data-pwd-bar]");
    const meterText = document.getElementById("pwd-strength-text");
    if (pwd && meterBars.length) {
      pwd.addEventListener("input", () => {
        const v = pwd.value;
        let score = 0;
        if (v.length >= 6) score++;
        if (v.length >= 10) score++;
        if (/[A-Z]/.test(v) && /[0-9]/.test(v)) score++;
        if (/[^A-Za-z0-9]/.test(v)) score++;
        const colors = ["bg-rose-500", "bg-amber-500", "bg-sky-500", "bg-emerald-500"];
        const labels = ["Chưa đủ mạnh", "Yếu", "Trung bình", "Khá tốt", "Rất mạnh"];
        meterBars.forEach((b, i) => {
          b.className = `h-1.5 flex-1 rounded-full transition-colors ${i < score ? colors[Math.max(0, score - 1)] : "bg-slate-200"}`;
        });
        if (meterText) meterText.textContent = v ? labels[score] : "Nhập tối thiểu 8 ký tự";
      });
    }
  }

  /* ---------- Bootstrap ---------- */
  document.addEventListener("DOMContentLoaded", () => {
    applyTheme(localStorage.getItem(THEME_KEY) || "aurora", true);
    bindSpotlights();
    initPomodoro();
    initAuthHelpers();
    if (window.lucide) window.lucide.createIcons();
    requestAnimationFrame(updateAllPills);
    window.addEventListener("resize", updateAllPills);
  });
})();
