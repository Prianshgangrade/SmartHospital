(() => {
  const state = {
    token: sessionStorage.getItem("sh_token") || "",
    user: JSON.parse(sessionStorage.getItem("sh_user") || "null"),
    conversationId: null,
  };

  const $ = (id) => document.getElementById(id);

  function showAlert(msg, isError = false) {
    const el = $("alertBanner");
    if (!msg) {
      el.classList.add("hidden");
      return;
    }
    el.textContent = msg;
    el.className = isError ? "alert error" : "alert";
  }

  function renderAuth() {
    if (state.token && state.user) {
      $("loginForm").classList.add("hidden");
      $("sessionInfo").classList.remove("hidden");
      const extra = state.user.patient_id || state.user.doctor_id || "";
      $("userBadge").textContent = `${state.user.sub} (${state.user.role}${extra ? ", " + extra : ""})`;
    } else {
      $("loginForm").classList.remove("hidden");
      $("sessionInfo").classList.add("hidden");
    }
  }

  function parseJwt(token) {
    try {
      const part = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      return JSON.parse(atob(part));
    } catch {
      return { sub: "user", role: "unknown" };
    }
  }

  async function api(url, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    if (state.token) {
      headers["Authorization"] = `Bearer ${state.token}`;
    }
    if (opts.json !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(url, {
      method: opts.method || "GET",
      headers,
      body: opts.json !== undefined ? JSON.stringify(opts.json) : undefined,
    });
    const text = await resp.text();
    let data = text;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      // keep raw text fallback
    }
    if (!resp.ok) {
      const errMsg = data?.error?.message || `${resp.status} ${resp.statusText}`;
      throw new Error(`${data?.error?.code || resp.status}: ${errMsg}`);
    }
    return data;
  }

  function appendChat(role, text, meta = "", options = []) {
    const log = $("chatLog");
    const box = document.createElement("div");
    box.className = `msg ${role}`;
    if (meta) {
      const m = document.createElement("div");
      m.className = "meta";
      m.textContent = meta;
      box.appendChild(m);
    }
    const body = document.createElement("div");
    body.textContent = text;
    box.appendChild(body);
    if (options && options.length) {
      const optWrap = document.createElement("div");
      optWrap.className = "quick-prompts";
      optWrap.style.marginTop = "0.5rem";
      options.slice(0, 4).forEach((o) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip";
        b.textContent = o.slot_id ? `Book ${o.slot_id} (${o.start || ""})` : JSON.stringify(o);
        b.onclick = () => {
          $("chatMessage").value = o.slot_id ? `Yes, book slot ${o.slot_id}` : "Yes, confirm";
          $("chatMessage").focus();
        };
        optWrap.appendChild(b);
      });
      box.appendChild(optWrap);
    }
    log.appendChild(box);
    log.scrollTop = log.scrollHeight;
  }

  // Auth events
  document.querySelectorAll(".persona-strip .chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("usernameInput").value = btn.dataset.user || "";
      $("passwordInput").focus();
    });
  });

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    showAlert("");
    try {
      const data = await api("/api/identity/v1/auth/login", {
        method: "POST",
        json: {
          username: $("usernameInput").value.trim(),
          password: $("passwordInput").value,
        },
      });
      state.token = data.access_token;
      state.user = parseJwt(data.access_token);
      sessionStorage.setItem("sh_token", state.token);
      sessionStorage.setItem("sh_user", JSON.stringify(state.user));
      $("passwordInput").value = "";
      renderAuth();
      showAlert(`Signed in as ${state.user.role}.`);
    } catch (err) {
      showAlert(err.message, true);
    }
  });

  $("logoutBtn").addEventListener("click", () => {
    state.token = "";
    state.user = null;
    state.conversationId = null;
    sessionStorage.removeItem("sh_token");
    sessionStorage.removeItem("sh_user");
    renderAuth();
    showAlert("Signed out.");
  });

  // Tab switching
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      $(`tab-${tab.dataset.tab}`).classList.add("active");
    });
  });

  // Chat
  document.querySelectorAll(".prompt-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("chatMessage").value = btn.textContent;
      $("chatMessage").focus();
    });
  });

  $("resetChatBtn").addEventListener("click", () => {
    state.conversationId = null;
    $("convBadge").textContent = "New conversation";
    $("chatLog").innerHTML = "";
  });

  $("chatForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    showAlert("");
    const msg = $("chatMessage").value.trim();
    if (!msg) return;
    const refId = $("chatContextId").value.trim();
    const ctx = refId ? { ref_id: refId, patient_id: refId.startsWith("P-") ? refId : undefined } : undefined;
    appendChat("user", msg);
    $("chatMessage").value = "";
    try {
      const res = await api("/api/orchestrator/v1/chat", {
        method: "POST",
        json: { message: msg, conversation_id: state.conversationId, context: ctx },
      });
      state.conversationId = res.conversation_id;
      $("convBadge").textContent = `Conversation: ${res.conversation_id}`;
      const meta = [
        res.agent ? `agent=${res.agent}` : "",
        res.skill ? `skill=${res.skill}` : "",
        `status=${res.status}`,
        res.approval_task_id ? `approval=${res.approval_task_id}` : "",
      ].filter(Boolean).join(" | ");
      const fullReply = res.disclaimer ? `${res.reply}\n[${res.disclaimer}]` : res.reply;
      appendChat("bot", fullReply || JSON.stringify(res), meta, res.options || []);
    } catch (err) {
      appendChat("bot", `Error: ${err.message}`, "error");
    }
  });

  // Appointments & Patients
  const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  $("slotDate").value = tomorrow;

  $("loadCatalogBtn").addEventListener("click", async () => {
    try {
      const [depts, docs] = await Promise.all([
        api("/api/doctor-staff/v1/departments"),
        api("/api/doctor-staff/v1/doctors"),
      ]);
      $("slotResults").textContent = JSON.stringify({ departments: depts.items, doctors: docs.items }, null, 2);
    } catch (err) {
      showAlert(err.message, true);
    }
  });

  $("slotSearchForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    showAlert("");
    try {
      const dept = encodeURIComponent($("slotDeptId").value.trim());
      const date = encodeURIComponent($("slotDate").value);
      const res = await api(`/api/appointment/v1/appointments/slots?department_id=${dept}&date=${date}`);
      $("slotResults").textContent = JSON.stringify(res, null, 2);
      if (res.items && res.items[0] && !$("bookSlotId").value) {
        $("bookSlotId").value = res.items[0].slot_id;
      }
    } catch (err) {
      showAlert(err.message, true);
    }
  });

  $("bookForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    showAlert("");
    try {
      const idem = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()));
      const res = await api("/api/appointment/v1/appointments", {
        method: "POST",
        headers: { "Idempotency-Key": idem },
        json: {
          patient_id: $("bookPatientId").value.trim(),
          slot_id: $("bookSlotId").value.trim(),
          reason: $("bookReason").value.trim(),
        },
      });
      $("scheduleResults").textContent = JSON.stringify(res, null, 2);
      showAlert(`Appointment ${res.appointment_id} booked.`);
    } catch (err) {
      showAlert(err.message, true);
    }
  });

  $("patientSearchForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const q = encodeURIComponent($("patientQuery").value.trim());
      const res = await api(`/api/patient/v1/patients?q=${q}`);
      $("scheduleResults").textContent = JSON.stringify(res, null, 2);
    } catch (err) {
      showAlert(err.message, true);
    }
  });

  $("loadApptsBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/appointment/v1/appointments");
      $("scheduleResults").textContent = JSON.stringify(res, null, 2);
    } catch (err) {
      showAlert(err.message, true);
    }
  });

  // Approvals
  async function loadApprovals() {
    showAlert("");
    try {
      const res = await api("/api/orchestrator/v1/approvals?status=pending");
      const wrap = $("approvalsList");
      wrap.innerHTML = "";
      if (!res.items || !res.items.length) {
        wrap.textContent = "No pending approvals.";
        return;
      }
      res.items.forEach((task) => {
        const div = document.createElement("div");
        div.className = "card";
        div.style.marginBottom = "0.6rem";
        div.textContent = `${task.task_id} | ${task.action_kind} | role=${task.required_role} | status=${task.status}`;
        const row = document.createElement("div");
        row.className = "action-row";
        row.style.marginTop = "0.5rem";
        const appBtn = document.createElement("button");
        appBtn.className = "btn primary small";
        appBtn.textContent = "Approve";
        appBtn.onclick = async () => {
          try {
            await api(`/api/orchestrator/v1/approvals/${task.task_id}/decision`, {
              method: "POST",
              json: { decision: "approve" },
            });
            showAlert(`Approved ${task.task_id}.`);
            loadApprovals();
          } catch (err) {
            showAlert(err.message, true);
          }
        };
        const rejBtn = document.createElement("button");
        rejBtn.className = "btn danger small";
        rejBtn.textContent = "Reject";
        rejBtn.onclick = async () => {
          try {
            await api(`/api/orchestrator/v1/approvals/${task.task_id}/decision`, {
              method: "POST",
              json: { decision: "reject", reason: "Declined via portal review" },
            });
            showAlert(`Rejected ${task.task_id}.`);
            loadApprovals();
          } catch (err) {
            showAlert(err.message, true);
          }
        };
        row.appendChild(appBtn);
        row.appendChild(rejBtn);
        div.appendChild(row);
        wrap.appendChild(div);
      });
    } catch (err) {
      showAlert(err.message, true);
    }
  }

  $("loadApprovalsBtn").addEventListener("click", loadApprovals);

  // Clinical & Ops
  document.querySelectorAll(".ops-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      showAlert("");
      try {
        const res = await api(btn.dataset.url);
        $("clinicalOutput").textContent = JSON.stringify(res, null, 2);
      } catch (err) {
        showAlert(err.message, true);
      }
    });
  });

  $("triggerBriefBtn").addEventListener("click", async () => {
    showAlert("");
    try {
      const res = await api("/api/orchestrator/v1/operations/brief", {
        method: "POST",
        json: { window_hours: 24 },
      });
      $("clinicalOutput").textContent = JSON.stringify(res, null, 2);
    } catch (err) {
      showAlert(err.message, true);
    }
  });

  // Health
  $("checkHealthBtn").addEventListener("click", async () => {
    const grid = $("healthGrid");
    grid.innerHTML = "";
    const meta = await api("/api/services");
    for (const svc of meta.services) {
      const card = document.createElement("div");
      card.className = "health-card";
      const title = document.createElement("strong");
      title.textContent = svc;
      const status = document.createElement("div");
      try {
        const [h, r] = await Promise.all([
          api(`/api/${svc}/health`),
          api(`/api/${svc}/ready`),
        ]);
        card.classList.add(r.status === "ready" ? "ok" : "fail");
        status.textContent = `health: ${h.status} | ready: ${r.status}`;
      } catch (err) {
        card.classList.add("fail");
        status.textContent = err.message;
      }
      card.appendChild(title);
      card.appendChild(status);
      grid.appendChild(card);
    }
  });

  renderAuth();
})();
