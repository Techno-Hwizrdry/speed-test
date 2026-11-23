// Draws the chart from the JSON block inside #panel. Runs on first load and
// after every htmx swap of the panel.
let chart = null;

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function band(label, data, color, fill) {
  return {
    label,
    data,
    borderWidth: 0,
    pointRadius: 0,
    backgroundColor: color + "33",
    fill,
    spanGaps: false,
    tension: 0.2,
  };
}

function drawChart() {
  const el = document.getElementById("chart-data");
  // No id on the canvas: htmx copies the old element's attributes onto a new
  // element with the same id while it settles, which would hand the new canvas
  // the old chart's pixel size and let it grow wider than the page.
  const canvas = document.querySelector("#panel .chart-wrap canvas");
  if (!el || !canvas) return;
  const s = JSON.parse(el.textContent);
  const down = cssVar("--down"),
    up = cssVar("--up");
  const line = (label, data, color, extra = {}) => ({
    label,
    data,
    borderColor: color,
    backgroundColor: color,
    borderWidth: 2,
    pointRadius: s.rollup ? 3 : 2,
    pointHoverRadius: 4,
    spanGaps: false,
    tension: 0.2,
    ...extra,
  });

  const datasets = [];
  if (s.rollup) {
    // min/max bands; each max dataset fills down to the min dataset before it
    datasets.push(band("Download min", s.down_min, down, false));
    datasets.push(band("Download max", s.down_max, down, "-1"));
    datasets.push(band("Upload min", s.up_min, up, false));
    datasets.push(band("Upload max", s.up_max, up, "-1"));
  }
  datasets.push(line("Download", s.down_avg, down));
  datasets.push(line("Upload", s.up_avg, up));
  if (s.prev_down_avg) {
    datasets.push(
      line("Download, " + s.prev_title, s.prev_down_avg, down, {
        borderDash: [5, 4],
        borderWidth: 1.5,
        pointRadius: 0,
      }),
    );
    datasets.push(
      line("Upload, " + s.prev_title, s.prev_up_avg, up, {
        borderDash: [5, 4],
        borderWidth: 1.5,
        pointRadius: 0,
      }),
    );
  }

  if (chart) chart.destroy();
  const muted = cssVar("--muted"),
    grid = cssVar("--grid");
  chart = new Chart(canvas, {
    type: "line",
    data: { labels: s.labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: "index", intersect: false },
      scales: {
        x: {
          ticks: { color: muted, autoSkip: true, maxTicksLimit: 12, maxRotation: 0 },
          grid: { color: grid },
        },
        y: {
          beginAtZero: true,
          title: { display: true, text: "Mbps", color: muted },
          ticks: { color: muted },
          grid: { color: grid },
        },
      },
      plugins: {
        legend: { labels: { color: muted, filter: (i) => !/ (min|max)$/.test(i.text) } },
        tooltip: {
          callbacks: { label: (c) => (c.raw == null ? null : `${c.dataset.label}: ${c.raw} Mbps`) },
        },
      },
    },
  });
}

document.addEventListener("DOMContentLoaded", drawChart);
// Let go of the old chart (and its resize observer) before htmx replaces the panel.
document.addEventListener("htmx:beforeSwap", (e) => {
  if (chart && e.detail.target.id === "panel") {
    chart.destroy();
    chart = null;
  }
});
// Redraw once the new panel itself has settled. Drawing on another element's
// settle (e.g. #runs after "Run test now") can land before the panel's settle,
// which resets the canvas width/height/style and wipes the chart.
document.addEventListener("htmx:afterSettle", (e) => {
  if (e.target.id === "panel") drawChart();
});

// Column header help: one shared #tip, shown for a .help button on hover, focus
// or tap. It is position: fixed so the table's scrolling wrapper can't clip it.
const tip = document.getElementById("tip");
let tipFor = null;

function showTip(btn) {
  tipFor = btn;
  tip.textContent = btn.dataset.tip;
  tip.hidden = false;
  btn.setAttribute("aria-describedby", "tip");
  const b = btn.getBoundingClientRect();
  const t = tip.getBoundingClientRect();
  const left = Math.min(
    Math.max(8, b.left + b.width / 2 - t.width / 2),
    window.innerWidth - t.width - 8,
  );
  // Below the button, or above it when there's no room below.
  const below = b.bottom + 6;
  const top = below + t.height > window.innerHeight - 8 ? b.top - t.height - 6 : below;
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
}

function hideTip() {
  if (!tipFor) return;
  tipFor.removeAttribute("aria-describedby");
  tipFor = null;
  tip.hidden = true;
}

document.addEventListener("pointerover", (e) => {
  const btn = e.target.closest?.(".help");
  if (btn) showTip(btn);
});
document.addEventListener("pointerout", (e) => {
  const btn = e.target.closest?.(".help");
  if (btn && btn !== document.activeElement) hideTip();
});
document.addEventListener("focusin", (e) => {
  if (e.target.matches(".help")) showTip(e.target);
});
document.addEventListener("focusout", (e) => {
  if (e.target.matches(".help")) hideTip();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") hideTip();
});
// The header moves on scroll and goes away on a swap, so don't leave the tip behind.
window.addEventListener("scroll", hideTip, true);
document.addEventListener("htmx:beforeSwap", hideTip);
