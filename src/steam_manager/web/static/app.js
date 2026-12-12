"use strict";

// The grid of a table or a report. The server pages, filters and orders the rows; the filter and
// the ORDER BY are the boxes' SQL. A header click asks the server to move its column to the front
// of the ORDER BY, and a header filter asks it for its SQL, joined to the filter's by AND; either
// then applies the boxes. The Columns list shows, hides and orders the columns, kept in the
// profile.
(() => {
  const config = JSON.parse(document.getElementById("grid-config").textContent);
  const form = document.getElementById("query");
  const whereBox = document.getElementById("where");
  const orderBox = document.getElementById("order");
  const error = document.getElementById("error");
  const chooser = document.getElementById("columns");
  let applying = false; // header filters are on their way into the filter box, then the page
  let refocus = null; // the Up or Down button a move came from, to focus in the new list

  function showError(message) {
    error.textContent = message;
    error.hidden = !message;
  }

  async function getJSON(url, params) {
    const response = await fetch(`${url}?${new URLSearchParams(params)}`);
    const body = await response.json();
    if (!response.ok) {
      throw new Error(body.error ?? body.detail ?? response.statusText);
    }
    return body;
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
    try {
      const body = await getJSON(url, {
        where: config.where,
        order: config.order,
        page: params.page,
        size: params.size,
      });
      showError("");
      return body;
    } catch (failure) {
      showError(failure.message);
      return { last_page: 1, last_row: 0, data: [] };
    }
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
              getJSON(`${config.values}/${encodeURIComponent(column.name)}`, {}).then(
                (body) => body.values,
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

  const table = new Tabulator("#grid", {
    nestedFieldSeparator: false, // a column such as vr_support.vrhmd is one name
    layout: "fitDataStretch",
    height: "calc(100vh - 15rem)",
    placeholder: "No rows match.",
    pagination: true,
    paginationMode: "remote",
    paginationSize: 50,
    paginationSizeSelector: config.page_sizes,
    paginationCounter: "rows",
    ajaxURL: config.rows,
    ajaxRequestFunc: rows,
    filterMode: "remote", // the header filters become SQL in the box; Tabulator filters nothing
    movableColumns: true,
    columns: config.columns.map((column) => ({
      title: column.name,
      field: column.name,
      visible: column.shown,
      titleFormatter: "plaintext",
      headerSort: false,
      headerClick: () => moveToFront(column.name),
      hozAlign: column.kind === "number" ? "right" : "left",
      // An appid opens its app's page; an empty one stays empty.
      ...(column.name.endsWith("appid")
        ? { formatter: "link", formatterParams: { urlPrefix: `${config.app}/` } }
        : {}),
      ...headerFilter(column),
      headerFilterLiveFilter: false, // a typed filter applies on Enter, or on leaving its box
    })),
  });

  // Keep the columns shown, in their order, in the profile; the next load shows them.
  // What the grid shows, as a file: the boxes' filter and order, and the visible columns in order.
  async function download(format) {
    const params = new URLSearchParams({ format, where: whereBox.value, order: orderBox.value });
    for (const column of table.getColumns()) {
      if (column.isVisible()) params.append("columns", column.getField());
    }
    showError("");
    const response = await fetch(`${config.download}?${params}`);
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      showError(body.error ?? body.detail ?? response.statusText);
      return;
    }
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await response.blob());
    link.download = `${decodeURIComponent(config.download.split("/").pop())}.${format}`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
  }

  for (const button of document.querySelectorAll("#download button")) {
    button.addEventListener("click", () => {
      button.closest("details").open = false;
      download(button.dataset.format);
    });
  }

  async function keepColumns() {
    const columns = table
      .getColumns()
      .filter((column) => column.isVisible())
      .map((column) => column.getField());
    const response = await fetch(config.keep, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ columns }),
    });
    if (!response.ok) {
      showError(`the columns weren't kept: ${response.status} ${response.statusText}`);
    }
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
    const columns = table.getColumns();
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
  table.on("columnMoved", () => {
    listColumns();
    keepColumns();
  });
})();
