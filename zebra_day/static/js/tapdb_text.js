// The embedded TapDB shell owns its navigation, theme and graph controls.
(() => {
  const root = document.documentElement;
  const footer = document.querySelector("footer");
  if (footer && document.querySelector("script[data-asterism-settings]")) {
    const report = document.createElement("button");
    report.type = "button";
    report.dataset.asterismOpen = "";
    report.textContent = "Report a problem";
    footer.append(" ", report);
  }
  const canvas = document.getElementById("tapdb-graph");
  let offset = 0;
  let graph = null;
  let renderedSize = null;
  let frame = 0;
  let pending = null;
  let printing = false;

  function applyNodeSize(nodes) {
    if (renderedSize === null) nodes.removeStyle("font-size");
    else nodes.style("font-size", renderedSize);
  }

  function sizeGraph() {
    frame = 0;
    const current = window.cy;
    if (!current || current.destroyed()) return;
    if (current !== graph) {
      graph = current;
      renderedSize = null;
      graph.on("zoom", queueGraph);
      graph.on("add", "node", event => {
        if (renderedSize !== null) applyNodeSize(event.target);
      });
    }
    // TapDB 14.2.0 draws node text at 11 model pixels. Convert just the
    // account adjustment from screen pixels; Cytoscape retains its camera.
    const next = printing || !offset ? null : Math.max(0, 11 + offset / graph.zoom());
    if (next !== renderedSize) {
      renderedSize = next;
      applyNodeSize(graph.nodes());
    }
  }

  function queueGraph() {
    if (canvas && !frame) frame = window.requestAnimationFrame(sizeGraph);
  }

  function display(value) {
    offset = value;
    root.toggleAttribute("data-zebra-tapdb-font", value !== 0);
    root.style.setProperty("--dayhoff-font-offset", value + "px");
    queueGraph();
  }

  async function read() {
    const response = await fetch("/api/v1/me/preferences", {
      credentials: "same-origin", cache: "no-store", redirect: "error",
      headers: {Accept: "application/json"}
    });
    if (!response.ok) throw new Error("Account preferences returned HTTP " + response.status);
    const {preferences} = await response.json();
    const value = preferences.font_size_offset_px ?? 0;
    if (!Number.isSafeInteger(value)) throw new TypeError("An integer text-size adjustment is required");
    display(value);
  }

  function refresh() {
    if (!pending) {
      pending = read().catch(error => {
        display(0);
        console.error("Could not load Zebra account text size", error);
      }).finally(() => { pending = null; });
    }
  }

  if (canvas) {
    // The native explorer replaces its Cytoscape instance when a new graph loads.
    new MutationObserver(queueGraph).observe(canvas, {childList: true});
    window.addEventListener("beforeprint", () => { printing = true; sizeGraph(); });
    window.addEventListener("afterprint", () => { printing = false; sizeGraph(); });
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
  refresh();
})();
