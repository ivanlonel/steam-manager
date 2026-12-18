// Draws the Chart page's figures with Chart.js, and shows the form's fields the kind uses. Its
// preset menu saves the chart drawn, the fields as the address asked for it.
import { presetMenu } from "./presets.js";

const config = JSON.parse(document.getElementById("chart-config").textContent);
const kind = document.getElementById("kind");
const measure = document.getElementById("measure");

// Hidden fields are disabled too, and Y while rows are counted, so the address holds only what
// the chart uses.
function showFields() {
  for (const field of document.querySelectorAll("[data-kinds]")) {
    const used = field.dataset.kinds.split(" ").includes(kind.value);
    field.hidden = !used;
    for (const control of field.querySelectorAll("select")) {
      control.disabled = !used;
    }
  }
  if (kind.value !== "scatter" && measure.value === "count") {
    document.getElementById("y").disabled = true;
  }
}

kind.addEventListener("change", showFields);
measure.addEventListener("change", showFields);
showFields();

// A field changed since the page came isn't drawn yet.
let edited = false;
document.getElementById("query").addEventListener("input", () => {
  edited = true;
});
presetMenu({
  current: () => config.fields,
  pending: () => (edited ? "apply the chart first" : null),
});

// One series: one hue, no legend; text in the page's colour, grid lines like its borders.
function draw(canvas) {
  const style = getComputedStyle(canvas);
  const series = style.getPropertyValue("--series").trim();
  Chart.defaults.color = style.color;
  Chart.defaults.borderColor = "#8884";
  const scatter = config.kind === "scatter";
  const line = config.kind === "line";
  const histogram = config.kind === "histogram";
  const marks = { backgroundColor: series, borderColor: series };
  let dataset;
  if (scatter) {
    dataset = { ...marks, data: config.points, pointRadius: 4, pointHoverRadius: 6 };
  } else if (line) {
    dataset = { ...marks, data: config.values, borderWidth: 2, pointRadius: 0, pointHitRadius: 8 };
  } else {
    // Rounded at the data end; a histogram's bins touch but for a 2 px gap.
    dataset = { ...marks, data: config.values, borderRadius: 4 };
    if (histogram) {
      Object.assign(dataset, {
        barPercentage: 1,
        categoryPercentage: 1,
        borderColor: "transparent",
        borderWidth: { left: 1, right: 1 },
      });
    }
  }
  const point = (index) => config.points[index];
  new Chart(canvas, {
    type: scatter ? "scatter" : line ? "line" : "bar",
    data: scatter ? { datasets: [dataset] } : { labels: config.labels, datasets: [dataset] },
    options: {
      animation: false,
      maintainAspectRatio: false,
      interaction: line ? { mode: "index", intersect: false } : undefined,
      scales: {
        x: { title: { display: true, text: config.x }, grid: { display: scatter } },
        y: { title: { display: true, text: config.y }, beginAtZero: !scatter },
      },
      plugins: {
        legend: { display: false },
        tooltip: scatter
          ? {
              callbacks: {
                label: (item) => {
                  const { x, y, name, appid } = point(item.dataIndex);
                  return `${name ?? appid ?? ""}: ${x}, ${y}`;
                },
              },
            }
          : {},
      },
      onClick: (_event, elements) => {
        const clicked = scatter && elements.length ? point(elements[0].index) : null;
        if (clicked?.appid != null && config.app) {
          window.location.href = `${config.app}/${clicked.appid}`;
        }
      },
    },
  });
}

const canvas = document.getElementById("chart");
if (canvas) {
  draw(canvas);
}
