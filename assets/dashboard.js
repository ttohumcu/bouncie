const fmtDate = (iso) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString();
};

const fmtNum = (n, digits = 1) =>
  typeof n === "number" ? n.toLocaleString(undefined, { maximumFractionDigits: digits }) : "—";

const FLEET = {
  cls550: {
    id: "cls550",
    vin: "WDDLJ9BB2GA167645",
    displayName: "2016 Mercedes-Benz CLS 550 4MATIC",
    shortName: "2016 CLS 550",
    photo: "assets/cls550.png",
    photoFallback: "assets/cls550-placeholder.svg",
    heading: "Vehicle (current)",
    files: {
      vehicles: "cls550_vehicles",
      trips: "cls550_trips",
      stats: "cls550_stats",
      history: "cls550_vehicle_history",
    },
  },
  accord: {
    id: "accord",
    vin: "1HGCY2F56PA059578",
    displayName: "2023 Honda Accord Hybrid Sport",
    shortName: "2023 Accord",
    photo: "assets/car.png",
    photoFallback: "assets/car.png",
    heading: "Vehicle (archive)",
    files: {
      vehicles: "vehicles",
      trips: "trips",
      stats: "stats",
      history: "vehicle_history",
    },
  },
};

const DEFAULT_VEHICLE = "cls550";

async function fetchJson(path) {
  const res = await fetch(`${path}?t=${Date.now()}`);
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  return res.json();
}

async function fetchEncrypted(path, key) {
  const res = await fetch(`${path}?t=${Date.now()}`);
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  const buf = new Uint8Array(await res.arrayBuffer());
  // Format: iv (12 bytes) + ciphertext; salt is shared and stored in last_updated.json
  const iv = buf.slice(0, 12);
  const ciphertext = buf.slice(12);
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv }, key, ciphertext);
  return JSON.parse(new TextDecoder().decode(plain));
}

async function deriveKey(password, saltB64) {
  const salt = Uint8Array.from(atob(saltB64), (c) => c.charCodeAt(0));
  const raw = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveKey"]
  );
  return crypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations: 100_000, hash: "SHA-256" },
    raw,
    { name: "AES-GCM", length: 256 },
    false,
    ["decrypt"]
  );
}

async function tryUnlock(password, saltB64) {
  const key = await deriveKey(password, saltB64);
  // AES-GCM throws on wrong password (auth tag mismatch)
  await fetchEncrypted("data/vehicles.json.enc", key);
  return key;
}

function card(label, value, sub) {
  const el = document.createElement("div");
  el.className = "card";
  el.innerHTML = `<div class="label">${label}</div><div class="value">${value}</div>${sub ? `<div class="sub">${sub}</div>` : ""}`;
  return el;
}

function noDataBanner(message) {
  const el = document.createElement("p");
  el.className = "sub no-data";
  el.textContent = message;
  return el;
}

function selectedVehicleId() {
  const params = new URLSearchParams(location.search);
  const query = params.get("vehicle");
  if (query === "accord" || query === "cls550") return query;
  const hash = (location.hash || "").replace("#", "");
  if (hash === "accord" || hash === "cls550") return hash;
  return DEFAULT_VEHICLE;
}

function writeVehicleQuery(vehicleId) {
  const url = new URL(location.href);
  url.searchParams.set("vehicle", vehicleId);
  history.replaceState(null, "", url);
}

// ── Map state ────────────────────────────────────────────────────────────────
let _map = null;
let _routeLayerMap = new Map(); // transactionId → L.Polyline
let _activeLayer = null;
let _activeRow = null;

function destroyMap() {
  if (_map) {
    _map.remove();
    _map = null;
  }
  _routeLayerMap = new Map();
  _activeLayer = null;
  _activeRow = null;
  const mapEl = document.getElementById("trip-map");
  if (mapEl) mapEl.innerHTML = "";
}

