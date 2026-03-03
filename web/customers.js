function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function shortText(value, max = 150) {
  const text = String(value ?? "");
  return text.length > max ? `${text.slice(0, max)}...` : text;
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
  document.getElementById("customersMeta").textContent = text;
}

function renderRows(customers) {
  const tbody = document.getElementById("customersBody");
  tbody.innerHTML = "";

  for (const c of customers) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${c.id}</td>
      <td>${esc(c.name)}</td>
      <td>${esc(c.category)}</td>
      <td>${esc(c.contact_name)}</td>
      <td>${esc(c.email)}</td>
      <td>${esc(c.phone)}</td>
      <td>${esc(c.website)}</td>
      <td>${esc(c.score)}</td>
      <td>${esc(c.customer_since)}</td>
      <td title="${esc(c.description)}">${esc(shortText(c.description))}</td>
    `;
    tbody.appendChild(tr);
  }
}

async function refreshCustomers() {
  setMeta("Loading customers...");
  const customers = await api("/customers?limit=500");
  renderRows(customers);
  setMeta(`Loaded ${customers.length} customers.`);
}

function bindUI() {
  document.getElementById("refreshCustomers").addEventListener("click", refreshCustomers);
}

async function init() {
  bindUI();
  await refreshCustomers();
}

init().catch((err) => {
  console.error(err);
  setMeta(`Error: ${err.message}`);
});
