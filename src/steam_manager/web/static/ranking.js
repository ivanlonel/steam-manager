// The Ranking page's preset menu, which saves the ranking previewed: the boxes as the page came.
import { presetMenu } from "./presets.js";

const order = document.getElementById("order");
const keep = document.getElementById("keep");

presetMenu({
  current: () => ({ by: order.defaultValue, keep: keep.defaultValue }),
  pending: () =>
    order.value !== order.defaultValue || keep.value !== keep.defaultValue
      ? "preview the order first"
      : null,
});