function focusTrip(txId, layer, row) {
  if (_activeLayer) _activeLayer.setStyle({ color: "#58a6ff", weight: 2, opacity: 0.4 });
  if (_activeRow) _activeRow.classList.remove("row-active");

  if (layer) {
    layer.setStyle({ color: "#f85149", weight: 4, opacity: 1 });
    layer.bringToFront();
    _map.fitBounds(layer.getBounds().pad(0.25));
  }
  if (row) {
    row.classList.add("row-active");
    row.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  _activeLayer = layer || null;
  _activeRow = row || null;
}

function initMap(trips, vehicles) {
  const mapEl = document.getElementById("trip-map");
  if (!mapEl || typeof L === "undefined") return;

  destroyMap();
  _map = L.map("trip-map", { preferCanvas: true });
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    maxZoom: 19,
    className: "map-tiles-dark",
  }).addTo(_map);

  const allLatLngs = [];

  for (const t of trips) {
    const coords = t.gps?.coordinates;
    if (!coords || coords.length < 2) continue;
    // GeoJSON stores [lon, lat]; Leaflet wants [lat, lon]
    const latlngs = coords.map(([lon, lat]) => [lat, lon]);
    allLatLngs.push(...latlngs);

    const poly = L.polyline(latlngs, { color: "#58a6ff", weight: 2, opacity: 0.4 }).addTo(_map);
    const txId = t.transactionId;
    if (txId) _routeLayerMap.set(txId, poly);

    poly.on("click", () => {
      const row = txId ? document.querySelector(`tr[data-txid="${txId}"]`) : null;
      focusTrip(txId, poly, row);
    });
  }

  // Current vehicle location pins
  for (const v of vehicles) {
    const stats = v.stats || {};
    const loc = stats.location || {};
    const lat = loc.lat ?? loc.latitude;
    const lon = loc.lon ?? loc.longitude;
    if (!lat || !lon) continue;
    const name = v.nickName || v.imei || "Vehicle";
    L.circleMarker([lat, lon], {
      radius: 9, fillColor: "#f85149", color: "#fff", weight: 2, fillOpacity: 1,
    }).addTo(_map).bindPopup(`<b>${name}</b><br><small>${fmtDate(stats.lastUpdated)}</small>`);
  }

  if (allLatLngs.length > 0) {
    _map.fitBounds(allLatLngs, { padding: [20, 20] });
  } else {
    _map.setView([27.95, -82.46], 10);
  }
  setTimeout(() => _map && _map.invalidateSize(), 50);
}

// ── Date filter ──────────────────────────────────────────────────────────────
const MONTH_NAMES = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];

function clearSection(section) {
  if (!section) return;
  section.style.display = "";
  section.querySelectorAll(".table-filters, .no-data").forEach((el) => el.remove());
  const tbody = section.querySelector("tbody");
  if (tbody) tbody.innerHTML = "";
}

function attachDateFilters(section) {
  const rows = [...section.querySelectorAll("tbody tr[data-date]")];
  if (rows.length < 10) return;

  const yearMonths = new Map();
  for (const r of rows) {
    const d = r.dataset.date;
    if (!d) continue;
    const y = d.slice(0, 4), m = d.slice(5, 7);
    if (!yearMonths.has(y)) yearMonths.set(y, new Set());
    yearMonths.get(y).add(m);
  }
  const years = [...yearMonths.keys()].sort().reverse();
  if (!years.length) return;

  const wrap = document.createElement("div");
  wrap.className = "table-filters";

  const yearSel = document.createElement("select");
  yearSel.className = "filter-select";
  yearSel.innerHTML = `<option value="">All years</option>` +
    years.map(y => `<option value="${y}">${y}</option>`).join("");

  const monthSel = document.createElement("select");
  monthSel.className = "filter-select";

  const countEl = document.createElement("span");
  countEl.className = "filter-count";

  function updateMonths() {
    const y = yearSel.value;
    const set = y ? yearMonths.get(y) : new Set([...yearMonths.values()].flatMap(s => [...s]));
    const months = [...set].sort();
    monthSel.innerHTML = `<option value="">All months</option>` +
      months.map(m => `<option value="${m}">${MONTH_NAMES[+m - 1]}</option>`).join("");
  }

  function applyFilter() {
    const y = yearSel.value, m = monthSel.value;
    let n = 0;
    for (const r of rows) {
      const d = r.dataset.date || "";
      const show = (!y || d.startsWith(y)) && (!m || d.slice(5, 7) === m);
      r.hidden = !show;
      if (show) n++;
    }
    countEl.textContent = `${n} of ${rows.length}`;
  }

  updateMonths();
  applyFilter();

  yearSel.addEventListener("change", () => { updateMonths(); applyFilter(); });
  monthSel.addEventListener("change", applyFilter);

  const lbl = (t) => Object.assign(document.createElement("span"), { textContent: t, className: "filter-label" });
  wrap.append(lbl("Year"), yearSel, lbl("Month"), monthSel, countEl);
  section.querySelector(".table-wrap").before(wrap);
}

