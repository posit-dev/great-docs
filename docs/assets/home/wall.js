/* Hover cards for the feature wall at the bottom of the Great Docs homepage (docs/index.qmd).
   Each linked feature carries a `data-v` key naming one of the little pictures below, and a
   `data-d` description. Hovering or focusing a feature shows its card above it, straight away
   and without any fade, and clicking follows the link to the guide as usual. */

(function () {
  "use strict";

  var wall = document.querySelector(".gd-feature-wall");
  if (!wall) return;

  // ── Building blocks ──────────────────────────────────────────────────────────

  var uid = 0;

  function bar(label) {
    return '<div class="gd-v-bar"><i></i><i></i><i></i>' + (label ? "<span>" + label + "</span>" : "") + "</div>";
  }
  // A browser window with a page inside
  function win(body, url, cls) {
    return '<div class="gd-v-win' + (cls ? " " + cls : "") + '">' + bar(url) + '<div class="gd-v-page">' + body + "</div></div>";
  }
  // A terminal
  function term(body, cls) {
    return '<div class="gd-v-term' + (cls ? " " + cls : "") + '">' + bar() + "<pre>" + body + "</pre></div>";
  }
  // A code panel, with an optional file name
  function code(body, file, cls) {
    return (
      '<div class="gd-v-code' + (cls ? " " + cls : "") + '">' +
      (file ? '<div class="gd-v-file">' + file + "</div>" : "") +
      "<pre>" + body + "</pre></div>"
    );
  }
  // A grey stand-in for a line of text
  function ln(w, cls) {
    return '<b class="gd-v-ln' + (cls ? " " + cls : "") + '" style="width:' + w + '%"></b>';
  }
  function lns(ws, cls) {
    return ws.map(function (w) { return ln(w, cls); }).join("");
  }
  function s(cls, text) {
    return '<span class="' + cls + '">' + text + "</span>";
  }
  function cmd(text) { return s("p", "$") + " " + text + "\n"; }
  function ok(text) { return s("ok", "✓") + " " + text + "\n"; }
  function bad(text) { return s("er", "✗") + " " + text + "\n"; }
  function dim(text) { return s("dim", text) + "\n"; }
  // The class keeps the page-wide style for a bare <kbd> off these key caps
  function kbd(k) { return "<kbd class=\"gd-v-key\">" + k + "</kbd>"; }

  function icon(paths) {
    return (
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" ' +
      'stroke-linejoin="round" aria-hidden="true">' + paths + "</svg>"
    );
  }
  var IC = {
    rocket: '<path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09"/><path d="M9 12a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.4 22.4 0 0 1-4 2z"/><path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 .05 5 .05"/><path d="M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5"/>',
    book: '<path d="M12 7v14"/><path d="M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z"/>',
    terminal: '<path d="M12 19h8"/><path d="m4 17 6-6-6-6"/>',
    cloud: '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>',
    map: '<path d="M14.106 5.553a2 2 0 0 0 1.788 0l3.659-1.83A1 1 0 0 1 21 4.619v12.764a1 1 0 0 1-.553.894l-4.553 2.277a2 2 0 0 1-1.788 0l-4.212-2.106a2 2 0 0 0-1.788 0l-3.659 1.83A1 1 0 0 1 3 19.381V6.618a1 1 0 0 1 .553-.894l4.553-2.277a2 2 0 0 1 1.788 0z"/><path d="M15 5.764v15"/><path d="M9 3.236v15"/>',
    settings: '<path d="M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915"/><circle cx="12" cy="12" r="3"/>',
    file: '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/><path d="M14 2v5a1 1 0 0 0 1 1h5"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
    moon: '<path d="M20.985 12.486a9 9 0 1 1-9.473-9.472c.405-.022.617.46.402.803a6 6 0 0 0 8.268 8.268c.344-.215.825-.004.803.401"/>',
  };

  // The photos the asks panels above already load
  function photo(name) {
    return '<img src="assets/home/' + name + '.webp" alt="">';
  }

  // ── The pictures, one per feature ────────────────────────────────────────────

  var V = {
    api: function () {
      return win(
        '<div class="gd-v-h">forecast()</div>' +
          '<div class="gd-v-sig">' + s("f", "forecast") + "(station, days=7, units=" + s("s", '"metric"') + ")</div>" +
          '<div class="gd-v-sub">Parameters</div>' +
          '<div class="gd-v-prow"><code>station</code><em>str</em></div>' + ln(80) +
          '<div class="gd-v-prow"><code>days</code><em>int = 7</em></div>' + ln(58),
        "reference/forecast.html"
      );
    },

    dark: function () {
      var page = '<b class="gd-v-ln" style="width:70%"></b><b class="gd-v-ln" style="width:92%"></b><b class="gd-v-ln" style="width:55%"></b><b class="gd-v-ln" style="width:80%"></b>';
      return (
        '<div class="gd-v-dark">' +
        '<div class="gd-v-dm is-light"><span class="gd-v-dm-nav"></span>' + page + "</div>" +
        '<div class="gd-v-dm is-dark"><span class="gd-v-dm-nav"></span>' + page + "</div>" +
        '<span class="gd-v-toggle"><span>' + icon(IC.sun) + "</span><span>" + icon(IC.moon) + "</span></span></div>"
      );
    },

    llms: function () {
      function row(name, note) {
        return '<div class="gd-v-filerow">' + icon(IC.file) + "<code>" + name + "</code><em>" + note + "</em></div>";
      }
      return (
        '<div class="gd-v-files">' +
        row("llms.txt", "a map of every page") +
        row("llms-full.txt", "the whole site in one file") +
        row("skills/weathervault/SKILL.md", "how to use your package") +
        '<span class="gd-v-chip is-accent">Ready for any agent</span></div>'
      );
    },

    versions: function () {
      return (
        '<div class="gd-v-stack">' +
        ["0.8", "0.9", "1.0"].map(function (v, i) {
          return (
            '<div class="gd-v-sheet" style="--i:' + i + '"><span class="gd-v-ver">v' + v +
            (i === 2 ? " <b>latest</b>" : "") + "</span>" + lns([72, 90, 56, 80]) + "</div>"
          );
        }).join("") +
        "</div>"
      );
    },

    deploy: function () {
      return term(
        cmd("great-docs setup-github-pages") +
          ok("Wrote .github/workflows/docs.yml") +
          cmd("git push") +
          dim("Actions: build and deploy docs") +
          ok("Live at " + s("u", "you.github.io/weathervault"))
      );
    },

    cli: function () {
      return win(
        '<div class="gd-v-h">weathervault forecast</div>' +
          '<pre class="gd-v-pre">Usage: weathervault forecast [OPTIONS] STATION</pre>' +
          '<div class="gd-v-prow"><code>--days</code><em>INTEGER</em><span>Days to forecast</span></div>' +
          '<div class="gd-v-prow"><code>--units</code><em>[metric|imperial]</em></div>' +
          '<div class="gd-v-prow"><code>--json</code><em>FLAG</em><span>Print JSON</span></div>',
        "reference/cli/forecast.html"
      );
    },

    termshow: function () {
      return (
        '<div class="gd-v-term gd-v-ts">' + bar() +
        "<pre>" + cmd("pip install weathervault") + dim("Collecting weathervault") + ok("Installed weathervault 1.0") +
        cmd('weathervault forecast CYYZ<span class="gd-v-caret"></span>') + "</pre>" +
        '<div class="gd-v-player"><span class="gd-v-play"></span><span class="gd-v-track"><b></b>' +
        '<i style="left:34%"></i><i style="left:68%"></i></span><span class="gd-v-time">0:07</span></div></div>'
      );
    },

    editor: function () {
      function lane(name, clips) {
        return (
          '<div class="gd-v-lane"><span>' + name + "</span><div>" +
          clips.map(function (c) {
            return '<i class="' + c[2] + '" style="left:' + c[0] + "%;width:" + c[1] + '%"></i>';
          }).join("") +
          "</div></div>"
        );
      }
      return (
        '<div class="gd-v-ed">' +
        '<div class="gd-v-ruler"><span>0s</span><span>2s</span><span>4s</span><span>6s</span><span>8s</span></div>' +
        lane("Steps", [[0, 30, "a"], [32, 26, "a"], [60, 38, "a"]]) +
        lane("Notes", [[8, 22, "b"], [64, 24, "b"]]) +
        lane("Pauses", [[30, 2, "c"], [58, 2, "c"]]) +
        lane("Zoom", [[34, 20, "d"]]) +
        '<span class="gd-v-playhead" style="left:calc(3.4rem + 44%)"></span></div>'
      );
    },

    gradient: function () {
      return (
        '<div class="gd-v-win">' + bar("weathervault.dev") +
        '<div class="gd-v-gbanner">Version 2.0 is out</div>' +
        '<div class="gd-v-gnav"><b>WeatherVault</b><span>Guide</span><span>Reference</span></div>' +
        '<div class="gd-v-page">' + lns([60, 88, 72]) + "</div></div>"
      );
    },

    three: function () {
      return term(
        cmd("great-docs init") + ok("Wrote great-docs.yml") +
          cmd("great-docs build") + ok("Site built in great-docs/_site") +
          cmd("great-docs preview") + s("ac", "→") + " Opened in your browser\n"
      );
    },

    changelog: function () {
      function rel(tag, date, items) {
        return (
          '<div class="gd-v-rel"><span class="gd-v-chip is-accent">' + tag + "</span><em>" + date + "</em></div>" +
          items.map(function (it) {
            return '<div class="gd-v-li"><span class="gd-v-chip is-' + it[1] + '">' + it[0] + "</span>" + ln(it[2]) + "</div>";
          }).join("")
        );
      }
      return win(
        '<div class="gd-v-h">Changelog</div>' +
          rel("v1.2.0", "Released Nov 12", [["Added", "ok", 70], ["Fixed", "wa", 52]]) +
          rel("v1.1.0", "Released Oct 3", [["Added", "ok", 62]]),
        "changelog.html"
      );
    },

    tblpreview: function () {
      return (
        '<div class="gd-v-tblwrap"><table class="gd-v-table"><thead><tr><th></th>' +
        "<th>station<small>String</small></th><th>temp_c<small>Float64</small></th><th>rain<small>Boolean</small></th></tr></thead><tbody>" +
        "<tr><td>1</td><td>CYYZ</td><td>4.2</td><td>true</td></tr>" +
        "<tr><td>2</td><td>KJFK</td><td>7.9</td><td>false</td></tr>" +
        "<tr><td>3</td><td>EGLL</td><td>11.3</td><td>true</td></tr>" +
        '</tbody></table><div class="gd-v-cap">Polars · 3 rows · 3 columns</div></div>'
      );
    },

    lightbox: function () {
      return (
        '<div class="gd-v-lb">' +
        '<div class="gd-v-lb-tools"><i>+</i><i>−</i><i>⤢</i><i>×</i></div>' +
        '<span class="gd-v-lb-nav">‹</span><div class="gd-v-lb-img">' + photo("city-chicago") + '</div><span class="gd-v-lb-nav">›</span>' +
        '<div class="gd-v-lb-cap">Chicago from the lake · 2 of 5</div></div>'
      );
    },

    docstrings: function () {
      function col(name, body) {
        return '<div><span class="gd-v-sub">' + name + "</span><pre>" + body + "</pre></div>";
      }
      return (
        '<div class="gd-v-cols3">' +
        col("NumPy", s("k", "Parameters") + "\n" + s("k", "----------") + "\nstation : str") +
        col("Google", s("k", "Args:") + "\n  station (str):\n    The code.") +
        col("Sphinx", s("k", ":param station:") + "\n  The code.\n" + s("k", ":type station:") + " str") +
        '</div><div class="gd-v-arrowline">' + s("ac", "↓") + " the same reference page</div>"
      );
    },

    selector: function () {
      return win(
        '<div class="gd-v-navrow"><b>WeatherVault</b><span class="gd-v-dd">v1.0 ▾</span></div>' +
          '<div class="gd-v-menu"><span class="on">1.0 <em>latest</em></span><span>0.9</span><span>0.8</span><span>dev <em>unreleased</em></span></div>' +
          lns([66, 84]),
        "weathervault.dev"
      );
    },

    tags: function () {
      return win(
        '<div class="gd-v-h">Plotting forecasts <span class="gd-v-chip is-wa">Experimental</span></div>' +
          lns([92, 78, 86]) +
          '<div class="gd-v-tags"><span>#plotting</span><span>#tutorial</span><span>#matplotlib</span></div>',
        "user-guide/plotting.html"
      );
    },

    mermaid: function () {
      function node(x, y, w, label, hot) {
        return (
          '<g class="gd-v-node' + (hot ? " is-hot" : "") + '"><rect x="' + x + '" y="' + y + '" width="' + w +
          '" height="22" rx="6"/><text x="' + (x + w / 2) + '" y="' + (y + 14.5) + '">' + label + "</text></g>"
        );
      }
      function edge(d) { return '<path class="gd-v-edge" d="' + d + '" marker-end="url(#gd-v-arr' + uid + ')"/>'; }
      uid++;
      return (
        '<svg class="gd-v-flow" viewBox="0 0 296 120" aria-hidden="true"><defs><marker id="gd-v-arr' + uid +
        '" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0 8 4 0 8z"/></marker></defs>' +
        edge("M86 28 C 104 28, 104 60, 118 60") + edge("M86 92 C 104 92, 104 60, 118 60") +
        edge("M188 60 C 204 60, 204 20, 214 20") + edge("M188 60 L 214 60") + edge("M188 60 C 204 60, 204 100, 214 100") +
        node(6, 17, 80, "Your package") + node(6, 81, 80, "great-docs.yml") +
        node(120, 49, 68, "build", true) +
        node(216, 9, 74, "Reference") + node(216, 49, 74, "User Guide") + node(216, 89, 74, "llms.txt") +
        "</svg>"
      );
    },

    explorer: function () {
      return (
        '<div class="gd-v-ex"><div class="gd-v-extool"><span class="gd-v-search">⌕ Sales</span>' +
        '<span class="gd-v-chip is-accent">dept = Sales ×</span></div>' +
        '<table class="gd-v-table"><thead><tr><th>name ▲</th><th>dept</th><th>salary ⇅</th></tr></thead><tbody>' +
        "<tr><td>Ada Byrne</td><td>Sales</td><td>84,200</td></tr>" +
        "<tr><td>Ben Okafor</td><td>Sales</td><td>79,450</td></tr>" +
        "<tr><td>Chloé Marin</td><td>Sales</td><td>91,000</td></tr>" +
        '</tbody></table><div class="gd-v-pager">1–3 of 12 <span>‹ ›</span></div></div>'
      );
    },

    lint: function () {
      return term(
        "📋 Documentation Lint Results\n" +
          dim("──────────────────────────────") +
          "  missing-docstring  [1 error(s)]\n" +
          "  " + s("er", "❌") + "  Station.refresh has no docstring\n" +
          "  style-mismatch  [1 warning(s)]\n" +
          "  " + s("wa", "⚠️") + "  parse_units looks Google-style\n" +
          s("er", "❌") + " 1 error(s), 1 warning(s)\n"
      );
    },

    spell: function () {
      return (
        '<div class="gd-v-prose"><p>Fetches the latest <u class="gd-v-sq">forcast</u> for a station. ' +
        'Readings <u class="gd-v-sq is-grammar">is</u> cached for an hour.</p>' +
        '<div class="gd-v-sugg"><s>forcast</s> → <b>forecast</b><em>spelling</em></div>' +
        '<div class="gd-v-sugg is-grammar"><s>Readings is</s> → <b>Readings are</b><em>grammar</em></div></div>'
      );
    },

    i18n: function () {
      var words = ["Search", "Rechercher", "Suchen", "Buscar", "Cerca", "Pesquisar", "検索", "검색", "搜索", "Поиск", "Szukaj", "Αναζήτηση"];
      return (
        '<div class="gd-v-langs">' +
        words.map(function (w, i) { return "<span" + (i === 0 ? ' class="on"' : "") + ">" + w + "</span>"; }).join("") +
        '<span class="more">+11 more</span></div>'
      );
    },

    keys: function () {
      return (
        '<div class="gd-v-keys">' +
        "<div>" + kbd("/") + "<span>Search</span></div>" +
        "<div>" + kbd("[") + kbd("]") + "<span>Previous / next page</span></div>" +
        "<div>" + kbd("d") + "<span>Dark mode</span></div>" +
        "<div>" + kbd("c") + "<span>Copy page as Markdown</span></div>" +
        "<div>" + kbd("u") + "<span>User Guide</span></div>" +
        "<div>" + kbd("?") + "<span>Every shortcut</span></div></div>"
      );
    },

    sections: function () {
      return win(
        '<div class="gd-v-navrow"><b>WeatherVault</b><span>Guide</span><span class="on">Recipes</span><span>Reference</span></div>' +
          '<div class="gd-v-cards3"><div><span>Plot a week</span>' + lns([90, 64]) + "</div><div><span>Cache results</span>" +
          lns([80, 70]) + "</div><div><span>Use in CI</span>" + lns([86, 52]) + "</div></div>",
        "recipes/index.html"
      );
    },

    seo: function () {
      return (
        '<div class="gd-v-serp"><span class="gd-v-serp-url">weathervault.dev › reference › forecast</span>' +
        '<span class="gd-v-serp-title">forecast() · WeatherVault</span>' +
        '<span class="gd-v-serp-desc">Get the weather forecast for a station. Fetches the latest model run…</span></div>' +
        '<div class="gd-v-checkrow">' +
        ["sitemap.xml", "robots.txt", "Canonical", "JSON-LD", "Meta tags"].map(function (t) {
          return '<span class="gd-v-chip is-ok">✓ ' + t + "</span>";
        }).join("") +
        "</div>"
      );
    },

    banner: function () {
      return (
        '<div class="gd-v-win">' + bar("weathervault.dev") +
        '<div class="gd-v-abanner">Version 2.0 is out. <u>See what’s new</u><span>×</span></div>' +
        '<div class="gd-v-navrow is-page"><b>WeatherVault</b><span>Guide</span><span>Reference</span></div>' +
        '<div class="gd-v-page">' + lns([58, 90, 74]) + "</div></div>"
      );
    },

    logos: function () {
      return (
        '<div class="gd-v-logos">' +
        '<div class="is-light"><img src="assets/logo.svg" alt=""></div>' +
        '<div class="is-dark"><img src="assets/logo-dark.svg" alt=""></div>' +
        '<code>logo.svg</code><code>logo-dark.svg</code></div>'
      );
    },

    diff: function () {
      return (
        code(
          s("del", '- def build(path, out="docs")') + "\n" +
            s("add", '+ def build(path, *, out="_site",') + "\n" +
            s("add", "+           clean=False)"),
          "build() · v0.9.0 → v1.0.0"
        ) +
        '<div class="gd-v-checkrow"><span class="gd-v-chip is-ok">+1 parameter</span>' +
        '<span class="gd-v-chip is-wa">default changed</span><span class="gd-v-chip is-er">now keyword-only</span></div>'
      );
    },

    autolink: function () {
      return (
        code(
          "    Returns\n    -------\n    " + s("gd-v-a", "Forecast") + "\n        The daily readings.",
          "forecast.py"
        ) +
        '<div class="gd-v-pop"><span class="gd-v-sub">class</span><b>Forecast</b>' + ln(90) + ln(60) + "</div>"
      );
    },

    submodules: function () {
      return (
        '<pre class="gd-v-tree">weathervault/\n' +
        "├─ __init__.py\n" +
        "├─ forecast.py      " + s("ok", "3 public") + "\n" +
        "├─ stations/\n" +
        "│  ├─ fetch.py      " + s("ok", "2 public") + "\n" +
        "│  └─ _cache.py     " + s("dim", "private") + "\n" +
        "└─ units.py         " + s("ok", "4 public") + "</pre>"
      );
    },

    markdown: function () {
      return (
        win(
          '<div class="gd-v-h">forecast()</div>' + lns([88, 70, 80]),
          "reference/forecast.html",
          "is-back"
        ) +
        '<span class="gd-v-copied">✓ Copied as Markdown</span>' +
        code("# forecast()\n\nGet the weather forecast\nfor a station.\n\n## Parameters", "", "is-front")
      );
    },

    scale: function () {
      var cells = "";
      for (var r = 0; r < 4; r++) {
        cells += "<tr>";
        for (var c = 0; c < 9; c++) cells += r === 0 ? "<th>col_" + (c + 1) + "</th>" : "<td>" + ((r * 7 + c * 3) % 10) + "." + c + "</td>";
        cells += "</tr>";
      }
      return (
        '<div class="gd-v-scale"><span class="gd-v-ghost"></span>' +
        '<div class="gd-v-scaled"><table class="gd-v-table">' + cells + "</table></div>" +
        '<span class="gd-v-chip is-accent">Scaled to 74%</span></div>'
      );
    },

    exec: function () {
      return (
        code(
          s("k", "import") + " polars " + s("k", "as") + " pl\n\n" +
            "df = pl.read_csv(" + s("s", '"readings.csv"') + ")\n" +
            "df.select(" + s("s", '"temp_c"') + ").mean()",
          "In [1]"
        ) +
        '<div class="gd-v-out"><span>Out [1]</span>temp_c · f64 · 7.8</div>'
      );
    },

    badges: function () {
      return (
        '<div class="gd-v-badges">' +
        '<div><b>Widget</b><span class="gd-v-chip is-ok">New in 0.3</span></div>' +
        '<div><b>render()</b><span class="gd-v-chip is-accent">Changed in 0.2</span></div>' +
        '<div><b>legacy_mode</b><span class="gd-v-chip is-er">Deprecated in 0.1</span></div>' +
        '<div class="gd-v-fence"><code>::: {.version-only versions=">=0.3"}</code><span>shows on 0.3 and later</span></div></div>'
      );
    },

    breaking: function () {
      return (
        '<div class="gd-v-alert"><div class="gd-v-alert-h"><b>⚠ 2 breaking changes</b><em>v0.9.0 → v1.0.0</em></div>' +
        "<div>" + s("er", "✗") + " <code>build()</code> lost its <code>path</code> parameter</div>" +
        "<div>" + s("er", "✗") + " <code>out</code> is now keyword-only</div>" +
        "<div>" + s("ok", "✓") + " 38 other symbols unchanged</div></div>"
      );
    },

    timeline: function () {
      var pts = [["v0.1", 12, ""], ["v0.3", 19, "+7"], ["v0.6", 27, "+8"], ["v0.9", 29, "+2"], ["v1.0", 31, "+3 −1"]];
      return (
        '<div class="gd-v-tl">' +
        pts.map(function (p) {
          return (
            '<div><em>' + p[2] + '</em><b style="height:' + Math.round((p[1] / 31) * 100) + '%"><span>' + p[1] +
            "</span></b><i>" + p[0] + "</i></div>"
          );
        }).join("") +
        '</div><div class="gd-v-cap">Public symbols per release</div>'
      );
    },

    evotable: function () {
      function cell(name, kind) { return '<td class="' + (kind || "") + '">' + (name ? "<code>" + name + "</code>" : "") + "</td>"; }
      return (
        '<table class="gd-v-evo"><thead><tr><th>#</th><th>v0.1.0</th><th>v0.3.0</th><th>v0.6.0</th><th>v1.0.0</th></tr></thead><tbody>' +
        "<tr><th>1</th>" + cell("project_path") + cell("project_path", "chg") + cell("project_path") + cell("project_path", "chg") + "</tr>" +
        "<tr><th>2</th>" + cell("output_dir") + cell("output_dir", "chg") + cell("watch", "mov") + cell("watch") + "</tr>" +
        "<tr><th>3</th>" + cell("") + cell("watch", "add") + cell("output_dir", "mov") + cell("output_dir", "chg") + "</tr>" +
        "<tr><th>4</th>" + cell("") + cell("") + cell("clean", "add") + cell("clean") + "</tr>" +
        "<tr><th>5</th>" + cell("") + cell("") + cell("") + cell("verbose", "add") + "</tr>" +
        "</tbody></table>"
      );
    },

    jsonld: function () {
      return code(
        s("dim", '&lt;script type="application/ld+json"&gt;') + "\n{\n" +
          "  " + s("s", '"@type"') + ": " + s("s", '"SoftwareSourceCode"') + ",\n" +
          "  " + s("s", '"name"') + ": " + s("s", '"weathervault"') + ",\n" +
          "  " + s("s", '"programmingLanguage"') + ": " + s("s", '"Python"') + ",\n" +
          "  " + s("s", '"codeRepository"') + ": " + s("s", '"https://github.com/…"') + "\n}",
        "reference/forecast.html"
      );
    },

    canonical: function () {
      return (
        '<div class="gd-v-canon"><div class="gd-v-urls"><code>/0.9/guide.html</code><code>/1.0/guide.html</code><code>/dev/guide.html</code></div>' +
        '<svg viewBox="0 0 60 90" preserveAspectRatio="none" aria-hidden="true"><path d="M0 15 C 30 15, 30 45, 60 45"/><path d="M0 45 L 60 45"/><path d="M0 75 C 30 75, 30 45, 60 45"/></svg>' +
        '<div class="gd-v-canon-main"><span class="gd-v-sub">rel="canonical"</span><code>/guide.html</code></div></div>'
      );
    },

    social: function () {
      return (
        '<div class="gd-v-chat"><span class="gd-v-av"></span><div class="gd-v-msg"><b>You</b> this does exactly what we need <u>weathervault.dev</u>' +
        '<div class="gd-v-unfurl"><div class="gd-v-unfurl-img"><b>WeatherVault</b><span>Forecasts in one call</span></div>' +
        '<div class="gd-v-unfurl-meta"><b>WeatherVault · Docs</b><em>weathervault.dev</em></div></div></div></div>'
      );
    },

    source: function () {
      return (
        '<div class="gd-v-sig is-card"><span>' + s("f", "forecast") + "(station, days=7)</span>" +
        '<span class="gd-v-chip is-accent">&lt;/&gt; source</span></div>' +
        '<div class="gd-v-gh"><div class="gd-v-gh-bar">weathervault / forecast.py <em>L42–L71</em></div>' +
        "<pre>" + s("dim", "42") + " " + s("k", "def") + " " + s("f", "forecast") + "(\n" +
        s("dim", "43") + "     station: str,\n" + s("dim", "44") + "     days: int = 7,</pre></div>"
      );
    },

    community: function () {
      var files = ["CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md", "LICENSE"];
      var pages = ["Contributing", "Code of Conduct", "Security", "License"];
      return (
        '<div class="gd-v-comm"><div class="gd-v-comm-files">' +
        files.map(function (f) { return "<code>" + f + "</code>"; }).join("") +
        '</div><span class="gd-v-comm-arrow">→</span><div class="gd-v-comm-pages">' +
        pages.map(function (p) { return "<span>" + p + "</span>"; }).join("") +
        "</div></div>"
      );
    },

    prpreview: function () {
      return (
        '<div class="gd-v-pr"><div class="gd-v-pr-h"><span class="gd-v-chip is-ok">Open</span><b>Add an hourly forecast</b><em>#128</em></div>' +
        '<div class="gd-v-pr-c"><span class="gd-v-bot">GA</span><div><b>github-actions</b> <em>bot</em>' +
        "<p>Docs preview for this pull request is ready</p><u>you.github.io/weathervault/pr-128</u></div></div>" +
        '<div class="gd-v-pr-check">' + s("ok", "✓") + " Build and deploy docs preview</div></div>"
      );
    },

    scss: function () {
      return (
        '<div class="gd-v-split">' +
        code(
          s("c", "// styles.scss") + "\n" +
            s("k", "$primary") + ": " + s("n", "#7c3aed") + ";\n" +
            s("k", "$link-color") + ": " + s("k", "$primary") + ";\n\n" +
            ".navbar {\n  " + s("k", "border-radius") + ": 0 0 12px 12px;\n}"
        ) +
        '<div class="gd-v-win is-purple">' + bar() + '<div class="gd-v-gnav"><b>WeatherVault</b></div>' +
        '<div class="gd-v-page">' + ln(60, "is-link") + lns([86, 70]) + ln(40, "is-link") + "</div></div></div>"
      );
    },

    blog: function () {
      function post(date, title, tag) {
        return (
          '<div class="gd-v-post"><em>' + date + "</em><b>" + title + '</b><span class="gd-v-chip">' + tag + "</span></div>"
        );
      }
      return win(
        '<div class="gd-v-h">Blog</div>' +
          post("Dec 2", "WeatherVault 1.0 is here", "release") +
          post("Nov 18", "Faster station lookups", "performance") +
          post("Oct 30", "Plotting a week of rain", "tutorial"),
        "blog/index.html"
      );
    },

    seealso: function () {
      return win(
        '<p class="gd-v-text">Pass the result to <a>plot_week()</a>, or read <a>Forecast.days</a> directly.</p>' +
          '<div class="gd-v-callout"><b>See also</b>' +
          "<div><a>Forecast</a> the daily readings</div><div><a>stations()</a> every known station</div></div>",
        "reference/forecast.html"
      );
    },

    video: function () {
      return (
        '<div class="gd-v-video"><span class="gd-v-bigplay"></span>' +
        '<div class="gd-v-vbar"><span class="gd-v-play"></span><span class="gd-v-track"><b style="width:35%"></b></span>' +
        "<em>1:24 / 4:02</em></div></div>"
      );
    },

    swatches: function () {
      var sw = [["#0b5cad", "Ocean"], ["#12a594", "Lagoon"], ["#f5a524", "Sun"], ["#e5484d", "Storm"], ["#7c3aed", "Dusk"], ["#1f2937", "Night"]];
      return (
        '<div class="gd-v-sw">' +
        sw.map(function (c) {
          return '<div><i style="background:' + c[0] + '"></i><b>' + c[1] + "</b><code>" + c[0] + "</code></div>";
        }).join("") +
        "</div>"
      );
    },

    annotate: function () {
      return (
        '<div class="gd-v-ann"><div class="gd-v-ann-day">' + photo("city-toronto-day") + '</div><div class="gd-v-ann-night">' + photo("city-toronto-night") + "</div>" +
        '<span class="gd-v-handle"></span>' +
        '<span class="gd-v-mk" style="left:45%;top:24%">1</span>' +
        '<span class="gd-v-mk" style="left:62%;top:60%">2</span>' +
        '<span class="gd-v-mk" style="left:75%;top:28%">3</span>' +
        '<span class="gd-v-tip is-left" style="left:45%;top:24%">First Canadian Place</span></div>'
      );
    },

    mcp: function () {
      return (
        '<div class="gd-v-split">' +
        code(
          s("dim", "@mcp.tool()") + "\n" + s("k", "def") + " " + s("f", "get_forecast") + "(\n    station: str\n) -> str:\n    " +
            s("s", '"""Today\'s forecast."""')
        ) +
        '<div class="gd-v-mcp"><span class="gd-v-sub">Tools</span><code>get_forecast</code><code>list_stations</code>' +
        '<span class="gd-v-sub">Resources</span><code>stations://all</code>' +
        '<span class="gd-v-sub">Prompts</span><code>plan_a_trip</code></div></div>'
      );
    },

    tabset: function () {
      return win(
        '<div class="gd-v-tabs"><span class="on">pip</span><span>uv</span><span>conda</span></div>' +
          '<pre class="gd-v-pre">pip install weathervault</pre>' +
          '<div class="gd-v-callout is-tip"><b>Tip</b>' + ln(88) + "</div>",
        "user-guide/install.html"
      );
    },

    links: function () {
      return term(
        cmd("great-docs check-links") +
          s("ok", "✓ 200") + "  /reference/forecast.html\n" +
          s("ok", "✓ 200") + "  docs.python.org/3/library/\n" +
          s("wa", "↪ 301") + "  pola.rs/api → docs.pola.rs/api\n" +
          s("er", "✗ 404") + "  example.com/old-guide\n" +
          dim("128 links checked · 1 broken")
      );
    },

    config: function () {
      return term(
        cmd("great-docs config") + ok("Wrote great-docs.yml") + "\n" +
          s("c", "# Every option, with what it does") + "\n" +
          s("k", "display_name") + ": WeatherVault\n" +
          s("c", "# navbar_style: sky") + "\n" +
          s("c", "# dark_mode_toggle: true") + "\n",
        "is-light"
      );
    },

    robots: function () {
      return code(
        s("k", "User-agent") + ": *\n" + s("k", "Allow") + ": /\n" + s("k", "Disallow") + ": /dev/\n\n" +
          s("k", "Sitemap") + ": https://weathervault.dev/sitemap.xml",
        "robots.txt"
      );
    },

    rebuild: function () {
      return (
        term(
          cmd("great-docs preview --watch") + ok("Serving the site") + dim("forecast.py changed, rebuilding") +
            bad("Build failed: unknown cross-reference") + s("wa", "↺") + " Still showing the last good build\n"
        ) + '<span class="gd-v-chip is-ok gd-v-float">✓ Site still up</span>'
      );
    },

    snapshot: function () {
      return (
        '<div class="gd-v-split is-snap"><div class="gd-v-snapfiles">' +
        ["0.8.json", "0.9.json", "1.0.json"].map(function (f) {
          return '<div class="gd-v-filerow">' + icon(IC.file) + "<code>api-snapshots/" + f + "</code></div>";
        }).join("") +
        "</div>" +
        code(
          "{\n  " + s("s", '"forecast"') + ": {\n    " + s("s", '"kind"') + ": " + s("s", '"function"') + ",\n    " +
            s("s", '"params"') + ": [\n      " + s("s", '"station"') + ",\n      " + s("s", '"days"') + "\n    ]\n  }\n}"
        ) +
        "</div>"
      );
    },

    static: function () {
      return win(
        '<div class="gd-v-hero"><b>Weather, in one call.</b><span>Get started</span></div>' +
          '<div class="gd-v-blocks"><i></i><i></i><i></i></div>',
        "weathervault.dev/landing.html"
      ) + '<span class="gd-v-chip is-accent gd-v-float">Your own HTML</span>';
    },

    members: function () {
      return (
        '<div class="gd-v-split">' +
        code(
          s("k", "reference") + ":\n  - " + s("k", "title") + ": Classes\n    " + s("k", "contents") + ":\n      - " +
            s("k", "name") + ": Station\n        " + s("k", "members") + ":\n          [fetch, refresh]",
          "great-docs.yml"
        ) +
        '<div class="gd-v-members"><span class="gd-v-sub">class Station</span><code>fetch()</code><code>refresh()</code>' +
        '<code class="is-out">_cache()</code><code class="is-out">debug_dump()</code></div></div>'
      );
    },

    navicons: function () {
      var items = [["rocket", "Get started"], ["book", "User Guide", true], ["terminal", "CLI"], ["cloud", "Forecasts"], ["map", "Stations"], ["settings", "Configuration"]];
      return (
        '<div class="gd-v-side">' +
        items.map(function (it) {
          return "<span" + (it[2] ? ' class="on"' : "") + ">" + icon(IC[it[0]]) + it[1] + "</span>";
        }).join("") +
        "</div>"
      );
    },

    verbose: function () {
      return term(
        cmd("great-docs build --verbose") +
          s("dim", "[ 0.0s]") + " Reading great-docs.yml\n" +
          s("dim", "[ 0.3s]") + " Found 42 public objects\n" +
          s("dim", "[ 0.9s]") + " Wrote 42 reference pages\n" +
          s("dim", "[ 1.2s]") + " Copied 12 user guide pages\n" +
          s("dim", "[ 1.4s]") + " Rendering with Quarto…\n"
      );
    },
  };

  // ── The card ─────────────────────────────────────────────────────────────────

  var card = document.createElement("div");
  card.className = "gd-fw-card";
  card.id = "gd-fw-card";
  card.setAttribute("role", "tooltip");
  card.hidden = true;
  card.innerHTML =
    '<div class="gd-fw-card-art" aria-hidden="true"></div>' +
    '<div class="gd-fw-card-body"><p class="gd-fw-card-title"></p><p class="gd-fw-card-desc"></p>' +
    '<p class="gd-fw-card-go" aria-hidden="true">Click to read the guide <span>→</span></p></div>';
  wall.appendChild(card);
  var art = card.querySelector(".gd-fw-card-art");
  var titleEl = card.querySelector(".gd-fw-card-title");
  var descEl = card.querySelector(".gd-fw-card-desc");
  var current = null;
  var cache = {};

  function show(link, x, y) {
    if (current && current !== link) current.removeAttribute("aria-describedby");
    current = link;
    var key = link.getAttribute("data-v");
    if (!(key in cache)) cache[key] = V[key] ? V[key]() : "";
    art.innerHTML = cache[key];
    art.setAttribute("data-v", key);
    titleEl.textContent = link.textContent.replace(/\u00AD/g, "");
    descEl.textContent = link.getAttribute("data-d") || "";
    link.setAttribute("aria-describedby", card.id);
    card.hidden = false;
    place(link, x, y);
  }

  function hide() {
    if (current) current.removeAttribute("aria-describedby");
    current = null;
    card.hidden = true;
  }

  // Put the card above the line of the link under the pointer (a link can wrap onto two
  // lines), centered on it but kept inside the wall, and below it when there's no room above
  function place(link, x, y) {
    var rects = link.getClientRects();
    var r = rects[0];
    if (y != null) {
      for (var i = 0; i < rects.length; i++) {
        if (y >= rects[i].top - 1 && y <= rects[i].bottom + 1) {
          r = rects[i];
          break;
        }
      }
    }
    var box = wall.getBoundingClientRect();
    var cw = card.offsetWidth;
    var ch = card.offsetHeight;
    var gap = 10;
    var mid = x != null && x >= r.left && x <= r.right ? (r.left + r.right) / 2 : r.left + r.width / 2;
    var left = Math.max(0, Math.min(box.width - cw, mid - box.left - cw / 2));
    var header = document.getElementById("quarto-header");
    var topLimit = header ? header.getBoundingClientRect().bottom : 0;
    var above = r.top - ch - gap >= topLimit + 6;
    card.classList.toggle("is-below", !above);
    card.style.left = left + "px";
    card.style.top = (above ? r.top - box.top - ch - gap : r.bottom - box.top + gap) + "px";
    card.style.setProperty("--gd-fw-caret", Math.max(18, Math.min(cw - 18, mid - box.left - left)) + "px");
  }

  wall.addEventListener("mouseover", function (e) {
    var link = e.target.closest(".gd-fw-link");
    if (link && link !== current) show(link, e.clientX, e.clientY);
  });
  wall.addEventListener("mouseout", function (e) {
    var link = e.target.closest(".gd-fw-link");
    if (link && link === current && !link.contains(e.relatedTarget)) hide();
  });
  wall.addEventListener("focusin", function (e) {
    var link = e.target.closest(".gd-fw-link");
    if (link) show(link);
  });
  wall.addEventListener("focusout", function (e) {
    if (e.target === current) hide();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && current) hide();
  });
  window.addEventListener("resize", hide);
})();
