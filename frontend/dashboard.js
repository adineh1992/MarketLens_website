// MarketLens dashboard: ask our API for the numbers, then draw cards, a chart and a table.
 
const select = document.getElementById("company");
const message = document.getElementById("message");
let chart = null; // we keep the chart so we can delete it before drawing a new one
 
// The numbers we show in the table (the same easy names as in ask.py)
const TABLE_ROWS = [
  "Revenue", "Gross profit", "Operating income", "Net income", "R&D expense",
  "EPS (diluted)", "Total assets", "Total liabilities", "Shareholders' equity", "Cash",
];
 
// ---------- Helpers: make numbers easy to read ----------
 
function money(value) {
  if (value === undefined || value === null) return "-";
  if (Math.abs(value) >= 1e9) return `$${(value / 1e9).toFixed(1)}B`;
  return `$${(value / 1e6).toFixed(1)}M`;
}
 
function show(name, value) {
  if (value === undefined || value === null) return "-";
  return name === "EPS (diluted)" ? `$${value.toFixed(2)}` : money(value);
}
 
function change(now, before) {
  if (now === undefined || before === undefined || before === 0) return "";
  const percent = ((now - before) / Math.abs(before)) * 100;
  const arrow = percent >= 0 ? "▲" : "▼";
  return `${arrow} ${percent >= 0 ? "+" : ""}${percent.toFixed(1)}% vs last year`;
}
 
// ---------- 1) Fill the company list from GET /companies ----------
 
async function loadCompanies() {
  const response = await fetch("/companies");
  const companies = await response.json();
  for (const c of companies) {
    const option = document.createElement("option");
    option.value = c.ticker;
    option.textContent = `${c.name} (${c.ticker})`;
    select.appendChild(option);
  }
  loadCompany(select.value);
}
 
// ---------- 2) Get one company's numbers from GET /financials/{ticker} ----------
 
async function loadCompany(ticker) {
  message.textContent = "Loading...";
  message.className = "";
  try {
    const response = await fetch(`/financials/${ticker}`);
    const data = await response.json();
    if (!response.ok) {
      message.textContent = `Error ${response.status}: ${data.detail}`;
      message.className = "error";
      return;
    }
    message.textContent = "";
    showCards(data.years);
    showChart(data.years);
    showTable(data.years);
  } catch (error) {
    message.textContent = "Cannot reach the server. Is uvicorn running?";
    message.className = "error";
  }
}
 
// ---------- 3) The three cards: latest year compared with the year before ----------
 
function showCards(years) {
  const last = years[years.length - 1] || {};
  const before = years[years.length - 2] || {};
  const cards = [
    ["revenue", "Revenue"],
    ["income", "Net income"],
    ["eps", "EPS (diluted)"],
  ];
  for (const [id, name] of cards) {
    document.getElementById(`${id}-label`).textContent = `${name}, FY${last.year}`;
    document.getElementById(`${id}-value`).textContent = show(name, last[name]);
    document.getElementById(`${id}-change`).textContent = change(last[name], before[name]);
  }
}
 
// ---------- 4) The chart: revenue and net income side by side ----------
 
function showChart(years) {
  const labels = years.map((y) => `FY${y.year}`);
  const toBillions = (name) => years.map((y) => (y[name] === undefined ? null : y[name] / 1e9));
 
  if (chart) chart.destroy(); // remove the old chart first
  chart = new Chart(document.getElementById("chart"), {
    type: "bar",
    data: {
      labels: labels,
      datasets: [
        { label: "Revenue", data: toBillions("Revenue"), backgroundColor: "#257de0", borderRadius: 4 },
        { label: "Net income", data: toBillions("Net income"), backgroundColor: "#f47230", borderRadius: 4 },
      ],
    },
    options: {
      maintainAspectRatio: false,
      plugins: {
        legend: { position: "top", align: "start" },
        tooltip: {
          callbacks: { label: (item) => `${item.dataset.label}: $${item.parsed.y.toFixed(1)}B` },
        },
      },
      scales: {
        x: { grid: { display: false } },
        y: { grid: { color: "#eef0f2" }, ticks: { callback: (value) => `$${value}B` } },
      },
    },
  });
}
 
// ---------- 5) The table: one row per number, one column per year ----------
 
function showTable(years) {
  let html = "<table><tr><th>Number</th>";
  for (const y of years) html += `<th>FY${y.year}</th>`;
  html += "</tr>";
  for (const name of TABLE_ROWS) {
    html += `<tr><td>${name}</td>`;
    for (const y of years) html += `<td>${show(name, y[name])}</td>`;
    html += "</tr>";
  }
  html += "</table>";
  document.getElementById("table").innerHTML = html;
}
 
// When the user picks another company, load it
select.addEventListener("change", () => loadCompany(select.value));
loadCompanies();
 