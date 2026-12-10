/**
 * The runtime a saved report runs when it opens: tabs, paged CSV tables, and
 * the live chart, tree and sequence viewers.
 *
 * The viewer bundles are the libraries' own standalone UMD builds: they expect
 * no module loader and attach their API to the globe, so the exported file
 * works from `file://` with no network. They are imported by URL, not as
 * modules: a report fetches the bytes once at export time instead of every
 * visitor to the run page downloading megabytes of unused viewer code.
 *
 * The paths reach the workspace's hoisted node_modules; the packages do not
 * export these files from their `exports` maps, so a bare specifier cannot
 * import them.
 */
import phylocanvasBundleUrl from "../../../../node_modules/@phylocanvas/phylocanvas.gl/dist/bundle.min.js?url"
import papaparseBundleUrl from "../../../../node_modules/papaparse/papaparse.min.js?url"
import seqvizBundleUrl from "../../../../node_modules/seqviz/dist/seqviz.min.js?url"
import vegaBundleUrl from "../../../../node_modules/vega/build/vega.min.js?url"
import vegaEmbedBundleUrl from "../../../../node_modules/vega-embed/build/vega-embed.min.js?url"
import vegaLiteBundleUrl from "../../../../node_modules/vega-lite/build/vega-lite.min.js?url"

export type ReportViewerKind = "vega" | "newick" | "seqviz" | "table"

// The order inside a group is the load order the bundles expect (vega, then
// vega-lite, then vega-embed; vega-embed reads the two globals).
const BUNDLE_URLS: Record<ReportViewerKind, string[]> = {
  vega: [vegaBundleUrl, vegaLiteBundleUrl, vegaEmbedBundleUrl],
  newick: [phylocanvasBundleUrl],
  seqviz: [seqvizBundleUrl],
  table: [papaparseBundleUrl],
}

const loadBundles = async (kinds: Set<ReportViewerKind>): Promise<string> => {
  const urls = [...kinds].flatMap((kind) => BUNDLE_URLS[kind])
  const sources = await Promise.all(
    urls.map(async (url) => (await fetch(url)).text()),
  )
  return sources.join(";\n")
}

// A library string could contain the closing tag; the browser would end the
// script there. `<\/script` is the same token to the JS parser.
const escapeScript = (source: string) =>
  source.replace(/<\/script/gi, "<\\/script")

