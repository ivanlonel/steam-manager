// The grid of a table or a report. The server pages, filters and orders the rows; the filter and
// the ORDER BY are the boxes' SQL. A header click asks the server to move its column to the front
// of the ORDER BY, and a header filter asks it for its SQL, joined to the filter's by AND; either
// then applies the boxes. The Columns list shows, hides and orders the columns, kept in the
// profile, or with a preset open, in the address until the preset is saved. Organize gives the
// ticked rows' apps, or those of every row the filter keeps, a tracking status or a custom list;
// Sync asks every source about them again, and Steam changes them on the account's lists there,
// both on the Sync page.
import { markChanged, presetMenu } from "./presets.js";
import { getJSON, reason, sendAsking, sendJSON } from "./request.js";

const config = JSON.parse(document.getElementById("grid-config").textContent);
const form = document.getElementById("query");
const whereBox = document.getElementById("where");
const orderBox = document.getElementById("order");
const sizeBox = document.getElementById("size");
const error = document.getElementById("error");
const message = document.getElementById("message");
const chooser = document.getElementById("columns");
const organizer = document.getElementById("organizing");
const syncer = document.getElementById("syncing");
const writer = document.getElementById("writing");
let applying = false; // header filters are on their way into the filter box, then the page
let refocus = null; // the Up or Down button a move came from, to focus in the new list
let saving = Promise.resolve(); // the column choices, saved one after another
// The columns a page holds: the shown ones, kept up to date by keepColumns. The first page is
// asked for before the table exists, so this starts from the server's list.
let fields = config.columns.filter((column) => column.shown).map((column) => column.name);

// The error and the message stay in the page, empty when there is nothing to say, so that a
// screen reader reads what fills them.
function showError(text) {
  error.textContent = text;
}

function showMessage(text) {
  message.textContent = text;
}

// Enter applies the boxes, as in a one-line box; Shift+Enter starts a new line of the filter.
form.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    form.requestSubmit();
  }
});

async function moveToFront(column) {
  try {
    const body = await getJSON(config.reorder, { order: orderBox.value, column });
    orderBox.value = body.order;
    form.requestSubmit();
  } catch (failure) {
    showError(failure.message);
  }
}

// Turn the header filters just set into SQL in the filter box, one after another, and apply it.
async function addFilters(filters) {
  let where = whereBox.value;
  for (const filter of filters) {
    const value = String(filter.value);
    ({ where } = await getJSON(config.filter, { where, column: filter.field, value }));
  }
  whereBox.value = where;
  form.requestSubmit();
}

async function rows(url, _options, params) {
  // Tabulator sends every header filter set; the first call applies them, and the page reloads.
  if (params.filter?.length) {
    if (!applying) {
      applying = true;
      try {
        await addFilters(params.filter);
      } catch (failure) {
        applying = false;
        showError(failure.message);
      }
    }
    return { last_page: 1, last_row: 0, data: [] };
  }
  // Only the shown columns, each in a parameter of its own, and the appid ticks need; none when
  // that is every column, which keeps a very wide grid's address short enough for the server.
  const query = new URLSearchParams({
    where: config.where,
    order: config.order,
    page: params.page,
    size: params.size === true ? 0 : params.size,
  });
  const asked = config.organize && !fields.includes("appid") ? [...fields, "appid"] : fields;
  if (asked.length < config.columns.length) {
    for (const field of asked) query.append("columns", field);
  }
  try {
    const body = await getJSON(url, query);
    showError("");
    return body;
  } catch (failure) {
    showError(failure.message);
    return { last_page: 1, last_row: 0, data: [] };
  }
}

// The rows the pager shows. Tabulator's own counter adds All's true to the first row's number.
function countRows(size, row, _page, total) {
  if (!total) {
    return "Showing 0 rows";
  }
  if (size === true) {
    return `Showing all ${total} rows`;
  }
  return `Showing ${row}-${Math.min(row + size - 1, total)} of ${total} rows`;
}

