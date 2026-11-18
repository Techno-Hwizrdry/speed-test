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