const INIT_SCRIPT = `
(function () {
  var isDark = document.documentElement.classList.contains("dark");
  var shade = isDark ? 224 : 42;
  var grey = function (value) { return [value, value, value, 255]; };
  var pageSize = 20;

  var initVega = function (node) {
    var raw = node.getAttribute("data-report-spec");
    if (!raw || typeof vegaEmbed !== "function") return;
    var spec;
    try { spec = JSON.parse(raw); } catch (error) { return; }
    var margin = Number(node.getAttribute("data-report-margin")) || 65;
    var width = Math.max(180, Math.floor(node.clientWidth - margin));
    node.replaceChildren();
    vegaEmbed(node, spec, {
      actions: true,
      padding: 10,
      width: width,
      height: 500,
      theme: isDark ? "dark" : undefined,
    }).catch(function (error) {
      node.textContent = "Could not draw this chart.";
      console.error(error);
    });
  };

  var initNewick = function (node) {
    var newick = node.getAttribute("data-report-newick");
    var types = window.phylocanvas && phylocanvas.TreeTypes;
    if (!newick || !types) return;
    node.replaceChildren();
    var choices = [
      ["Rectangular", types.Rectangular],
      ["Circular", types.Circular],
      ["Radial", types.Radial],
      ["Diagonal", types.Diagonal],
      ["Hierarchical", types.Hierarchical],
    ];
    var toolbar = document.createElement("div");
    toolbar.className = "report-toolbar";
    var select = document.createElement("select");
    choices.forEach(function (choice) {
      var option = document.createElement("option");
      option.value = choice[1];
      option.textContent = choice[0];
      select.appendChild(option);
    });
    toolbar.appendChild(select);
    node.appendChild(toolbar);
    var canvas = document.createElement("div");
    canvas.className = "report-tree";
    node.appendChild(canvas);
    var tree;
    try {
      tree = new phylocanvas.PhylocanvasGL(canvas, {
        source: newick,
        size: { width: node.clientWidth, height: 500 },
        interactive: true,
        showLabels: true,
        showLeafLabels: true,
        type: types.Rectangular,
        fontColour: grey(shade),
        fillColour: grey(shade),
        strokeColour: grey(shade),
        backgroundColour: null,
      });
    } catch (error) {
      node.textContent = "Could not parse this Newick file.";
      console.error(error);
      return;
    }
    select.addEventListener("change", function () {
      tree.setProps({ type: select.value });
    });
    new ResizeObserver(function (entries) {
      for (var i = 0; i < entries.length; i++) {
        var width = Math.floor(entries[i].contentRect.width);
        if (width > 0) tree.setProps({ size: { width: width, height: 500 } });
      }
    }).observe(canvas);
  };

  var initSeqViz = function (node) {
    var raw = node.getAttribute("data-report-seqviz");
    if (!raw || !window.seqviz || !seqviz.Viewer) return;
    var payload;
    try { payload = JSON.parse(raw); } catch (error) { return; }
    var sequences = payload.sequences || [];
    if (!sequences.length) return;
    node.replaceChildren();
    var selection = null;
    if (sequences.length > 1) {
      var toolbar = document.createElement("div");
      toolbar.className = "report-toolbar";
      selection = document.createElement("select");
      sequences.forEach(function (sequence, index) {
        var option = document.createElement("option");
        option.value = String(index);
        option.textContent =
          (sequence.name || "Sequence " + (index + 1)) +
          " (" + (sequence.seq ? sequence.seq.length : 0) + " bp)";
        selection.appendChild(option);
      });
      toolbar.appendChild(selection);
      node.appendChild(toolbar);
    }
    var mount = document.createElement("div");
    node.appendChild(mount);
    var optionsFor = function (index) {
      var sequence = sequences[index];
      var options = Object.assign({}, payload.base || {});
      options.seq = sequence.seq;
      options.name = sequence.name;
      options.annotations = sequence.annotations || [];
      if (sequence.viewer) options.viewer = sequence.viewer;
      return options;
    };
    var viewer = seqviz.Viewer(mount, optionsFor(0));
    if (!viewer) {
      node.textContent = "Could not draw this sequence.";
      return;
    }
    viewer.render();
    if (selection) {
      selection.addEventListener("change", function () {
        viewer.setState(optionsFor(Number(selection.value) || 0));
      });
    }
  };

  var initTable = function (node) {
    var fileId = node.getAttribute("data-report-file");
    var delimiter = node.getAttribute("data-report-table") === "tsv" ? "\t" : ",";
    if (!fileId || typeof Papa === "undefined") return;
    // The full file is already embedded once as the download link's data URL;
    // read those bytes instead of carrying a second copy.
    var anchor = null;
    var anchors = document.querySelectorAll("a[data-report-file]");
    for (var i = 0; i < anchors.length; i++) {
      if (anchors[i].getAttribute("data-report-file") === fileId) {
        anchor = anchors[i];
        break;
      }
    }
    var href = anchor && anchor.getAttribute("href");
    if (!href || href.indexOf("data:") !== 0) return;
    fetch(href)
      .then(function (response) { return response.text(); })
      .then(function (text) {
        var parsed = Papa.parse(text, { delimiter: delimiter, skipEmptyLines: "greedy" });
        var data = parsed.data.filter(function (row) {
          return row.some(function (cell) { return cell !== ""; });
        });
        if (!data.length) return;
        var fields = data[0];
        var rows = data.slice(1);
        node.replaceChildren();
        var wrap = document.createElement("div");
    wrap.className = "report-table-wrap";
    var table = document.createElement("table");
    table.className = "report-table";
    var thead = document.createElement("thead");
    var headRow = document.createElement("tr");
    fields.forEach(function (field) {
      var cell = document.createElement("th");
      cell.textContent = String(field);
      headRow.appendChild(cell);
    });
    thead.appendChild(headRow);
    table.appendChild(thead);
    var tbody = document.createElement("tbody");
    table.appendChild(tbody);
    wrap.appendChild(table);
    var pagination = document.createElement("div");
    pagination.className = "report-pagination";
    var previous = document.createElement("button");
    previous.type = "button";
    previous.textContent = "Previous";
    var next = document.createElement("button");
    next.type = "button";
    next.textContent = "Next";
    var status = document.createElement("span");
    pagination.appendChild(previous);
    pagination.appendChild(status);
    pagination.appendChild(next);
    node.appendChild(wrap);
    node.appendChild(pagination);
    var page = 0;
    var pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
    var render = function () {
      tbody.replaceChildren();
      rows.slice(page * pageSize, (page + 1) * pageSize).forEach(function (row) {
        var bodyRow = document.createElement("tr");
        fields.forEach(function (_field, index) {
          var cell = document.createElement("td");
          var value = row[index];
          cell.textContent = value == null ? "" : String(value);
          bodyRow.appendChild(cell);
        });
        tbody.appendChild(bodyRow);
      });
      status.textContent =
        "Page " + (page + 1) + " of " + pageCount + " (" + rows.length + " rows)";
      previous.disabled = page === 0;
      next.disabled = page >= pageCount - 1;
    };
    previous.addEventListener("click", function () {
      if (page > 0) { page -= 1; render(); }
    });
    next.addEventListener("click", function () {
      if (page < pageCount - 1) { page += 1; render(); }
    });
    render();
      })
      .catch(function (error) { console.error(error); });
  };

  var hydrate = function (node) {
    if (node.hasAttribute("data-report-hydrated")) return;
    node.setAttribute("data-report-hydrated", "");
    var kind = node.getAttribute("data-report-viewer");
    if (kind === "vega") initVega(node);
    else if (kind === "newick") initNewick(node);
    else if (kind === "seqviz") initSeqViz(node);
    else if (node.hasAttribute("data-report-table")) initTable(node);
  };

  var hydrateAll = function (root) {
    var nodes = root.querySelectorAll("[data-report-viewer], [data-report-table]");
    Array.prototype.forEach.call(nodes, hydrate);
  };

  var tabGroups = document.querySelectorAll("[data-report-tabs]");
  if (!tabGroups.length) {
    hydrateAll(document.body);
    return;
  }

  Array.prototype.forEach.call(tabGroups, function (group) {
    var triggers = Array.prototype.slice.call(
      group.querySelectorAll('[role="tab"]'),
    );
    var panels = Array.prototype.slice.call(
      group.querySelectorAll("[data-report-panel]"),
    );
    var panelFor = function (id) {
      for (var i = 0; i < panels.length; i++) {
        if (panels[i].getAttribute("data-report-panel") === id) return panels[i];
      }
      return null;
    };
    var activate = function (id) {
      triggers.forEach(function (trigger) {
        var active = trigger.getAttribute("data-report-tab") === id;
        trigger.setAttribute("data-state", active ? "active" : "inactive");
        trigger.setAttribute("aria-selected", active ? "true" : "false");
        trigger.tabIndex = active ? 0 : -1;
      });
      panels.forEach(function (panel) {
        var active = panel.getAttribute("data-report-panel") === id;
        panel.setAttribute("data-state", active ? "active" : "inactive");
        if (active) panel.removeAttribute("hidden");
        else panel.setAttribute("hidden", "");
      });
      var panel = panelFor(id);
      if (panel) hydrateAll(panel);
    };
    triggers.forEach(function (trigger, index) {
      trigger.addEventListener("click", function () {
        activate(trigger.getAttribute("data-report-tab"));
      });
      trigger.addEventListener("keydown", function (event) {
        if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
        event.preventDefault();
        var offset = event.key === "ArrowRight" ? 1 : -1;
        var target = triggers[(index + offset + triggers.length) % triggers.length];
        target.focus();
        activate(target.getAttribute("data-report-tab"));
      });
    });
    var initial =
      group.querySelector('[role="tab"][data-state="active"]') || triggers[0];
    if (initial) activate(initial.getAttribute("data-report-tab"));
  });

  // A viewer outside the tab panels has no tab to wait for.
  var all = document.querySelectorAll("[data-report-viewer], [data-report-table]");
  Array.prototype.forEach.call(all, function (node) {
    if (!node.closest("[data-report-panel]")) hydrate(node);
  });
})();
`

/** The inline scripts for a report that uses these viewers. */
export async function buildReportRuntime(
  kinds: Set<ReportViewerKind>,
): Promise<string> {
  const bundles = kinds.size === 0 ? "" : escapeScript(await loadBundles(kinds))
  return `<script>\n${bundles}\n</script>\n<script>\n${INIT_SCRIPT}\n</script>`
}
