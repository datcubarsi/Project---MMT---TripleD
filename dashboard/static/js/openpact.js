/* ==========================================================================
   OpenGuard Kids (OpenPact) — Frontend Controller (Real FastAPI + CSRF + 7x48)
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

  /* ---------- 2. Toast ---------- */
  function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, (m) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[m]));
  }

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
    }, 3400);
  };

  /* ---------- 3. Spotlight & Sliding Pill ---------- */
  function bindSpotlights() {
    document.querySelectorAll(".pro-card, .dark-pro-card").forEach((card) => {
      card.addEventListener("mousemove", (e) => {
        const rect = card.getBoundingClientRect();
        card.style.setProperty("--mx", `${e.clientX - rect.left}px`);
        card.style.setProperty("--my", `${e.clientY - rect.top}px`);
      });
    });
  }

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

  /* ---------- 4. Dropdowns & Modals ---------- */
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
    if (!navigator.clipboard) {
      window.showToast(label, text, "info");
      return;
    }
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

  /* ---------- 5. Unified JSON API Helper (Cookie Session + X-CSRF-Token) ---------- */
  async function apiRequest(method, url, payload = undefined) {
    const headers = { "X-CSRF-Token": CSRF_TOKEN() };
    const opts = { method, headers, credentials: "same-origin" };
    if (payload !== undefined) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(payload);
    }
    const res = await fetch(url, opts);
    if (res.status === 204) return null;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = Array.isArray(data.detail)
        ? data.detail.map((d) => d.msg || JSON.stringify(d)).join("; ")
        : (data.detail || "Không thể xử lý yêu cầu");
      throw new Error(detail);
    }
    return data;
  }
  window.ogkApi = apiRequest;

  /* ---------- 6. Auth Actions ---------- */
  window.submitLogin = async function (e) {
    e.preventDefault();
    const form = e.target;
    const email = form.email.value.trim();
    const password = form.password.value;
    const totpEl = form.querySelector('input[name="totp_code"]');
    const totp_code = totpEl && totpEl.value.trim() ? totpEl.value.trim() : null;
    try {
      const payload = { email, password };
      if (totp_code) payload.totp_code = totp_code;
      const data = await apiRequest("POST", "/auth/login", payload);
      window.location.href = data.user.role === "child-view" ? "/child/focus" : "/parent/overview";
    } catch (err) {
      if (String(err.message).includes("TOTP") || String(err.message).includes("2FA")) {
        const wrap = document.getElementById("login-totp-wrap");
        if (wrap) wrap.classList.remove("hidden");
        if (totpEl) totpEl.focus();
      }
      window.showToast("Đăng nhập thất bại", err.message, "error");
    }
  };

  window.setupTotp2fa = async function () {
    try {
      const data = await apiRequest("POST", "/auth/2fa/setup", {});
      const box = document.getElementById("totp-setup-box");
      const secEl = document.getElementById("totp-secret-code");
      const uriEl = document.getElementById("totp-uri-text");
      if (secEl) secEl.textContent = data.secret;
      if (uriEl) uriEl.textContent = data.otpauth_uri;
      if (box) box.classList.remove("hidden");
      window.showToast("Đã tạo khóa TOTP", "Hãy thêm vào Authenticator rồi nhập mã 6 số để kích hoạt.", "info");
    } catch (err) {
      window.showToast("Không thiết lập được 2FA", err.message, "error");
    }
  };

  window.enableTotp2fa = async function (e) {
    e.preventDefault();
    const code = e.target.code.value.trim();
    try {
      await apiRequest("POST", "/auth/2fa/enable", { code });
      window.showToast("Đã kích hoạt 2FA TOTP!", "Tài khoản phụ huynh hiện được bảo vệ 2 lớp.", "success");
      setTimeout(() => window.location.reload(), 550);
    } catch (err) {
      window.showToast("Kích hoạt 2FA thất bại", err.message, "error");
    }
  };

  window.disableTotp2fa = async function (e) {
    e.preventDefault();
    const f = e.target;
    try {
      await apiRequest("POST", "/auth/2fa/disable", {
        password: f.password.value,
        code: f.code.value.trim(),
      });
      window.showToast("Đã tắt TOTP 2FA", "Đã cập nhật trạng thái bảo mật.", "warn");
      setTimeout(() => window.location.reload(), 550);
    } catch (err) {
      window.showToast("Không tắt được 2FA", err.message, "error");
    }
  };

  window.quickDemoLogin = async function (email, password) {
    try {
      const data = await apiRequest("POST", "/auth/login", { email, password });
      window.location.href = data.user.role === "child-view" ? "/child/focus" : "/parent/overview";
    } catch (err) {
      window.showToast("Không thể đăng nhập demo", err.message, "error");
    }
  };

  window.submitRegister = async function (e) {
    e.preventDefault();
    const form = e.target;
    const full_name = form.full_name.value.trim();
    const email = form.email.value.trim();
    const password = form.password.value;
    const child_name = form.child_name ? form.child_name.value.trim() : "";
    const age_group = form.age_group ? form.age_group.value : "6-11";
    try {
      await apiRequest("POST", "/auth/register", { email, full_name, password });
      const loginData = await apiRequest("POST", "/auth/login", { email, password });
      if (child_name) {
        const cRes = await fetch("/children", {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": loginData.csrf_token,
          },
          body: JSON.stringify({ display_name: child_name, age_group }),
        });
        if (!cRes.ok) {
          const err = await cRes.json().catch(() => ({}));
          throw new Error(err.detail || "Đã tạo tài khoản phụ huynh nhưng chưa tạo được hồ sơ trẻ.");
        }
      }
      window.location.href = "/parent/overview";
    } catch (err) {
      window.showToast("Đăng ký thất bại", err.message, "error");
    }
  };

  window.logoutUser = async function () {
    try {
      await apiRequest("POST", "/auth/logout");
    } catch (_) {
      /* ignore */
    }
    window.location.href = "/login";
  };

  /* ---------- 7. Parent Actions (Children, Enroll, Commands, Requests, Wipe) ---------- */
  window.submitAddChild = async function (e) {
    e.preventDefault();
    const form = e.target;
    try {
      const child = await apiRequest("POST", "/children", {
        display_name: form.display_name.value.trim(),
        age_group: form.age_group.value,
      });
      window.showToast("Đã thêm hồ sơ trẻ", child.display_name, "success");
      setTimeout(() => { window.location.href = `/parent/overview?child_id=${child.id}`; }, 400);
    } catch (err) {
      window.showToast("Lỗi tạo hồ sơ", err.message, "error");
    }
  };

  window.submitCreateViewerAccount = async function (e, childId) {
    e.preventDefault();
    const form = e.target;
    try {
      await apiRequest("POST", `/children/${childId}/view-account`, {
        email: form.email.value.trim(),
        password: form.password.value,
      });
      window.showToast("Đã tạo tài khoản child-view", form.email.value.trim(), "success");
      setTimeout(() => window.location.reload(), 550);
    } catch (err) {
      window.showToast("Lỗi tạo tài khoản", err.message, "error");
    }
  };

  window.generateEnrollCode = async function (childId) {
    try {
      const res = await apiRequest("POST", "/enroll/code", { child_id: childId });
      const codeEl = document.getElementById("enroll-code-value");
      const expEl = document.getElementById("enroll-code-expiry");
      if (codeEl) codeEl.textContent = res.code;
      if (expEl) {
        const iso = String(res.expires_at).endsWith("Z") ? res.expires_at : `${res.expires_at}Z`;
        expEl.textContent = new Date(iso).toLocaleTimeString("vi-VN");
      }
      window.openModal("modal-enroll-code");
    } catch (err) {
      window.showToast("Không tạo được mã ghép", err.message, "error");
    }
  };

  window.revokeDevice = async function (deviceId, deviceName) {
    if (!confirm(`Thu hồi thiết bị "${deviceName}"? Mọi token của thiết bị sẽ bị vô hiệu hóa ngay.`)) return;
    try {
      await apiRequest("DELETE", `/enroll/devices/${deviceId}`);
      window.showToast("Đã thu hồi thiết bị", deviceName, "warn");
      setTimeout(() => window.location.reload(), 500);
    } catch (err) {
      window.showToast("Lỗi thu hồi thiết bị", err.message, "error");
    }
  };

  window.sendDeviceCommand = async function (deviceId, type, minutes = null, label = "") {
    try {
      const payload = { device_id: deviceId, type };
      if (minutes !== null) payload.minutes = minutes;
      await apiRequest("POST", "/commands", payload);
      window.showToast("Đã gửi lệnh tới thiết bị", label || type, "info");
      setTimeout(() => window.location.reload(), 550);
    } catch (err) {
      window.showToast("Không gửi được lệnh", err.message, "error");
    }
  };

  window.toggleParentPause = async function (childId, hours) {
    try {
      await apiRequest("POST", `/policy/children/${childId}/pause?hours=${hours}`, {});
      window.showToast(
        hours > 0 ? "Đã bật chế độ tạm nghỉ 2 giờ" : "Đã khôi phục kiểm soát",
        "Trạng thái được ghi vào nhật ký kiểm toán.",
        "info"
      );
      setTimeout(() => window.location.reload(), 550);
    } catch (err) {
      window.showToast("Lỗi cập nhật tạm nghỉ", err.message, "error");
    }
  };

  window.handleRequestDecision = async function (reqId, decision) {
    const noteEl = document.getElementById(`reply-note-${reqId}`);
    const note = noteEl ? noteEl.value.trim() : "";
    try {
      const apiDecision = decision === "approved" || decision === "approve" ? "approve" : "deny";
      await apiRequest("POST", `/requests/${reqId}/decide`, {
        decision: apiDecision,
        note: note || null,
      });
      window.showToast(
        decision === "approved" ? "Đã duyệt yêu cầu" : "Đã từ chối yêu cầu",
        "Đã ghi nhận & đồng bộ chính sách.",
        decision === "approved" ? "success" : "warn"
      );
      setTimeout(() => window.location.reload(), 500);
    } catch (err) {
      window.showToast("Lỗi xử lý yêu cầu", err.message, "error");
    }
  };

  window.updateChildAgeGroup = async function (childId, ageGroup) {
    try {
      await apiRequest("PATCH", `/children/${childId}`, { age_group: ageGroup });
      window.showToast("Đã cập nhật nhóm tuổi", ageGroup, "success");
      setTimeout(() => window.location.reload(), 450);
    } catch (err) {
      window.showToast("Lỗi cập nhật", err.message, "error");
    }
  };

  window.wipeChildData = async function (childId, childName) {
    if (!confirm(`Xóa toàn bộ dữ liệu hoạt động, yêu cầu và bộ đệm Agent của "${childName}"? Hành động không thể hoàn tác.`)) return;
    try {
      const res = await apiRequest("DELETE", `/reports/children/${childId}/data`);
      const eventsDel = res && res.deleted ? res.deleted.events : 0;
      const devTotal = res ? (res.devices_total || 0) : 0;
      window.showToast(
        "Đã xóa toàn bộ dữ liệu",
        `Đã xóa ${eventsDel} sự kiện và thông báo tới ${devTotal} thiết bị.`,
        "warn"
      );
      setTimeout(() => window.location.reload(), 700);
    } catch (err) {
      window.showToast("Lỗi xóa dữ liệu", err.message, "error");
    }
  };

  window.deleteChildProfile = async function (childId, childName) {
    if (!confirm(`Xác nhận xóa vĩnh viễn hồ sơ "${childName}" và mọi thiết bị liên quan?`)) return;
    try {
      await apiRequest("DELETE", `/children/${childId}`);
      window.showToast("Đã xóa hồ sơ", childName, "warn");
      setTimeout(() => { window.location.href = "/parent/overview"; }, 450);
    } catch (err) {
      window.showToast("Không thể xóa hồ sơ", err.message, "error");
    }
  };

  /* ---------- 8. Child Request Submission & Reward Tasks ---------- */
  window.submitCreateTask = async function (e, childId) {
    e.preventDefault();
    const form = e.target;
    try {
      await apiRequest("POST", `/tasks/children/${childId}`, {
        title: form.title.value.trim(),
        reward_minutes: parseInt(form.reward_minutes.value || "15", 10),
      });
      window.showToast("Đã giao nhiệm vụ mới", "Con sẽ thấy nhiệm vụ trên Web và Ứng dụng Desktop.", "success");
      setTimeout(() => window.location.reload(), 450);
    } catch (err) {
      window.showToast("Không giao được nhiệm vụ", err.message, "error");
    }
  };

  window.completeChildTask = async function (taskId) {
    const noteEl = document.getElementById(`task-note-${taskId}`);
    const child_note = noteEl && noteEl.value.trim() ? noteEl.value.trim() : null;
    try {
      await apiRequest("POST", `/tasks/${taskId}/complete`, { child_note });
      window.showToast("Đã báo hoàn thành!", "Chờ Bố/Mẹ xác nhận để nhận phút thưởng nhé.", "success");
      setTimeout(() => window.location.reload(), 450);
    } catch (err) {
      window.showToast("Chưa gửi được", err.message, "error");
    }
  };

  window.decideParentTask = async function (taskId, decision) {
    try {
      const t = await apiRequest("POST", `/tasks/${taskId}/decide`, { decision });
      window.showToast(
        decision === "approved" ? `Đã thưởng +${t.reward_minutes} phút!` : "Đã gửi lại cho con làm thêm",
        "Chính sách đã được cập nhật & đẩy về thiết bị.",
        decision === "approved" ? "success" : "warn"
      );
      setTimeout(() => window.location.reload(), 500);
    } catch (err) {
      window.showToast("Lỗi xử lý nhiệm vụ", err.message, "error");
    }
  };

  window.deleteParentTask = async function (taskId) {
    if (!confirm("Xóa nhiệm vụ này?")) return;
    try {
      await apiRequest("DELETE", `/tasks/${taskId}`);
      window.showToast("Đã xóa nhiệm vụ", "", "info");
      setTimeout(() => window.location.reload(), 400);
    } catch (err) {
      window.showToast("Không xóa được nhiệm vụ", err.message, "error");
    }
  };

  window.submitChildWebRequest = async function (e, childId) {
    e.preventDefault();
    const form = e.target;
    const type = form.type.value;
    const payload = {
      type,
      minutes: type === "more_time" ? parseInt(form.minutes.value || "15", 10) : null,
      subject: type === "false_block" ? form.subject.value.trim() : null,
      message: form.message.value.trim() || null,
    };
    try {
      await apiRequest("POST", `/requests/children/${childId}`, payload);
      window.showToast("Đã gửi yêu cầu tới Bố/Mẹ", "Bố/Mẹ sẽ nhận và phản hồi ngay.", "success");
      setTimeout(() => window.location.reload(), 500);
    } catch (err) {
      window.showToast("Không gửi được yêu cầu", err.message, "error");
    }
  };

  /* ---------- 9. Policy Editor (7x48 Schedule Matrix + Apps SHA-256 + Web Filter) ---------- */
  window.initPolicyEditor = function (initialPolicy, childId) {
    const state = JSON.parse(JSON.stringify(initialPolicy));
    const matrixEl = document.getElementById("schedule-matrix-grid");
    const appsBody = document.getElementById("apps-list-body");
    const dayNames = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"];

    function renderMatrix() {
      if (!matrixEl) return;
      matrixEl.innerHTML = "";
      state.schedule_matrix.forEach((row, dayIdx) => {
        const rowWrap = document.createElement("div");
        rowWrap.className = "flex items-center gap-1.5";
        const lbl = document.createElement("span");
        lbl.className = "w-7 text-[11px] font-bold text-slate-600 shrink-0";
        lbl.textContent = dayNames[dayIdx];
        rowWrap.appendChild(lbl);

        const cellsWrap = document.createElement("div");
        cellsWrap.className = "grid grid-cols-24 sm:grid-cols-48 gap-[2px] flex-1";
        cellsWrap.style.gridTemplateColumns = "repeat(48, minmax(0, 1fr))";
        row.forEach((allowed, slotIdx) => {
          const btn = document.createElement("button");
          btn.type = "button";
          const h = String(Math.floor(slotIdx / 2)).padStart(2, "0");
          const m = slotIdx % 2 === 0 ? "00" : "30";
          btn.title = `${dayNames[dayIdx]} ${h}:${m} (${allowed ? "Cho phép" : "Khóa"})`;
          btn.className = `h-5 rounded-[3px] transition-colors ${allowed ? "bg-emerald-500 hover:bg-emerald-600" : "bg-slate-200 hover:bg-rose-300"}`;
          btn.onclick = () => {
            state.schedule_matrix[dayIdx][slotIdx] = !state.schedule_matrix[dayIdx][slotIdx];
            renderMatrix();
          };
          cellsWrap.appendChild(btn);
        });
        rowWrap.appendChild(cellsWrap);
        matrixEl.appendChild(rowWrap);
      });
    }

    function renderApps() {
      if (!appsBody) return;
      if (!state.apps.length) {
        appsBody.innerHTML = `<p class="text-xs text-slate-500 py-3">Chưa có quy tắc ứng dụng riêng. Thêm tên tiến trình + mã SHA-256 ở form bên dưới.</p>`;
        return;
      }
      appsBody.innerHTML = "";
      state.apps.forEach((app, idx) => {
        const div = document.createElement("div");
        div.className = "p-3 rounded-2xl bg-white/80 border border-slate-200/80 flex flex-wrap items-center justify-between gap-2";
        div.innerHTML = `
          <div class="min-w-0">
            <div class="flex items-center gap-2">
              <span class="text-sm font-bold text-slate-900">${escapeHtml(app.name)}</span>
              <span class="tinted-slate px-2 py-0.5 rounded-md text-[10px] font-mono">${escapeHtml(app.process_name)}</span>
              <span class="tinted-indigo px-2 py-0.5 rounded-md text-[10px] font-bold">${escapeHtml(app.category)}</span>
            </div>
            <p class="text-[11px] font-mono text-slate-400 mt-0.5 truncate">${app.sha256 ? "sha256:" + escapeHtml(app.sha256) : "Chưa gắn SHA-256 (khớp theo tên tiến trình)"}</p>
          </div>
          <div class="flex items-center gap-2">
            <select data-app-idx="${idx}" class="app-action-select px-2.5 py-1.5 rounded-xl border border-slate-200 text-xs font-semibold bg-white">
              <option value="allow" ${app.action === "allow" ? "selected" : ""}>Cho phép</option>
              <option value="limit" ${app.action === "limit" ? "selected" : ""}>Theo hạn mức</option>
              <option value="block" ${app.action === "block" ? "selected" : ""}>Chặn</option>
            </select>
            <button type="button" data-remove-app="${idx}" class="px-2.5 py-1.5 rounded-xl text-xs font-semibold text-rose-600 hover:bg-rose-50">Xóa</button>
          </div>
        `;
        appsBody.appendChild(div);
      });
      appsBody.querySelectorAll(".app-action-select").forEach((sel) => {
        sel.onchange = () => {
          const i = parseInt(sel.getAttribute("data-app-idx"), 10);
          state.apps[i].action = sel.value;
        };
      });
      appsBody.querySelectorAll("[data-remove-app]").forEach((btn) => {
        btn.onclick = () => {
          const i = parseInt(btn.getAttribute("data-remove-app"), 10);
          state.apps.splice(i, 1);
          renderApps();
        };
      });
    }

    window.applyMatrixPreset = function (preset) {
      for (let d = 0; d < 7; d++) {
        for (let s = 0; s < 48; s++) {
          if (preset === "school") {
            state.schedule_matrix[d][s] = d < 5 ? (s >= 16 && s < 42) : (s >= 18 && s < 44);
          } else if (preset === "strict") {
            state.schedule_matrix[d][s] = s >= 16 && s < 40;
          } else if (preset === "all") {
            state.schedule_matrix[d][s] = true;
          }
        }
      }
      renderMatrix();
    };

    window.addAppRule = function (e) {
      e.preventDefault();
      const f = e.target;
      const sha = f.sha256.value.trim().toLowerCase();
      if (sha && !/^[0-9a-f]{64}$/.test(sha)) {
        window.showToast("SHA-256 không hợp lệ", "Phải gồm đúng 64 ký tự hex (hoặc để trống).", "error");
        return;
      }
      state.apps.push({
        name: f.name.value.trim(),
        process_name: f.process_name.value.trim().toLowerCase(),
        sha256: sha || null,
        category: f.category.value,
        action: f.action.value,
      });
      f.reset();
      renderApps();
    };

    window.setCategoryAction = function (cat, action, btn) {
      state.category_actions[cat] = action;
      const group = btn.closest("[data-filter-group]");
      if (group) {
        group.querySelectorAll("button").forEach((b) => {
          b.className = "px-2.5 py-1 text-[11px] font-semibold rounded-lg transition-all text-slate-500 hover:text-slate-900";
        });
        const styles = {
          block: "px-2.5 py-1 text-[11px] font-semibold rounded-lg transition-all bg-rose-600 text-white shadow-sm",
          limit: "px-2.5 py-1 text-[11px] font-semibold rounded-lg transition-all bg-amber-500 text-white shadow-sm",
          allow: "px-2.5 py-1 text-[11px] font-semibold rounded-lg transition-all bg-emerald-600 text-white shadow-sm",
        };
        btn.className = styles[action];
      }
    };

    window.saveFullPolicy = async function () {
      const weekdayEl = document.getElementById("weekday-limit-input");
      const weekendEl = document.getElementById("weekend-limit-input");
      const gamesEl = document.getElementById("games-limit-input");
      const entEl = document.getElementById("ent-limit-input");
      const allowEl = document.getElementById("domain-allowlist-input");
      const blockEl = document.getElementById("domain-blocklist-input");
      const safeEl = document.getElementById("toggle-safesearch");
      const dohEl = document.getElementById("toggle-doh");
      const graceEl = document.getElementById("offline-grace-input");
      const fallbackEl = document.getElementById("offline-fallback-input");

      if (weekdayEl) state.weekday_limit_min = parseInt(weekdayEl.value, 10);
      if (weekendEl) state.weekend_limit_min = parseInt(weekendEl.value, 10);
      if (gamesEl) state.app_group_limits.games = gamesEl.value === "" ? null : parseInt(gamesEl.value, 10);
      if (entEl) state.app_group_limits.entertainment = entEl.value === "" ? null : parseInt(entEl.value, 10);
      if (allowEl) state.domain_allowlist = allowEl.value.split(/[\n,]+/).map((s) => s.trim()).filter(Boolean);
      if (blockEl) state.domain_blocklist = blockEl.value.split(/[\n,]+/).map((s) => s.trim()).filter(Boolean);
      if (safeEl) state.safesearch = safeEl.getAttribute("data-checked") === "true";
      if (dohEl) state.block_doh = dohEl.getAttribute("data-checked") === "true";
      if (graceEl) state.offline_grace_days = parseInt(graceEl.value, 10);
      if (fallbackEl) state.offline_fallback = fallbackEl.value;

      const schedule = (state.schedule_matrix || []).map((row) =>
        row.map((v) => (v ? "1" : "0")).join("")
      );
      const blocked_categories = Object.entries(state.category_actions || {})
        .filter(([, act]) => act === "block")
        .map(([cat]) => cat);
      const category_budgets_min = {};
      Object.entries(state.app_group_limits || {}).forEach(([cat, val]) => {
        if (val !== null && val !== "" && !Number.isNaN(Number(val))) {
          category_budgets_min[cat] = parseInt(val, 10);
        }
      });
      const apps = (state.apps || [])
        .map((a) => ({
          name: (a.process_name || a.name || "").trim(),
          sha256: a.sha256 || null,
        }))
        .filter((a) => a.name);
      const policyPayload = {
        quota_weekday_min: state.weekday_limit_min,
        quota_weekend_min: state.weekend_limit_min,
        schedule,
        app_mode: "blocklist",
        apps,
        blocked_domains: state.domain_blocklist || [],
        allowed_domains: state.domain_allowlist || [],
        blocked_categories,
        category_budgets_min,
        offline: {
          mode: state.offline_fallback || "fail_closed",
          max_days: state.offline_grace_days || 3,
        },
      };

      try {
        const out = await apiRequest("PUT", `/policy/children/${childId}`, policyPayload);
        window.showToast("Đã lưu chính sách mới", `Phiên bản v${out.version} (đã ký HMAC & ghi AuditLog)`, "success");
        setTimeout(() => window.location.reload(), 600);
      } catch (err) {
        window.showToast("Lỗi lưu chính sách", err.message, "error");
      }
    };

    renderMatrix();
    renderApps();
  };

  window.toggleBooleanSwitch = function (el) {
    const next = el.getAttribute("data-checked") !== "true";
    el.setAttribute("data-checked", String(next));
  };

  /* ---------- 10. 20-20-20 Eye-Break & Pomodoro Timer (Child Focus) ---------- */
  function initPomodoro() {
    const display = document.getElementById("pomo-time");
    const ring = document.getElementById("pomo-ring");
    if (!display || !ring) return;

    const CIRCUMFERENCE = 2 * Math.PI * 86;
    ring.style.strokeDasharray = CIRCUMFERENCE;
    let totalSeconds = 20 * 60;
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
      const lbl = document.getElementById("pomo-toggle-label");
      if (lbl) lbl.textContent = "Bắt đầu tập trung";
      render();
    };

    window.togglePomodoro = function () {
      const lbl = document.getElementById("pomo-toggle-label");
      if (timerId) {
        clearInterval(timerId);
        timerId = null;
        if (lbl) lbl.textContent = "Tiếp tục";
        return;
      }
      if (lbl) lbl.textContent = "Tạm dừng";
      timerId = setInterval(() => {
        if (remaining > 0) {
          remaining--;
          render();
        } else {
          clearInterval(timerId);
          timerId = null;
          if (lbl) lbl.textContent = "Bắt đầu lại";
          window.showToast("Quy tắc 20-20-20!", "Nhìn xa 6 mét trong 20 giây để bảo vệ mắt nhé!", "success");
        }
      }, 1000);
    };

    window.resetPomodoro = function () {
      clearInterval(timerId);
      timerId = null;
      remaining = totalSeconds;
      const lbl = document.getElementById("pomo-toggle-label");
      if (lbl) lbl.textContent = "Bắt đầu tập trung";
      render();
    };

    render();
  }

  /* ---------- 11. Password Strength Meter (min 10 chars per F5) ---------- */
  function initPasswordMeter() {
    const pwd = document.getElementById("reg-password");
    const meterBars = document.querySelectorAll("[data-pwd-bar]");
    const meterText = document.getElementById("pwd-strength-text");
    if (!pwd || !meterBars.length) return;
    pwd.addEventListener("input", () => {
      const v = pwd.value;
      let score = 0;
      if (v.length >= 10) score++;
      if (v.length >= 12) score++;
      if (/[A-Z]/.test(v) && /[0-9]/.test(v)) score++;
      if (/[^A-Za-z0-9]/.test(v)) score++;
      const colors = ["bg-rose-500", "bg-amber-500", "bg-sky-500", "bg-emerald-500"];
      const labels = ["Chưa đủ 10 ký tự", "Đạt tối thiểu", "Trung bình", "Khá tốt", "Rất mạnh"];
      meterBars.forEach((b, i) => {
        b.className = `h-1.5 flex-1 rounded-full transition-colors ${i < score ? colors[Math.max(0, score - 1)] : "bg-slate-200"}`;
      });
      if (meterText) meterText.textContent = v ? labels[score] : "Nhập tối thiểu 10 ký tự (chuẩn F5)";
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    applyTheme(localStorage.getItem(THEME_KEY) || "aurora", true);
    bindSpotlights();
    initPomodoro();
    initPasswordMeter();
    if (window.lucide) window.lucide.createIcons();
    requestAnimationFrame(updateAllPills);
    window.addEventListener("resize", updateAllPills);
  });
})();
