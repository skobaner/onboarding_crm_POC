const state = {
  rankedProspects: [],
  selectedProspects: new Set(),
  outreachEmailSent: [],
  outreachResponded: [],
  crmMeeting: [],
  crmDemo: [],
  crmOffer: [],
};

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function shortText(value, max = 140) {
  const txt = String(value ?? "");
  return txt.length > max ? `${txt.slice(0, max)}...` : txt;
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`${res.status} ${body}`);
  }
  return res.json();
}

function setMeta(text) {
  document.getElementById("workflowMeta").textContent = text;
}

function selectedIds() {
  return [...state.selectedProspects];
}

function companyById(companyId) {
  return state.rankedProspects.find((c) => Number(c.id) === Number(companyId)) || null;
}

function buildMailto(companyId, draft) {
  const company = companyById(companyId);
  const to = (company?.email || "").trim();
  const subject = encodeURIComponent(draft.subject || "");
  const body = encodeURIComponent(draft.body || "");
  const toPart = encodeURIComponent(to);
  return `mailto:${toPart}?subject=${subject}&body=${body}`;
}

function setDraftHtml(target, d, companyId = null) {
  const html = `
    <div><strong>Subject:</strong> ${esc(d.subject)}</div>
    <div style="margin-top:8px; white-space:pre-wrap;">${esc(d.body)}</div>
    <div class="muted" style="margin-top:8px;">Model: ${esc(d.model)} | Tone: ${esc(d.tone)} | Created: ${esc(d.created_at)}</div>
  `;

  if (target === "modal") {
    const company = companyById(companyId);
    const hasEmail = Boolean((company?.email || "").trim());
    const mailto = hasEmail ? buildMailto(companyId, d) : "#";
    const actionHtml = `
      <div style="margin-top:10px; display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
        <a class="mini" ${hasEmail ? `href="${mailto}"` : ""} ${hasEmail ? "" : 'aria-disabled="true"'}
           style="${hasEmail ? "" : "pointer-events:none;opacity:0.5;"} text-decoration:none; display:inline-block;">
          Compose in Email App
        </a>
        <span class="muted">${hasEmail ? `To: ${esc(company.email)}` : "No email found for this company."}</span>
      </div>
    `;
    document.getElementById("draftModalContent").innerHTML = html + actionHtml;
    document.getElementById("draftModal").classList.remove("hidden");
  } else {
    const panel = document.getElementById("draftPreview");
    panel.className = "job-card";
    panel.innerHTML = html;
  }
}

function closeDraftModal() {
  document.getElementById("draftModal").classList.add("hidden");
}

async function loadLatestDraft(companyId, autoGenerateIfMissing = false, target = "panel") {
  const panel = document.getElementById("draftPreview");
  try {
    const draft = await api(`/outreach/drafts/${companyId}`);
    setDraftHtml(target, draft, companyId);
  } catch (_err) {
    if (!autoGenerateIfMissing) {
      if (target === "modal") {
        document.getElementById("draftModalContent").textContent = `No draft found for company #${companyId}.`;
        document.getElementById("draftModal").classList.remove("hidden");
      } else {
        panel.className = "job-card muted";
        panel.textContent = `No draft found for company #${companyId} yet.`;
      }
      return;
    }

    panel.className = "job-card";
    panel.textContent = `No draft yet for #${companyId}. Generating now...`;

    await api("/outreach/draft-emails", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        company_ids: [companyId],
        tone: "concise-professional",
        cta: "Are you open to a 10-minute phone call next week?",
      }),
    });

    const draft = await api(`/outreach/drafts/${companyId}`);
    setDraftHtml(target, draft, companyId);
  }
}

function renderDashboard() {
  const tbody = document.getElementById("dashboardBody");
  tbody.innerHTML = "";
  for (const c of state.rankedProspects) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><input type="checkbox" data-id="${c.id}" ${state.selectedProspects.has(c.id) ? "checked" : ""}></td>
      <td>${c.id}</td>
      <td>${esc(c.name)}</td>
      <td>${esc(c.category)}</td>
      <td>${esc(c.score)}</td>
      <td title="${esc(c.description)}">${esc(shortText(c.description))}</td>
      <td>${esc(c.state)}</td>
      <td><button class="mini" data-draft-view="${c.id}">View Draft</button></td>
      <td><button class="mini" data-mark-sent="${c.id}">Email Sent</button></td>
    `;
    tbody.appendChild(tr);
  }

  tbody.querySelectorAll("input[type='checkbox']").forEach((el) => {
    el.addEventListener("change", (e) => {
      const id = Number(e.target.getAttribute("data-id"));
      if (e.target.checked) state.selectedProspects.add(id);
      else state.selectedProspects.delete(id);
      setMeta(`${state.selectedProspects.size} selected for outreach.`);
      if (state.selectedProspects.size === 1) {
        loadLatestDraft([...state.selectedProspects][0], false, "panel").catch(() => {});
      }
    });
  });
}

function card(company, actionLabel = "", onClick = "") {
  const action = actionLabel
    ? `<button class="mini" data-action="${onClick}" data-id="${company.id}">${actionLabel}</button>`
    : "";
  return `
    <div class="funnel-card">
      <div class="funnel-title">${esc(company.name)}</div>
      <div class="funnel-meta">#${company.id} | score ${esc(company.score)}</div>
      <div class="funnel-meta">${esc(shortText(company.description, 90))}</div>
      ${action}
    </div>
  `;
}

function renderFunnelColumn(title, companies, actionLabel = "", actionName = "") {
  const cards = companies.map((c) => card(c, actionLabel, actionName)).join("");
  return `
    <article class="funnel-col">
      <h3>${title} (${companies.length})</h3>
      <div class="funnel-cards">${cards || '<div class="muted">No companies</div>'}</div>
    </article>
  `;
}

function bindFunnelActions() {
  document.querySelectorAll("button[data-action]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      const action = e.target.getAttribute("data-action");
      const id = Number(e.target.getAttribute("data-id"));
      await handleMoveAction(action, id);
    });
  });
}

async function handleMoveAction(action, companyId) {
  const mapping = {
    to_response_received: "outreach_response_received",
    to_crm_meeting: "crm_meeting",
    to_crm_demo: "crm_demo",
    to_crm_offer: "crm_offer",
    to_customer: "customer",
  };
  const toState = mapping[action];
  if (!toState) return;

  setMeta(`Moving #${companyId} -> ${toState}...`);
  await api(`/companies/${companyId}/move-state`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      to_state: toState,
      event_type: "ui_funnel_move",
      metadata: { source: "prospects_page" },
    }),
  });
  await refreshAllData();
  setMeta(`Moved #${companyId} -> ${toState}`);
}