// ── Render functions ─────────────────────────────────────────────────────────

let _statsCache = null;
let _rangeBound = false;
let _store = null;
let _activeVehicle = DEFAULT_VEHICLE;

function renderSummaryForRange(stats, range) {
  const root = document.getElementById("summary");
  root.innerHTML = "";
  const daily = stats.daily || [];
  const today = new Date().toISOString().slice(0, 10);

  let days;
  if (range === "today") {
    days = daily.filter(d => d.date === today);
  } else if (range === "7d") {
    const cutoff = new Date(Date.now() - 7 * 86400000).toISOString().slice(0, 10);
    days = daily.filter(d => d.date >= cutoff);
  } else if (range === "30d") {
    const cutoff = new Date(Date.now() - 30 * 86400000).toISOString().slice(0, 10);
    days = daily.filter(d => d.date >= cutoff);
  } else {
    days = daily;
  }

  const sum = (f) => days.reduce((s, d) => s + (d[f] || 0), 0);
  const totalTrips = sum("trips");
  const totalMiles = sum("miles");
  const totalFuel  = sum("fuel");
  const totalIdle  = sum("idle_min");

  if (days.length === 0 || totalTrips === 0) {
    root.appendChild(noDataBanner(range === "today" ? "No trips recorded today." : "No trips in this period."));
    return;
  }

  const avgMpg  = totalFuel > 0 ? totalMiles / totalFuel : null;
  const bestDay = days.reduce((b, d) => d.miles > b.miles ? d : b, { miles: 0, date: "" });

  root.append(
    card("Trips", fmtNum(totalTrips, 0), `across ${days.length} day${days.length !== 1 ? "s" : ""}`),
    card("Miles", fmtNum(totalMiles), `avg ${fmtNum(totalMiles / days.length)} / day`),
    card("Fuel used", `${fmtNum(totalFuel, 2)} gal`, "consumed"),
    card("Idle time", `${fmtNum(Math.round(totalIdle), 0)} min`, "engine idle"),
    card("Hard events", `${fmtNum(sum("hard_brakes"), 0)} / ${fmtNum(sum("hard_accels"), 0)}`, "brakes / accels"),
  );

  if (avgMpg != null) root.append(card("Avg MPG", fmtNum(avgMpg, 1), "miles per gallon"));
  if (bestDay.miles > 0) root.append(card("Best day", `${fmtNum(bestDay.miles)} mi`, bestDay.date));

  if (range === "all" && days.length > 1) {
    let maxStreak = 0, cur = 0, prev = null;
    for (const d of days) {
      if (prev) {
        const diff = Math.round((new Date(d.date) - new Date(prev)) / 86400000);
        cur = diff === 1 ? cur + 1 : 1;
      } else {
        cur = 1;
      }
      if (cur > maxStreak) maxStreak = cur;
      prev = d.date;
    }
    root.append(card("Longest streak", `${maxStreak} day${maxStreak !== 1 ? "s" : ""}`, "consecutive days with trips"));
  }
}

function bindRangeButtons() {
  if (_rangeBound) return;
  _rangeBound = true;
  document.querySelectorAll(".trb").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".trb").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      renderSummaryForRange(_statsCache || { daily: [] }, btn.dataset.range);
    });
  });
}

function renderSummary(stats) {
  _statsCache = stats;
  bindRangeButtons();
  document.querySelectorAll(".trb").forEach(b => b.classList.toggle("active", b.dataset.range === "all"));
  const hasTrips = ((stats.totals || {}).trips_all || 0) > 0 || (stats.daily || []).length > 0;
  if (!hasTrips) {
    const root = document.getElementById("summary");
    root.innerHTML = "";
    root.appendChild(noDataBanner("No trip history yet — this view will populate once the device records trips for this vehicle."));
    return;
  }
  renderSummaryForRange(stats, "all");
}

