const state = {
  companies: [],
  selected: new Set(),
  activeJobId: null,
  pollTimer: null,
};

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function shortText(value, max = 220) {
  const text = String(value ?? "");
  if (text.length <= max) return text;
  return `${text.slice(0, max)}...`;
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`${res.status} ${body}`);
  }
  return res.json();
}

function selectedIds() {
  return [...state.selected];
}

function renderSelectionMeta() {
  document.getElementById("selectionMeta").textContent = `${state.selected.size} selected`;
}

function renderCompanies() {
  const tbody = document.getElementById("companiesBody");
  tbody.innerHTML = "";

  for (const c of state.companies) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><input type="checkbox" data-id="${c.id}" ${state.selected.has(c.id) ? "checked" : ""}></td>
      <td>${c.id}</td>
      <td>${esc(c.name)}</td>
      <td>${esc(c.category)}</td>
      <td>${esc(c.employee_count)}</td>
      <td>${esc(c.contact_name)}</td>
      <td>${esc(c.contact_title)}</td>
      <td>${esc(c.city)}</td>
      <td>${esc(c.phone)}</td>
      <td>${esc(c.email)}</td>
      <td>${esc(c.website)}</td>
      <td>${esc(c.state)}</td>
      <td>${esc(c.score)}</td>
      <td>${esc(c.enrichment_status)}</td>
      <td>${esc(c.description_url)}</td>
      <td>${esc(c.enrichment_error)}</td>
      <td title="${esc(c.description)}">${esc(shortText(c.description, 180))}</td>
      <td>${esc(c.enriched_at)}</td>
    `;
    tbody.appendChild(tr);
  }

  tbody.querySelectorAll("input[type='checkbox']").forEach((el) => {
    el.addEventListener("change", (e) => {
      const id = Number(e.target.getAttribute("data-id"));
      if (e.target.checked) state.selected.add(id);
      else state.selected.delete(id);
      renderSelectionMeta();
    });
  });
}

function renderActiveJob(job) {
  const panel = document.getElementById("activeJob");
  if (!job) {
    panel.className = "job-card muted";
    panel.textContent = "No active job.";
    return;
  }

  const pct = job.total > 0 ? Math.round((job.processed / job.total) * 100) : 0;
  panel.className = "job-card";
  panel.innerHTML = `
    <div><strong>Job #${job.id}</strong> - ${job.status}</div>
    <div>Progress: ${job.processed}/${job.total} (${pct}%)</div>
    <div>Success: ${job.success} | Failed: ${job.failed}</div>
  `;
}

async function loadJobs() {
  const jobs = await api("/scrape-jobs?limit=12");
  const list = document.getElementById("jobsList");
  list.innerHTML = "";
  for (const j of jobs) {
    const li = document.createElement("li");
    li.textContent = `#${j.id} ${j.status} - ${j.processed}/${j.total} (ok:${j.success} fail:${j.failed})`;
    list.appendChild(li);
  }
  return jobs;
}

async function pollActiveJob() {
  if (!state.activeJobId) return;
  const job = await api(`/scrape-jobs/${state.activeJobId}`);
  renderActiveJob(job);
  if (job.status === "completed" || job.status === "failed") {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
    await Promise.all([loadCompanies(), loadJobs()]);
  }
}

async function loadCompanies() {
  state.companies = await api("/companies?state=cold&limit=300");
  renderCompanies();
  renderSelectionMeta();
}

async function createScrapeJob() {
  const ids = selectedIds();
  if (!ids.length) {
    alert("Select at least one company.");
    return;
  }
  const job = await api("/scrape-jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ company_ids: ids }),
  });
  state.activeJobId = job.job_id;
  await loadJobs();
  await pollActiveJob();
  if (!state.pollTimer) {
    state.pollTimer = setInterval(pollActiveJob, 2000);
  }
}

function bindUI() {
  document.getElementById("refreshCompanies").addEventListener("click", async () => {
    await Promise.all([loadCompanies(), loadJobs()]);
  });

  document.getElementById("selectVisible").addEventListener("click", () => {
    for (const c of state.companies) state.selected.add(c.id);
    renderCompanies();
    renderSelectionMeta();
  });

  document.getElementById("clearSelection").addEventListener("click", () => {
    state.selected.clear();
    renderCompanies();
    renderSelectionMeta();
  });

  document.getElementById("startScrape").addEventListener("click", createScrapeJob);
}

async function init() {
  bindUI();
  await Promise.all([loadCompanies(), loadJobs()]);
}

init().catch((err) => {
  console.error(err);
  alert(`UI load failed: ${err.message}`);
});