// Each kind's header filter: text and numbers are typed, a flag's yes or no or a list's name
// chosen.
function headerFilter(column) {
  switch (column.kind) {
    case "flag":
      return { headerFilter: "list", headerFilterParams: { values: ["yes", "no"] } };
    case "list":
      return {
        headerFilter: "list",
        headerFilterParams: {
          valuesLookup: () =>
            getJSON(`${config.values}/${encodeURIComponent(column.name)}`).then(
              (body) => body.values,
              (failure) => {
                showError(failure.message);
                return [];
              },
            ),
          autocomplete: true,
          listOnEmpty: true,
        },
      };
    case "number":
      return { headerFilter: "input", headerFilterPlaceholder: ">= 1000" };
    default:
      return { headerFilter: "input", headerFilterPlaceholder: "contains" };
  }
}

// An appid opens its app's page, 0 included; an empty one stays empty.
function appLink(cell) {
  const value = cell.getValue();
  if (value === null || value === undefined) {
    return "";
  }
  const link = document.createElement("a");
  link.href = `${config.app}/${encodeURIComponent(value)}`;
  link.textContent = String(value);
  return link;
}

// Rows are ticked in a column of their own when they name apps; see tickRows for how.
const ticks = config.organize
  ? {
      selectableRows: true,
      selectableRowsRangeMode: "click",
      rowHeader: {
        formatter: "rowSelection",
        titleFormatter: "rowSelection",
        headerSort: false,
        resizable: false,
        hozAlign: "center",
        width: 40,
      },
    }
  : {};

const table = new Tabulator("#grid", {
  nestedFieldSeparator: false, // a column such as vr_support.vrhmd is one name
  layout: "fitDataStretch",
  height: "calc(100vh - 15rem)",
  placeholder: "No rows match.",
  pagination: true,
  paginationMode: "remote",
  paginationSize: config.size || true, // 0 is All, which Tabulator calls true
  paginationSizeSelector: [...config.page_sizes, true],
  paginationCounter: countRows,
  ajaxURL: config.rows,
  ajaxRequestFunc: rows,
  filterMode: "remote", // the header filters become SQL in the box; Tabulator filters nothing
  movableColumns: true,
  ...ticks,
  columns: config.columns.map((column) => ({
    title: column.name,
    field: column.name,
    visible: column.shown,
    titleFormatter: "plaintext",
    headerSort: false,
    headerClick: () => moveToFront(column.name),
    hozAlign: column.kind === "number" ? "right" : "left",
    ...(column.name.endsWith("appid") ? { formatter: appLink } : {}),
    ...headerFilter(column),
    headerFilterLiveFilter: false, // a typed filter applies on Enter, or on leaving its box
  })),
});

// The data columns, in order, leaving out the tick column, which has no field.
function dataColumns() {
  return table.getColumns().filter((column) => column.getField());
}

// A tick adds its row to the others, and Shift+tick does the same to every row from the last box
// clicked, ticking or unticking them as the box goes. Tabulator's click mode would keep the
// clicked row alone; stopping the click here keeps its handlers out, and its change handler then
// ticks the box's own row. A click elsewhere on a row ticks nothing.
let anchor = null;
function tickRows(event) {
  if (!event.target.closest(".tabulator-row")) {
    return;
  }
  event.stopPropagation();
  const box = event.target;
  if (!box.matches('input[type="checkbox"]')) {
    return;
  }
  const rows = table.getRows("active");
  const row = rows.find((each) => each.getElement().contains(box));
  const from = rows.indexOf(anchor);
  if (event.shiftKey && from >= 0) {
    const to = rows.indexOf(row);
    const range = rows.slice(Math.min(from, to), Math.max(from, to) + 1);
    const others = range.filter((each) => each !== row);
    if (box.checked) {
      table.selectRow(others);
    } else {
      table.deselectRow(others);
    }
  }
  anchor = row;
}

if (config.organize) {
  document.getElementById("grid").addEventListener("click", tickRows, true);
}

function shownFields() {
  return dataColumns()
    .filter((column) => column.isVisible())
    .map((column) => column.getField());
}

// What the grid shows, as a file: its applied filter and order, and the visible columns in order.
async function download(format) {
  const params = new URLSearchParams({ format, where: config.where, order: config.order });
  for (const field of shownFields()) params.append("columns", field);
  showError("");
  showMessage("Preparing the download…");
  try {
    const response = await fetch(`${config.download}?${params}`);
    if (!response.ok) {
      throw new Error(await reason(response));
    }
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await response.blob());
    link.download = `${config.name}.${format}`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
    showMessage("");
  } catch (failure) {
    showMessage("");
    showError(failure.message);
  }
}