function vehiclePhoto(fleet, vehicle) {
  const img = document.createElement("img");
  img.src = fleet.photo;
  img.alt = fleet.displayName;
  img.addEventListener("error", () => {
    if (img.src.indexOf(fleet.photoFallback) === -1) img.src = fleet.photoFallback;
  });
  return img;
}

function renderVehicles(vehicles, fleet) {
  const root = document.getElementById("vehicles");
  root.innerHTML = "";
  document.getElementById("vehicles-heading").textContent = fleet.heading;
  const list = vehicles.length ? vehicles : [{
    vin: fleet.vin,
    nickName: fleet.shortName,
    model: {},
    stats: {},
    awaitingFirstReport: fleet.id === "cls550",
  }];
  for (const v of list) {
    const stats = v.stats || {};
    const loc = stats.location || {};
    const mil = stats.mil || {};
    const modelObj = v.model || {};
    const make = modelObj.make || "";
    const name = modelObj.name || "";
    const year = modelObj.year || "";
    const displayName = [year, make, name].filter(Boolean).join(" ") || v.nickName || fleet.displayName;
    const awaiting = !!v.awaitingFirstReport;
    const milStatus = awaiting
      ? '<span class="badge warn">Awaiting report</span>'
      : (mil.milOn ? '<span class="badge bad">MIL ON</span>' : '<span class="badge ok">MIL OK</span>');
    const running = awaiting
      ? ""
      : (stats.isRunning ? '<span class="badge ok">Running</span>' : '<span class="badge warn">Parked</span>');
    const fuel = stats.fuelLevel != null ? `${fmtNum(stats.fuelLevel, 1)}%` : "—";
    const odo = stats.odometer != null ? `${fmtNum(stats.odometer, 0)} mi` : "—";
    const speed = stats.speed != null ? `${fmtNum(stats.speed, 1)} mph` : "—";
    const heading = loc.heading != null ? `${fmtNum(loc.heading, 0)}°` : "—";
    const lastSeen = awaiting ? "Waiting for the first report from this vehicle" : fmtDate(stats.lastUpdated);
    const lat = loc.lat ?? loc.latitude;
    const lon = loc.lon ?? loc.longitude;
    const mapUrl = lat && lon ? `https://www.google.com/maps/search/?api=1&query=${lat},${lon}` : "";

    const dtcList = mil.qualifiedDtcList || [];
    const dtcHtml = dtcList.length
      ? `<div class="sub dtc-row">DTCs: ${dtcList.map((d) => `<span class="badge bad">${d}</span>`).join(" ")}</div>`
      : "";

    const el = document.createElement("div");
    el.className = "vehicle-card";
    const photoWrap = document.createElement("div");
    photoWrap.className = "vehicle-card-photo";
    photoWrap.appendChild(vehiclePhoto(fleet, v));
    el.appendChild(photoWrap);
    const rest = document.createElement("div");
    rest.innerHTML = `
      <div class="vehicle-card-header">
        <div class="vehicle-card-info">
          <div class="vehicle-name">${displayName}</div>
          <div class="vehicle-badges">${milStatus}${running}</div>
          <div class="vehicle-vin">VIN: ${v.vin || fleet.vin || "—"}</div>
          ${dtcHtml}
        </div>
      </div>
      <div class="vehicle-card-stats">
        <div class="vehicle-stat">
          <div class="vehicle-stat-label">Odometer</div>
          <div class="vehicle-stat-value">${odo}</div>
        </div>
        <div class="vehicle-stat">
          <div class="vehicle-stat-label">Fuel</div>
          <div class="vehicle-stat-value">${fuel}</div>
        </div>
        <div class="vehicle-stat">
          <div class="vehicle-stat-label">Speed</div>
          <div class="vehicle-stat-value">${speed}</div>
        </div>
        <div class="vehicle-stat">
          <div class="vehicle-stat-label">Heading</div>
          <div class="vehicle-stat-value">${heading}</div>
        </div>
      </div>
      <div class="vehicle-card-footer">
        <span class="sub">Last update: ${lastSeen}</span>
        ${mapUrl ? `<a href="${mapUrl}" target="_blank" rel="noopener" style="font-size:0.82rem;">View on map →</a>` : ""}
      </div>
    `;
    while (rest.firstChild) el.appendChild(rest.firstChild);
    root.appendChild(el);
  }
}

