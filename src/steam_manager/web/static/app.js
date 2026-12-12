"use strict";

// The grid of a table or a report. The server pages, filters and orders the rows; the filter and
// the ORDER BY are the boxes' SQL, and a header click asks the server to move its column to the
// front of the ORDER BY, then applies the boxes.
(() => {
  const config = JSON.parse(document.getElementById("grid-config").textContent);
  const form = document.getElementById("query");
  const orderBox = document.getElementById("order");
  const error = document.getElementById("error");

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

  async function rows(url, _options, params) {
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

  new Tabulator("#grid", {
    nestedFieldSeparator: false, // a column such as vr_support.vrhmd is one name
    layout: "fitDataStretch",
    height: "calc(100vh - 13rem)",
    placeholder: "No rows match.",
    pagination: true,
    paginationMode: "remote",
    paginationSize: 50,
    paginationSizeSelector: config.page_sizes,
    paginationCounter: "rows",
    ajaxURL: config.rows,
    ajaxRequestFunc: rows,
    columns: config.columns.map((column) => ({
      title: column.name,
      field: column.name,
      visible: column.shown,
      titleFormatter: "plaintext",
      headerSort: false,
      headerClick: () => moveToFront(column.name),
      hozAlign: column.kind === "number" ? "right" : "left",
    })),
  });
})();