for (const button of document.querySelectorAll("#download button")) {
  button.addEventListener("click", () => {
    button.closest("details").open = false;
    download(button.dataset.format);
  });
}

// With a preset open, the columns go in the address and with the next Apply, and the preset is
// changed until it is saved.
function columnsInAddress(columns) {
  for (const box of form.querySelectorAll('input[name="columns"]')) box.remove();
  const address = new URL(window.location.href);
  address.searchParams.delete("columns");
  for (const column of columns) {
    const box = document.createElement("input");
    box.type = "hidden";
    box.name = "columns";
    box.value = column;
    form.append(box);
    address.searchParams.append("columns", column);
  }
  window.history.replaceState(null, "", address);
  markChanged();
}

// Keep the columns shown, in their order, in the profile; the next load shows them, so any the
// address asks for go from it. Each choice is saved after the one before, so the last one made
// is the one kept.
function keepColumns() {
  const columns = shownFields();
  fields = columns;
  if (config.preset !== null) {
    columnsInAddress(columns);
    return;
  }
  saving = saving.then(async () => {
    try {
      await sendJSON("PUT", config.keep, { columns });
      const address = new URL(window.location.href);
      address.searchParams.delete("columns");
      window.history.replaceState(null, "", address);
    } catch (failure) {
      showError(`the columns weren't kept: ${failure.message}`);
    }
  });
}

// Moving a column fires Tabulator's columnMoved, which lists the columns again and keeps them.
function moveButton(field, label, move) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.disabled = !move;
  button.addEventListener("click", () => {
    refocus = { field, label };
    move();
  });
  return button;
}

// The Columns list: a box to show or hide each column, and buttons to move it.
function listColumns() {
  const columns = dataColumns();
  chooser.replaceChildren(
    ...columns.map((column, index) => {
      const field = column.getField();
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = column.isVisible();
      box.addEventListener("change", () => {
        if (box.checked) {
          column.show();
        } else {
          column.hide();
        }
        keepColumns();
        if (box.checked) {
          const ticked = table.getSelectedData().length;
          table.setPage(table.getPage()); // the page holds no values for a column it didn't show
          if (ticked) {
            showMessage(`Showing ${field} read the page again: the ticks are cleared.`);
          }
        }
      });
      const label = document.createElement("label");
      label.append(box, " ", field);
      const before = columns[index - 1]?.getField();
      const after = columns[index + 1]?.getField();
      const item = document.createElement("li");
      item.dataset.field = field;
      item.append(
        label,
        moveButton(field, "Up", before && (() => table.moveColumn(field, before, false))),
        moveButton(field, "Down", after && (() => table.moveColumn(field, after, true))),
      );
      return item;
    }),
  );
  if (refocus) {
    const { field, label } = refocus;
    const item = [...chooser.children].find((each) => each.dataset.field === field);
    const buttons = [...item.querySelectorAll("button")];
    const same = buttons.find((button) => button.textContent === label && !button.disabled);
    (same ?? item.querySelector("input")).focus();
    refocus = null;
  }
}

table.on("tableBuilt", listColumns);
presetMenu({
  current: () => ({ where: config.where, order: config.order, columns: shownFields() }),
  pending: () =>
    whereBox.value !== whereBox.defaultValue || orderBox.value !== orderBox.defaultValue
      ? "apply the filter first"
      : null,
});
table.on("columnMoved", () => {
  listColumns();
  keepColumns();
});
// The page size goes with the next Apply, so the address keeps it.
table.on("pageSizeChanged", (size) => {
  sizeBox.value = size === true ? 0 : size;
});

function fillNames(id, names) {
  document.getElementById(id).replaceChildren(
    ...names.map((name) => {
      const option = document.createElement("option");
      option.value = name;
      return option;
    }),
  );
}

// Run a menu's request with its button disabled: a second click of Apply would wait on the
// first's write lock, and could be told another program holds it; one of Sync now, that a sync
// is running.
async function busy(button, work) {
  button.disabled = true;
  try {
    await work();
  } finally {
    button.disabled = false;
    if (document.activeElement === document.body) {
      button.focus();
    }
  }
}