function destroyCharts() {
  if (typeof Chart === "undefined") return;
  document.querySelectorAll("canvas").forEach((canvas) => {
    const chart = Chart.getChart(canvas);
    if (chart) chart.destroy();
  });
}

function lineChart(canvasId, labels, datasets) {
  const ctx = document.getElementById(canvasId);
  if (!ctx) return;
  new Chart(ctx, {
    type: "line",
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { color: "#e6edf3" } } },
      scales: {
        x: { ticks: { color: "#8b949e" }, grid: { color: "#30363d" } },
        y: { ticks: { color: "#8b949e" }, grid: { color: "#30363d" } },
      },
    },
  });
}

function barChart(canvasId, labels, data, label, color) {
  const ctx = document.getElementById(canvasId);
  if (!ctx) return;
  new Chart(ctx, {
    type: "bar",
    data: { labels, datasets: [{ label, data, backgroundColor: color + "70", borderColor: color, borderWidth: 1, borderRadius: 3 }] },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { labels: { color: "#e6edf3" } } },
      scales: {
        x: { ticks: { color: "#8b949e" }, grid: { color: "#30363d" } },
        y: { ticks: { color: "#8b949e" }, grid: { color: "#30363d" }, beginAtZero: true },
      },
    },
  });
}

function renderCharts(stats) {
  const daily = stats.daily || [];
  const section = document.getElementById("charts-section");
  destroyCharts();
  if (!daily.length) {
    section.style.display = "none";
    return;
  }
  section.style.display = "";
  const labels = daily.map((d) => d.date);
  lineChart("milesChart", labels, [{
    label: "Miles", data: daily.map((d) => d.miles), borderColor: "#58a6ff", backgroundColor: "rgba(88,166,255,0.2)", tension: 0.3, fill: true,
  }]);
  lineChart("tripsChart", labels, [{
    label: "Trips", data: daily.map((d) => d.trips), borderColor: "#3fb950", backgroundColor: "rgba(63,185,80,0.2)", tension: 0.3, fill: true,
  }]);
  lineChart("fuelChart", labels, [{
    label: "Fuel (gal)", data: daily.map((d) => d.fuel), borderColor: "#d29922", backgroundColor: "rgba(210,153,34,0.2)", tension: 0.3, fill: true,
  }]);
  lineChart("behaviorChart", labels, [
    { label: "Hard brakes", data: daily.map((d) => d.hard_brakes), borderColor: "#f85149", backgroundColor: "rgba(248,81,73,0.2)", tension: 0.3 },
    { label: "Hard accels", data: daily.map((d) => d.hard_accels), borderColor: "#bc8cff", backgroundColor: "rgba(188,140,255,0.2)", tension: 0.3 },
  ]);

  // Cumulative miles
  let cum = 0;
  lineChart("cumMilesChart", labels, [{
    label: "Cumulative miles",
    data: daily.map((d) => { cum += d.miles; return Math.round(cum * 10) / 10; }),
    borderColor: "#58a6ff", backgroundColor: "rgba(88,166,255,0.12)", tension: 0.2, fill: true,
  }]);

  // Avg speed
  lineChart("avgSpeedChart", labels, [{
    label: "Avg mph",
    data: daily.map((d) => d.avg_mph ?? null),
    borderColor: "#3fb950", backgroundColor: "rgba(63,185,80,0.15)", tension: 0.3, fill: true, spanGaps: false,
  }]);

  // MPG
  lineChart("mpgChart", labels, [{
    label: "MPG",
    data: daily.map((d) => d.fuel > 0 ? Math.round(d.miles / d.fuel * 10) / 10 : null),
    borderColor: "#d29922", backgroundColor: "rgba(210,153,34,0.15)", tension: 0.3, fill: true, spanGaps: false,
  }]);

  // Idle %
  lineChart("idlePctChart", labels, [{
    label: "Idle %",
    data: daily.map((d) => d.duration_min > 0 ? Math.round(d.idle_min / d.duration_min * 100 * 10) / 10 : null),
    borderColor: "#bc8cff", backgroundColor: "rgba(188,140,255,0.15)", tension: 0.3, fill: true, spanGaps: false,
  }]);
}