function renderFunnels() {
  const outreach = document.getElementById("outreachFunnel");
  outreach.innerHTML = [
    renderFunnelColumn("Email Sent", state.outreachEmailSent, "Mark Response", "to_response_received"),
    renderFunnelColumn("Response Received", state.outreachResponded, "Move to CRM Meeting", "to_crm_meeting"),
  ].join("");

  const crm = document.getElementById("crmFunnel");
  crm.innerHTML = [
    renderFunnelColumn("1. Meeting", state.crmMeeting, "Move to Demo", "to_crm_demo"),
    renderFunnelColumn("2. Demo", state.crmDemo, "Move to Offer", "to_crm_offer"),
    renderFunnelColumn("3. Offer", state.crmOffer, "Make Customer", "to_customer"),
  ].join("");

  bindFunnelActions();
}

async function loadDashboard() {
  state.rankedProspects = await api("/dashboard/prospects?limit=300");
  renderDashboard();
}

async function loadFunnels() {
  const [sent, responded, meeting, demo, offer] = await Promise.all([
    api("/companies?state=outreach_email_sent&limit=400"),
    api("/companies?state=outreach_response_received&limit=400"),
    api("/companies?state=crm_meeting&limit=400"),
    api("/companies?state=crm_demo&limit=400"),
    api("/companies?state=crm_offer&limit=400"),
  ]);

  state.outreachEmailSent = sent;
  state.outreachResponded = responded;
  state.crmMeeting = meeting;
  state.crmDemo = demo;
  state.crmOffer = offer;
  renderFunnels();
}

async function refreshAllData() {
  await Promise.all([loadDashboard(), loadFunnels()]);
}

async function runScoring() {
  setMeta("Running scoring...");
  await api("/prospects/score", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ company_ids: [] }),
  });
  await refreshAllData();
  setMeta("Scoring completed.");
}

async function draftEmailsForSelected() {
  const ids = selectedIds();
  if (!ids.length) {
    alert("Select at least one company from dashboard.");
    return;
  }
  setMeta(`Drafting emails for ${ids.length} companies...`);
  const result = await api("/outreach/draft-emails", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      company_ids: ids,
      tone: "concise-professional",
      cta: "Are you open to a 10-minute phone call next week?",
    }),
  });
  setMeta(`Drafted emails for ${result.created} companies.`);
  if (ids.length === 1) {
    await loadLatestDraft(ids[0], false, "panel");
  }
}

function bindUI() {
  document.getElementById("dashboardBody").addEventListener("click", async (e) => {
    const sentBtn = e.target.closest("button[data-mark-sent]");
    if (sentBtn) {
      const id = Number(sentBtn.getAttribute("data-mark-sent"));
      if (id) {
        setMeta(`Marking #${id} as outreach email sent...`);
        await api(`/companies/${id}/move-state`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            to_state: "outreach_email_sent",
            event_type: "ui_mark_email_sent",
            metadata: { source: "prospects_dashboard" },
          }),
        });
        await refreshAllData();
        setMeta(`Company #${id} moved to outreach funnel (email sent).`);
      }
      return;
    }

    const btn = e.target.closest("button[data-draft-view]");
    if (!btn) return;
    const id = Number(btn.getAttribute("data-draft-view"));
    if (!id) return;
    setMeta(`Loading latest draft for company #${id}...`);
    await loadLatestDraft(id, true, "modal");
    setMeta(`Showing latest draft for company #${id}`);
  });

  document.getElementById("refreshAll").addEventListener("click", async () => {
    setMeta("Refreshing...");
    await refreshAllData();
    setMeta("Refreshed.");
  });

  document.getElementById("runScoring").addEventListener("click", runScoring);
  document.getElementById("draftEmails").addEventListener("click", draftEmailsForSelected);

  document.getElementById("closeDraftModal").addEventListener("click", closeDraftModal);
  document.getElementById("draftModal").addEventListener("click", (e) => {
    if (e.target.id === "draftModal") closeDraftModal();
  });
}

async function init() {
  bindUI();
  await refreshAllData();
  setMeta("Ready");
}

init().catch((err) => {
  console.error(err);
  setMeta(`Error: ${err.message}`);
});