// The apps a menu chose: the ticked rows', or every row's the applied filter keeps; null, said
// why, when no row is ticked, or the filter box holds one the rows don't show yet.
function chosen(menu, verb) {
  if (menu.elements.scope.value !== "ticked") {
    if (whereBox.value !== whereBox.defaultValue) {
      showError("apply the filter first");
      return null;
    }
    return { grid: config.name, where: config.where };
  }
  const ticked = table.getSelectedData();
  if (!ticked.length) {
    showError(`tick the rows to ${verb} first`);
    return null;
  }
  // Only whole numbers can be apps; the server skips those no app has, such as 0.
  return { appids: ticked.map((row) => row.appid).filter(Number.isInteger) };
}

// Give the chosen apps a tracking status or a custom list, or take it away; then show the page
// again.
async function organizeApps() {
  const { action, target } = organizer.elements;
  showError("");
  showMessage("");
  try {
    const apps = chosen(organizer, "organize");
    const asked = { action: action.value, target: target.value, ...apps };
    const answer = apps && (await sendAsking(config.organize, asked));
    if (!answer) {
      return;
    }
    showMessage(answer.message);
    if (answer.statuses) fillNames("statuses", answer.statuses);
    if (answer.lists) fillNames("lists", answer.lists);
    table.deselectRow();
    table.setPage(table.getPage());
  } catch (failure) {
    showError(failure.message);
  }
}

if (organizer) {
  const counts = document.querySelectorAll(".menus output"); // each menu's ticked rows
  const { action, target } = organizer.elements;
  // Clearing a status names none; the others offer the statuses or the lists to choose from.
  const followAction = () => {
    target.disabled = action.value === "clear-status";
    target.setAttribute("list", action.value.endsWith("-status") ? "statuses" : "lists");
  };
  action.addEventListener("change", followAction);
  followAction();
  table.on("rowSelectionChanged", (data) => {
    for (const count of counts) count.value = String(data.length);
  });
  organizer.addEventListener("submit", (event) => {
    event.preventDefault();
    busy(event.submitter, organizeApps);
  });
  syncer.addEventListener("submit", (event) => {
    event.preventDefault();
    busy(event.submitter, () => startRun(syncer, "sync", `${config.sync}/apps`));
  });
  // Only a change to a wishlist category or a tag names one. An option holds no value but its
  // label, which is its own: Firefox brings a choice back by its value, and two changes share an
  // action.
  const change = writer.elements.action;
  const naming = writer.elements.name;
  const followChange = () => {
    const [kind] = change.selectedOptions[0].dataset.action.split(" ");
    naming.disabled = kind !== "category" && kind !== "tag";
    naming.setAttribute("list", kind === "tag" ? "tags" : "categories");
  };
  change.addEventListener("change", () => {
    const offered = naming.getAttribute("list");
    followChange();
    // A category's name left there would be a new tag, for everyone to see.
    if (naming.getAttribute("list") !== offered) {
      naming.value = "";
    }
  });
  followChange();
  // Back brings the menus as they were left, but only once this script has run.
  window.addEventListener("pageshow", () => {
    followAction();
    followChange();
  });
  writer.addEventListener("submit", (event) => {
    event.preventDefault();
    const { action, reason, match } = change.selectedOptions[0].dataset;
    const matching = match !== undefined;
    if (matching && writer.elements.scope.value === "ticked") {
      showMessage("");
      showError("a match takes every row the filter keeps");
      return;
    }
    const asked = {
      action,
      reason: Number(reason ?? 0),
      [action.startsWith("tag ") ? "tag" : "category"]: naming.value,
      match: matching,
    };
    busy(event.submitter, () => startRun(writer, "change", config.steam, asked));
  });
}

// Back that shows the grid from the browser's memory reloads it (presets.js): its rows would be
// those from before the run it started, still ticked.

// Start a run about the chosen apps, then show it on the Sync page: a sync, or a Steam write,
// which the server previews first. With no app to ask about or change, it says so instead.
async function startRun(menu, verb, url, asked = {}) {
  showError("");
  showMessage("");
  try {
    const apps = chosen(menu, verb);
    const answer = apps && (await sendAsking(url, { ...asked, ...apps }));
    if (!answer) {
      return;
    }
    if (answer.apps === 0) {
      showMessage(answer.message);
      return;
    }
    window.location.assign(config.sync);
  } catch (failure) {
    showError(failure.message);
  }
}