function renderPatterns(trips) {
  const section = document.getElementById("patterns-section");
  if (!section) return;
  if (!trips.length) {
    section.style.display = "none";
    return;
  }
  section.style.display = "";

  const DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const dowTrips = new Array(7).fill(0);
  const hodTrips = new Array(24).fill(0);
  const monthlyMiles = new Map();

  // Trip distance buckets (miles): 0-2, 2-5, 5-10, 10-20, 20-50, 50+
  const distBuckets = [0, 0, 0, 0, 0, 0];
  const distLabels = ["0–2 mi", "2–5 mi", "5–10 mi", "10–20 mi", "20–50 mi", "50+ mi"];

  for (const t of trips) {
    const start = t.startTime;
    if (start) {
      const d = new Date(start);
      dowTrips[d.getDay()]++;
      hodTrips[d.getHours()]++;
      const ym = start.slice(0, 7);
      monthlyMiles.set(ym, (monthlyMiles.get(ym) || 0) + (t.distance || 0));
    }
    const mi = t.distance || 0;
    if (mi < 2) distBuckets[0]++;
    else if (mi < 5) distBuckets[1]++;
    else if (mi < 10) distBuckets[2]++;
    else if (mi < 20) distBuckets[3]++;
    else if (mi < 50) distBuckets[4]++;
    else distBuckets[5]++;
  }

  barChart("dowChart", DOW, dowTrips, "Trips by day of week", "#58a6ff");
  barChart("hodChart", Array.from({ length: 24 }, (_, i) => `${i}:00`), hodTrips, "Trips by hour of day", "#3fb950");

  const months = [...monthlyMiles.keys()].sort();
  barChart("monthlyMilesChart", months, months.map((m) => Math.round(monthlyMiles.get(m))), "Miles by month", "#d29922");
  barChart("tripDistChart", distLabels, distBuckets, "Trip distance distribution", "#bc8cff");
}

function renderDaily(stats) {
  const section = document.getElementById("daily-section");
  clearSection(section);
  const rows = [...(stats.daily || [])].reverse();
  if (!rows.length) {
    section.style.display = "none";
    return;
  }
  const tbody = section.querySelector("tbody");
  for (const d of rows) {
    const tr = document.createElement("tr");
    tr.dataset.date = d.date;
    tr.innerHTML = `
      <td>${d.date}</td>
      <td>${fmtNum(d.trips, 0)}</td>
      <td>${fmtNum(d.miles)} mi</td>
      <td>${fmtNum(d.duration_min, 0)} min</td>
      <td>${fmtNum(d.fuel, 2)} gal</td>
      <td>${d.avg_mph != null ? fmtNum(d.avg_mph, 1) : "—"}</td>
      <td>${fmtNum(d.max_mph, 0)}</td>
      <td>${d.idle_min != null ? fmtNum(d.idle_min, 1) + " min" : "—"}</td>
      <td>${fmtNum(d.hard_brakes, 0)}</td>
      <td>${fmtNum(d.hard_accels, 0)}</td>
    `;
    tbody.appendChild(tr);
  }
  attachDateFilters(section);
}

function renderHistory(history) {
  const section = document.getElementById("history-section");
  clearSection(section);
  if (!history.length) {
    section.style.display = "none";
    return;
  }
  const tbody = section.querySelector("tbody");
  for (const h of history) {
    const name = h.nickName || [h.year, h.make, h.model].filter(Boolean).join(" ") || h.imei;
    const mil = h.milOn === true ? '<span class="badge bad">ON</span>' :
                h.milOn === false ? '<span class="badge ok">OK</span>' : "—";
    const loc = h.lat && h.lon
      ? `<a href="https://www.google.com/maps/search/?api=1&query=${h.lat},${h.lon}" target="_blank" rel="noopener">map</a>`
      : "—";
    const tr = document.createElement("tr");
    tr.dataset.date = h.date;
    tr.innerHTML = `
      <td>${h.date}</td>
      <td>${name}</td>
      <td>${h.odometer != null ? fmtNum(h.odometer, 0) + " mi" : "—"}</td>
      <td>${h.fuelLevel != null ? fmtNum(h.fuelLevel, 0) + "%" : "—"}</td>
      <td>${h.battery ?? "—"}</td>
      <td>${mil}</td>
      <td>${fmtDate(h.lastUpdated)}</td>
      <td>${loc}</td>
    `;
    tbody.appendChild(tr);
  }
  attachDateFilters(section);
}

