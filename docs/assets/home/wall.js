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
    heart: '<path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/>',
    star: '<path d="M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 .294.904l-3.736 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.122 2.122 0 0 0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.122 2.122 0 0 0 1.597-1.16z"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    house: '<path d="M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"/><path d="M3 10a2 2 0 0 1 .709-1.528l7-5.999a2 2 0 0 1 2.582 0l7 5.999A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    bell: '<path d="M10.268 21a2 2 0 0 0 3.464 0"/><path d="M3.262 15.326A1 1 0 0 0 4 17h16a1 1 0 0 0 .74-1.673C19.41 13.956 18 12.499 18 8A6 6 0 0 0 6 8c0 4.499-1.411 5.956-2.738 7.326"/>',
    zap: '<path d="M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7a1 1 0 0 1 .78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z"/>',
    rain: '<path d="M4 14.899A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 2.5 8.242"/><path d="M16 14v6"/><path d="M8 14v6"/><path d="M12 16v6"/>',
    thermo: '<path d="M14 4v10.54a4 4 0 1 1-4 0V4a2 2 0 0 1 4 0Z"/>',
    wind: '<path d="M12.8 19.6A2 2 0 1 0 14 16H2"/><path d="M17.5 8a2.5 2.5 0 1 1 2 4H2"/><path d="M9.8 4.4A2 2 0 1 1 11 8H2"/>',
    umbrella: '<path d="M22 12a10.06 10.06 1 0 0-20 0Z"/><path d="M12 12v8a2 2 0 0 0 4 0"/><path d="M12 2v1"/>',
    snow: '<path d="m10 20-1.25-2.5L6 18"/><path d="M10 4 8.75 6.5 6 6"/><path d="m14 20 1.25-2.5L18 18"/><path d="m14 4 1.25 2.5L18 6"/><path d="m17 21-3-6h-4"/><path d="m17 3-3 6 1.5 3"/><path d="M2 12h6.5L10 9"/><path d="m20 10-1.5 2 1.5 2"/><path d="M22 12h-6.5L14 15"/><path d="m4 10 1.5 2L4 14"/><path d="m7 21 3-6-1.5-3"/><path d="m7 3 3 6h4"/>',
    code: '<path d="m16 18 6-6-6-6"/><path d="m8 6-6 6 6 6"/>',
    package: '<path d="M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73z"/><path d="M12 22V12"/><path d="m3.3 7 7.703 4.734a2 2 0 0 0 1.994 0L20.7 7"/><path d="m7.5 4.27 9 5.15"/>',
    bulb: '<path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5"/><path d="M9 18h6"/><path d="M10 22h4"/>',
    up: '<path d="m5 12 7-7 7 7"/><path d="M12 19V5"/>',
    menu: '<path d="M4 5h16"/><path d="M4 12h16"/><path d="M4 19h16"/>',
    mail: '<path d="m22 7-8.991 5.727a2 2 0 0 1-2.009 0L2 7"/><rect x="2" y="4" width="20" height="16" rx="2"/>',
  };

  // GitHub's own octicons, as the repository widget draws them
  function oct(d, evenodd) {
    return (
      '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path' + (evenodd ? ' fill-rule="evenodd"' : "") +
      ' d="' + d + '"/></svg>'
    );
  }
  var OCT = {
    mark: "M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z",
    star: "M8 .25a.75.75 0 01.673.418l1.882 3.815 4.21.612a.75.75 0 01.416 1.279l-3.046 2.97.719 4.192a.75.75 0 01-1.088.791L8 12.347l-3.766 1.98a.75.75 0 01-1.088-.79l.72-4.194L.818 6.374a.75.75 0 01.416-1.28l4.21-.611L7.327.668A.75.75 0 018 .25z",
    fork: "M5 3.25a.75.75 0 11-1.5 0 .75.75 0 011.5 0zm0 2.122a2.25 2.25 0 10-1.5 0v.878A2.25 2.25 0 005.75 8.5h1.5v2.128a2.251 2.251 0 101.5 0V8.5h1.5a2.25 2.25 0 002.25-2.25v-.878a2.25 2.25 0 10-1.5 0v.878a.75.75 0 01-.75.75h-4.5A.75.75 0 015 6.25v-.878zm3.75 7.378a.75.75 0 11-1.5 0 .75.75 0 011.5 0zm3-8.75a.75.75 0 100-1.5.75.75 0 000 1.5z",
    repo: "M2 2.5A2.5 2.5 0 014.5 0h8.75a.75.75 0 01.75.75v12.5a.75.75 0 01-.75.75h-2.5a.75.75 0 110-1.5h1.75v-2h-8a1 1 0 00-.714 1.7.75.75 0 01-1.072 1.05A2.495 2.495 0 012 11.5v-9zm10.5-1V9h-8c-.356 0-.694.074-1 .208V2.5a1 1 0 011-1h8zM5 12.25v3.25a.25.25 0 00.4.2l1.45-1.087a.25.25 0 01.3 0L8.6 15.7a.25.25 0 00.4-.2v-3.25a.25.25 0 00-.25-.25h-3.5a.25.25 0 00-.25.25z",
    issue: "M8 9.5a1.5 1.5 0 100-3 1.5 1.5 0 000 3zM8 0a8 8 0 100 16A8 8 0 008 0zM1.5 8a6.5 6.5 0 1113 0 6.5 6.5 0 01-13 0z",
    pr: "M7.177 3.073L9.573.677A.25.25 0 0110 .854v4.792a.25.25 0 01-.427.177L7.177 3.427a.25.25 0 010-.354zM3.75 2.5a.75.75 0 100 1.5.75.75 0 000-1.5zm-2.25.75a2.25 2.25 0 113 2.122v5.256a2.251 2.251 0 11-1.5 0V5.372A2.25 2.25 0 011.5 3.25zM11 2.5h-1V4h1a1 1 0 011 1v5.628a2.251 2.251 0 101.5 0V5A2.5 2.5 0 0011 2.5zm1 10.25a.75.75 0 111.5 0 .75.75 0 01-1.5 0zM3.75 12a.75.75 0 100 1.5.75.75 0 000-1.5z",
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

    hero: function () {
      function shield(k, v, c) {
        return '<span class="gd-v-shield"><i>' + k + '</i><b style="background:' + c + '">' + v + "</b></span>";
      }
      return win(
        '<div class="gd-v-herob"><span class="gd-v-logo">' + icon(IC.cloud) + "</span><b>WeatherVault</b>" +
          "<em>Weather data for Python, in one call.</em><div>" +
          shield("pypi", "v1.0.2", "#007ec6") + shield("python", "3.10+", "#3776ab") +
          shield("license", "MIT", "#97ca00") + shield("tests", "passing", "#44cc11") +
          "</div></div>" + ln(84),
        "weathervault.dev"
      );
    },

    sidebar: function () {
      function m(rest, head) { return "<code><mark>" + (head || "fore") + "</mark>" + rest + "</code>"; }
      return win(
        '<div class="gd-v-sbf"><div class="gd-v-sbf-side">' +
          '<div class="gd-v-search">' + icon(IC.search) + "fore<i></i><em>3 of 42</em></div>" +
          '<span class="gd-v-sub">Functions</span>' + m("cast()") +
          '<span class="gd-v-sub">Classes</span>' + m("cast", "Fore") + m("castDay", "Fore") +
          '</div><div class="gd-v-sbf-main"><div class="gd-v-h">Reference</div>' + lns([90, 76, 84, 58, 70]) + "</div></div>",
        "reference/index.html",
        "is-flush"
      );
    },

    responsive: function () {
      function dev(cls, side, lines, label) {
        return (
          '<div class="gd-v-dev ' + cls + '"><div class="gd-v-dev-screen"><span class="gd-v-dev-nav">' +
          (side ? "<b></b><i></i><i></i><i></i>" : "<b></b>" + icon(IC.menu)) + "</span>" +
          '<div class="gd-v-dev-body">' + (side ? '<div class="gd-v-dev-sb">' + lns([80, 60, 70, 50]) + "</div>" : "") +
          "<div>" + lns(lines) + "</div></div></div><em>" + label + "</em></div>"
        );
      }
      return (
        '<div class="gd-v-resp">' +
        dev("is-desk", true, [70, 95, 88, 60, 92, 75], "1440px") +
        dev("is-tab", false, [80, 96, 70, 90, 64], "768px") +
        dev("is-phone", false, [90, 70, 96, 60], "390px") +
        "</div>"
      );
    },

    stars: function () {
      function item(o, label, n, evenodd) {
        return "<span>" + (o ? oct(OCT[o], evenodd) : "") + label + (n ? "<em>" + n + "</em>" : "") + "</span>";
      }
      return win(
        '<div class="gd-v-navrow is-page"><b>WeatherVault</b><span>Guide</span><span>Reference</span>' +
          '<span class="gd-v-repo">' + oct(OCT.mark) + oct(OCT.star) + "1.2k" + oct(OCT.fork) + "86<i></i></span></div>" +
          lns([60, 88, 72, 80]) +
          '<div class="gd-v-repodrop">' +
          item("repo", "Repository") + item("issue", "Issues", "14", true) + item("pr", "Pull Requests", "5", true) +
          "<hr>" + item("star", "Add a Star", "1.2k") + item("fork", "Create a Fork", "86") +
          "</div>",
        "weathervault.dev",
        "is-flush"
      );
    },

    tooltips: function () {
      return (
        '<div class="gd-v-prose"><p>Daily highs follow a seasonal cycle <u class="gd-v-cite">(Wilks 2011)</u>, ' +
        "as the station records in Figure 2 show.</p>" +
        '<div class="gd-v-tippy">Wilks, D. S. 2011. <i>Statistical Methods in the Atmospheric Sciences</i>. ' +
        "3rd ed. Academic Press.</div></div>"
      );
    },

    metadata: function () {
      function sec(title, body) { return '<div><span class="gd-v-sub">' + title + "</span>" + body + "</div>"; }
      return (
        '<div class="gd-v-meta">' +
        sec("Links", "<a>View on PyPI</a><a>Browse source code</a><a>Report a bug</a>") +
        sec("Developers",
          '<div class="gd-v-dev-person"><span>AB</span><div><b>Ada Byrne</b><em>Author, maintainer</em>' +
          '<i class="gd-v-dev-links">' + oct(OCT.mark) + '<b class="gd-v-orcid">iD</b>' + icon(IC.mail) + "</i></div></div>") +
        sec("License", "MIT License<a>Full license</a>") +
        sec("Meta", "<span><em>Requires:</em> Python &gt;=3.10</span>") +
        "</div>"
      );
    },

    apca: function () {
      // Lc values from great_docs/contrast.py for each colour against white and black text
      var rows = [["#e8590c", "#fff", "white", 68, "black", 42], ["#f4b400", "#000", "black", 70, "white", 39],
        ["#38bdf8", "#000", "black", 62, "white", 46], ["#7c3aed", "#fff", "white", 83, "black", 27]];
      return (
        '<div class="gd-v-apca">' +
        rows.map(function (r) {
          return (
            '<div><span class="gd-v-apca-bar" style="background:' + r[0] + ";color:" + r[1] + '"><b>WeatherVault</b>Guide<span>API</span></span>' +
            "<code>" + r[0] + "</code><span><b>" + r[2] + " text, Lc " + r[3] + "</b><em>" + r[4] + " would be Lc " + r[5] + "</em></span></div>"
          );
        }).join("") +
        "</div>"
      );
    },

    favicon: function () {
      function fi(size, name) {
        return '<div><span class="gd-v-fav" style="--s:' + size + 'px">' + icon(IC.cloud) + "</span><code>" + name + "</code></div>";
      }
      return (
        '<div class="gd-v-tabstrip"><span class="on"><span class="gd-v-fav" style="--s:12px">' + icon(IC.cloud) + "</span>WeatherVault<i>×</i></span>" +
        "<span>" + icon(IC.file) + "New Tab</span></div>" +
        '<div class="gd-v-favs">' +
        fi(16, "favicon.ico") + fi(16, "16px PNG") + fi(24, "32px PNG") + fi(28, "favicon.svg") + fi(38, "Apple touch") +
        "</div>"
      );
    },

    copycode: function () {
      return (
        '<div class="gd-v-copywrap">' +
        code(
          s("k", "from") + " weathervault " + s("k", "import") + " forecast\n\n" +
            "week = " + s("f", "forecast") + "(" + s("s", '"Toronto"') + ", days=" + s("n", "7") + ")\n" +
            "week." + s("f", "plot") + "()"
        ) +
        '<span class="gd-v-copybtn">' + icon(IC.check) + '</span><span class="gd-v-copytip">Copied!</span></div>'
      );
    },

    inlineicons: function () {
      return (
        code(s("dim", "{{&lt; icon umbrella &gt;}}") + " Rain from 3 pm, so pack an umbrella.", "forecast.qmd") +
        '<p class="gd-v-iline">' + icon(IC.umbrella) + " Rain from 3 pm, so pack an umbrella.</p>" +
        '<div class="gd-v-isizes">' +
        [12, 16, 24, 32].map(function (n) { return '<span style="--s:' + n + 'px">' + icon(IC.star) + "<em>" + n + "</em></span>"; }).join("") +
        "</div>"
      );
    },

    lucide: function () {
      var names = ["cloud", "sun", "moon", "rain", "snow", "wind", "thermo", "umbrella", "zap", "map",
        "house", "book", "rocket", "heart", "star", "bell", "search", "code", "package", "bulb"];
      return (
        '<div class="gd-v-lucide">' +
        names.map(function (n) { return "<span" + (n === "rain" ? ' class="on"' : "") + ">" + icon(IC[n]) + "</span>"; }).join("") +
        '</div><div class="gd-v-lucide-foot"><code>cloud-rain</code><span class="gd-v-chip is-accent">1,941 icons, by name</span></div>'
      );
    },

    spdx: function () {
      function col(cls, title, items) {
        return '<div class="' + cls + '"><span class="gd-v-sub">' + title + "</span>" +
          items.map(function (i) { return "<span>" + i + "</span>"; }).join("") + "</div>";
      }
      return win(
        '<div class="gd-v-h">MIT License<span class="gd-v-chip">SPDX: MIT</span></div>' +
          '<div class="gd-v-lic">' +
          col("is-ok", "Permissions", ["Commercial use", "Modification", "Distribution", "Private use"]) +
          col("is-info", "Conditions", ["License and copyright notice"]) +
          col("is-er", "Limitations", ["Liability", "Warranty"]) +
          "</div>",
        "license.html"
      );
    },

    typelabels: function () {
      var items = [["Station", "class"], ["forecast()", "function"], ["Station.fetch()", "method"], ["StationError", "exception"],
        ["Units", "enum"], ["DEFAULT_DAYS", "constant"], ["Reading", "typealias"], ["Station.elevation", "property"]];
      return (
        '<div class="gd-v-tls">' +
        items.map(function (it) {
          return "<div><code>" + it[0] + '</code><span class="gd-v-olabel is-' + it[1] + '">' + it[1] + "</span></div>";
        }).join("") +
        "</div>"
      );
    },

    signatures: function () {
      function t(name) { return '<span class="gd-v-type">' + name + "</span>"; }
      return win(
        '<div class="gd-v-h">forecast()<span class="gd-v-olabel is-function">function</span></div>' +
          '<pre class="gd-v-sigblock">' + s("f", "forecast") + "(\n    " +
          "<b>station</b>: " + t("str") + ",\n    " +
          "<b>days</b>: " + t("int") + " = " + s("n", "7") + ",\n    " +
          "<b>units</b>: " + t("str") + " = " + s("s", '"metric"') + ",\n" +
          ") -&gt; " + t("Forecast") + "</pre>",
        "reference/forecast.html"
      );
    },

    head: function () {
      function tag(t) { return s("f", t); }
      return (
        code(
          "&lt;" + tag("head") + "&gt;\n  " +
            "&lt;" + tag("meta") + ' charset=' + s("s", '"utf-8"') + "&gt;\n  " +
            "&lt;" + tag("title") + "&gt;WeatherVault&lt;/" + tag("title") + "&gt;\n  " +
            "&lt;" + tag("link") + " rel=" + s("s", '"stylesheet"') + " href=" + s("s", '"styles.css"') + "&gt;\n" +
            s("add", "+ &lt;script defer src=\"https://plausible.io/js/script.js\"&gt;") + "\n" +
            s("add", "+ &lt;meta name=\"theme-color\" content=\"#2f6fde\"&gt;") + "\n" +
            "&lt;/" + tag("head") + "&gt;",
          "reference/forecast.html"
        ) + '<span class="gd-v-chip is-ok gd-v-float">+ include_in_header</span>'
      );
    },

    backtotop: function () {
      return win(
        lns([88, 72, 94, 60, 84, 78, 90, 52]) +
          '<div class="gd-v-pager is-nav"><span>← Quickstart</span><span>Configuration →</span></div>' +
          '<span class="gd-v-scroll"><i></i></span><span class="gd-v-totop">' + icon(IC.up) + "</span>",
        "user-guide/install.html"
      );
    },

    fast: function () {
      var lanes = [78, 64, 91, 70, 84, 58, 96, 73];
      return (
        '<div class="gd-v-term is-fast">' + bar() + "<pre>" + cmd("great-docs build --jobs auto") +
        dim("Rendering 960 pages in 16 groups with 8 Quarto processes") + "</pre>" +
        '<div class="gd-v-lanes">' +
        lanes.map(function (w, i) {
          return "<span><em>" + (i + 1) + '</em><i><b style="width:' + w + "%;animation-duration:" + (1.6 + (i % 4) * 0.45) + 's"></b></i></span>';
        }).join("") +
        "</div></div>"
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
    '<p class="gd-fw-card-go" aria-hidden="true"><a tabindex="-1"><span class="gd-fw-card-verb">Click</span>' +
    " to read the guide <span>→</span></a></p></div>";
  wall.appendChild(card);
  var art = card.querySelector(".gd-fw-card-art");
  var titleEl = card.querySelector(".gd-fw-card-title");
  var descEl = card.querySelector(".gd-fw-card-desc");
  var goEl = card.querySelector(".gd-fw-card-go a");
  var verbEl = card.querySelector(".gd-fw-card-verb");
  var current = null;
  var cache = {};
  // Touch has no hover, so a tap opens the card and the card's own link navigates
  var touch = false;

  function show(link, x, y) {
    if (current && current !== link) current.removeAttribute("aria-describedby");
    current = link;
    var key = link.getAttribute("data-v");
    if (!(key in cache)) cache[key] = V[key] ? V[key]() : "";
    art.innerHTML = cache[key];
    art.setAttribute("data-v", key);
    titleEl.textContent = link.textContent.replace(/\u00AD/g, "");
    descEl.textContent = link.getAttribute("data-d") || "";
    goEl.href = link.getAttribute("href");
    goEl.tabIndex = touch ? 0 : -1;
    goEl.parentNode.setAttribute("aria-hidden", touch ? "false" : "true");
    verbEl.textContent = touch ? "Tap" : "Click";
    card.classList.toggle("is-tapped", touch);
    link.setAttribute("aria-describedby", card.id);
    card.hidden = false;
    place(link, x, y);
  }

  function hide() {
    if (current) current.removeAttribute("aria-describedby");
    current = null;
    card.hidden = true;
    card.classList.remove("is-tapped");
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

  // A tap sends pointer events first, then emulated mouse and focus events, so the pointer
  // type is known before any of those arrive
  function note(e) {
    touch = e.pointerType !== "mouse";
  }
  wall.addEventListener("pointerover", note);
  document.addEventListener("pointerdown", note, true);

  wall.addEventListener("mouseover", function (e) {
    if (touch) return;
    var link = e.target.closest(".gd-fw-link");
    if (link && link !== current) show(link, e.clientX, e.clientY);
  });
  wall.addEventListener("mouseout", function (e) {
    if (touch) return;
    var link = e.target.closest(".gd-fw-link");
    if (link && link === current && !link.contains(e.relatedTarget)) hide();
  });
  wall.addEventListener("focusin", function (e) {
    if (touch) return;
    var link = e.target.closest(".gd-fw-link");
    if (link) show(link);
  });
  wall.addEventListener("focusout", function (e) {
    if (touch) return;
    if (e.target === current) hide();
  });
  // Tapping an item opens its card (or closes it, on a second tap) instead of navigating
  wall.addEventListener("click", function (e) {
    if (!touch) return;
    var link = e.target.closest(".gd-fw-link");
    if (!link) return;
    e.preventDefault();
    if (link === current) hide();
    else show(link, e.clientX, e.clientY);
  });
  document.addEventListener("click", function (e) {
    if (current && touch && !e.target.closest(".gd-fw-link, .gd-fw-card")) hide();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && current) hide();
  });
  // Phones fire resize as the address bar slides away on scroll, so only a width change counts
  var lastWidth = window.innerWidth;
  window.addEventListener("resize", function () {
    if (window.innerWidth === lastWidth) return;
    lastWidth = window.innerWidth;
    hide();
  });
})();