function renderTrips(trips) {
  const section = document.getElementById("trips-section");
  clearSection(section);
  if (!trips.length) {
    section.style.display = "none";
    return;
  }
  const tbody = section.querySelector("tbody");
  for (const t of trips) {
    const start = t.startTime || t.start_ts;
    const end = t.endTime || t.end_ts;
    const dur = start && end ? Math.round((new Date(end) - new Date(start)) / 60000) : null;
    const dist = t.distance ?? t.totalDistance;
    const top = t.maxSpeed ?? t.topSpeed;
    const avg = t.averageSpeed;
    const idle = t.totalIdleDuration != null ? Math.round(t.totalIdleDuration / 60) : null;
    const startOdo = t.startOdometer;
    const endOdo = t.endOdometer;
    const odoStr = startOdo != null && endOdo != null
      ? `${fmtNum(startOdo, 0)}→${fmtNum(endOdo, 0)}`
      : startOdo != null ? fmtNum(startOdo, 0) : "—";
    const hasRoute = t.gps?.coordinates?.length >= 2;
    const txId = t.transactionId || "";

    const dateStr = start ? new Date(start).toISOString().slice(0, 10) : "";
    const tr = document.createElement("tr");
    tr.dataset.txid = txId;
    tr.dataset.date = dateStr;
    if (hasRoute) tr.classList.add("has-route");
    tr.innerHTML = `
      <td>${fmtDate(start)}</td>
      <td>${fmtDate(end)}</td>
      <td>${dist != null ? fmtNum(dist) + " mi" : "—"}</td>
      <td>${dur != null ? dur + " min" : "—"}</td>
      <td>${avg != null ? fmtNum(avg, 1) : "—"}</td>
      <td>${top != null ? fmtNum(top, 0) : "—"}</td>
      <td>${idle != null ? idle + " min" : "—"}</td>
      <td>${t.fuelConsumed != null ? fmtNum(t.fuelConsumed, 2) + " gal" : "—"}</td>
      <td>${t.hardBrakingCount ?? 0}</td>
      <td>${t.hardAccelerationCount ?? 0}</td>
      <td>${odoStr}</td>
    `;

    if (hasRoute && txId) {
      tr.addEventListener("click", () => {
        const poly = _routeLayerMap.get(txId);
        focusTrip(txId, poly, tr);
        document.getElementById("trip-map")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
    }

    tbody.appendChild(tr);
  }
  attachDateFilters(section);
}

function emptyVehicleBundle(fleet) {
  return {
    vehicles: { vehicles: [{ vin: fleet.vin, nickName: fleet.shortName, model: {}, stats: {}, awaitingFirstReport: fleet.id === "cls550" }] },
    trips: { trips: [] },
    stats: { totals: { trips_all: 0 }, daily: [], updated_at: null },
    history: { history: [] },
  };
}

async function loadBundle(fleet, key) {
  const suffix = key ? ".json.enc" : ".json";
  const read = (name) => key
    ? fetchEncrypted(`data/${name}${suffix}`, key)
    : fetchJson(`data/${name}${suffix}`);
  try {
    const [vehicles, trips, stats, history] = await Promise.all([
      read(fleet.files.vehicles),
      read(fleet.files.trips),
      read(fleet.files.stats),
      read(fleet.files.history).catch(() => ({ history: [] })),
    ]);
    return { vehicles, trips, stats, history };
  } catch (err) {
    if (fleet.id === "cls550") {
      console.warn("CLS 550 data not available yet:", err);
      return emptyVehicleBundle(fleet);
    }
    throw err;
  }
}

function setActiveTab(vehicleId) {
  document.querySelectorAll(".vehicle-tab").forEach((btn) => {
    const on = btn.dataset.vehicle === vehicleId;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  });
}

function renderActiveVehicle() {
  if (!_store) return;
  const fleet = FLEET[_activeVehicle] || FLEET[DEFAULT_VEHICLE];
  const bundle = _store[fleet.id] || emptyVehicleBundle(fleet);
  document.getElementById("page-title").textContent = "Adam's Bouncie";
  document.getElementById("vehicle-subtitle").textContent = fleet.displayName;
  document.title = `${fleet.shortName} · Adam's Bouncie`;
  document.getElementById("updated").textContent = `Last updated: ${fmtDate(bundle.stats.updated_at || _store.updated_at)}`;
  setActiveTab(fleet.id);
  renderSummary(bundle.stats || {});
  renderVehicles(bundle.vehicles.vehicles || [], fleet);
  initMap(bundle.trips.trips || [], bundle.vehicles.vehicles || []);
  renderCharts(bundle.stats || {});
  renderPatterns(bundle.trips.trips || []);
  renderDaily(bundle.stats || {});
  renderHistory(bundle.history.history || []);
  renderTrips(bundle.trips.trips || []);
}

function bindVehicleSwitcher() {
  document.querySelectorAll(".vehicle-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.vehicle;
      if (!FLEET[next] || next === _activeVehicle) return;
      _activeVehicle = next;
      writeVehicleQuery(next);
      renderActiveVehicle();
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
  });
  window.addEventListener("popstate", () => {
    const next = selectedVehicleId();
    if (next !== _activeVehicle) {
      _activeVehicle = next;
      renderActiveVehicle();
    }
  });
}

async function renderDashboard(key) {
  const [accord, cls550] = await Promise.all([
    loadBundle(FLEET.accord, key),
    loadBundle(FLEET.cls550, key),
  ]);
  _store = {
    accord,
    cls550,
    updated_at: cls550.stats.updated_at || accord.stats.updated_at,
  };
  _activeVehicle = selectedVehicleId();
  bindVehicleSwitcher();
  renderActiveVehicle();
}

// ── Auth gate ────────────────────────────────────────────────────────────────
(async () => {
  const gate = document.getElementById("auth-gate");
  const input = document.getElementById("auth-input");
  const btn = document.getElementById("auth-btn");
  const errEl = document.getElementById("auth-error");
  const authUpdated = document.getElementById("auth-updated");

  let meta;
  try {
    meta = await fetchJson("data/last_updated.json");
    authUpdated.textContent = `Last updated: ${fmtDate(meta.updated_at)}`;
  } catch {
    authUpdated.textContent = "";
    meta = {};
  }

  if (!meta.encrypted) {
    gate.classList.add("hidden");
    try {
      await renderDashboard(null);
    } catch (err) {
      document.getElementById("updated").textContent =
        "No data yet. Run the GitHub Action once to populate data/*.json.";
      console.error(err);
    }
    return;
  }

  const saltB64 = meta.salt;
  if (!saltB64) {
    errEl.textContent = "Encrypted files not ready — run the Update Bouncie data workflow first.";
    errEl.style.display = "block";
    gate.style.display = "flex";
    return;
  }

  const cached = sessionStorage.getItem("bp");
  if (cached) {
    try {
      const key = await tryUnlock(cached, saltB64);
      gate.remove();
      await renderDashboard(key);
      return;
    } catch {
      sessionStorage.removeItem("bp");
    }
  }

  async function attemptUnlock() {
    const pw = input.value;
    if (!pw) return;
    btn.disabled = true;
    btn.textContent = "Unlocking…";
    errEl.style.display = "none";
    try {
      const key = await tryUnlock(pw, saltB64);
      sessionStorage.setItem("bp", pw);
      gate.remove();
      await renderDashboard(key);
    } catch (err) {
      console.error("Unlock error:", err);
      errEl.textContent = err?.message?.includes("404")
        ? "Could not load encrypted data — run the Update workflow first."
        : "Wrong password — try again";
      errEl.style.display = "block";
      input.value = "";
      input.focus();
    } finally {
      btn.disabled = false;
      btn.textContent = "Unlock";
    }
  }

  btn.addEventListener("click", attemptUnlock);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") attemptUnlock(); });
  input.focus();
})();
