/**
 * Interactive pieces of the Great Docs homepage (docs/index.qmd)
 *
 * Each section of the page has a plain HTML skeleton, and this script fills it in and
 * wires it up: the count-up stats, the gallery that writes a prompt for your agent,
 * the toolbox switcher, the live docstring editor, the reference tabs, the theme
 * playground, the views for people and agents and the terminal of check results.
 * Nothing here needs a library, and readers who prefer reduced motion get every
 * result straight away.
 */
(function () {
  "use strict";

  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function $(sel, root) {
    return (root || document).querySelector(sel);
  }
  function $$(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }
  function el(tag, attrs, html) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "class") node.className = attrs[k];
      else node.setAttribute(k, attrs[k]);
    });
    if (html != null) node.innerHTML = html;
    return node;
  }
  function esc(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // Run `fn` once, the first time `node` scrolls into view
  function onVisible(node, fn) {
    if (!node) return;
    if (!("IntersectionObserver" in window)) {
      fn();
      return;
    }
    var io = new IntersectionObserver(
      function (entries) {
        if (entries[0].isIntersecting) {
          io.disconnect();
          fn();
        }
      },
      { rootMargin: "0px 0px -15% 0px" }
    );
    io.observe(node);
  }

  // A row of tab buttons: one is selected at a time and the arrow keys move between them
  function tabs(buttons, onSelect) {
    function select(i, focus) {
      buttons.forEach(function (b, j) {
        b.setAttribute("aria-selected", i === j ? "true" : "false");
        b.tabIndex = i === j ? 0 : -1;
      });
      if (focus) buttons[i].focus();
      onSelect(i, buttons[i]);
    }
    buttons.forEach(function (b, i) {
      b.tabIndex = b.getAttribute("aria-selected") === "true" ? 0 : -1;
      b.addEventListener("click", function () {
        select(i, false);
      });
      b.addEventListener("keydown", function (e) {
        var n = buttons.length;
        var to = null;
        if (e.key === "ArrowRight" || e.key === "ArrowDown") to = (i + 1) % n;
        if (e.key === "ArrowLeft" || e.key === "ArrowUp") to = (i - 1 + n) % n;
        if (e.key === "Home") to = 0;
        if (e.key === "End") to = n - 1;
        if (to !== null) {
          e.preventDefault();
          select(to, true);
        }
      });
    });
    return select;
  }

  // ── Copy buttons ──────────────────────────────────────────────────────────────

  function copyText(btn, text) {
    var label = btn.getAttribute("data-label") || btn.textContent;
    btn.setAttribute("data-label", label);
    function done() {
      btn.textContent = "Copied";
      btn.classList.add("is-done");
      setTimeout(function () {
        btn.textContent = label;
        btn.classList.remove("is-done");
      }, 1600);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () {});
    } else {
      var ta = el("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand("copy");
        done();
      } catch (err) {}
      ta.remove();
    }
  }

  $$(".gd-home-copy").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var from = btn.getAttribute("data-copy-from");
      var text = from ? $(from).textContent : btn.getAttribute("data-copy");
      copyText(btn, text.replace(/\s+/g, " ").trim());
    });
  });

  // ── Stats that count up ───────────────────────────────────────────────────────

  var stats = $(".gd-home-stats");
  onVisible(stats, function () {
    if (reduced) return;
    $$("b[data-count]", stats).forEach(function (b, k) {
      var target = parseInt(b.getAttribute("data-count"), 10);
      var suffix = b.getAttribute("data-suffix") || "";
      var start = null;
      var dur = 1100 + k * 120;
      function frame(t) {
        if (start === null) start = t;
        var p = Math.min(1, (t - start) / dur);
        var eased = 1 - Math.pow(1 - p, 3);
        b.textContent = Math.round(target * eased).toLocaleString("en-US") + (p === 1 ? suffix : "");
        if (p < 1) requestAnimationFrame(frame);
      }
      b.textContent = "0";
      requestAnimationFrame(frame);
    });
  });

  // ── Show your agent a site you like ───────────────────────────────────────────

  var SITES = [
    {
      key: "edgecase",
      name: "EdgeCase",
      url: "https://rich-iannone.github.io/edgecase/",
      repo: "rich-iannone/edgecase",
      config: "great-docs.yml",
      index: "index.qmd",
      desc: "A graph library whose homepage is all motion: a network of nodes drifting behind the hero, stats that count up and an analysis you step through.",
      bring: [
        "the animated network behind the hero",
        "the stat tiles that count up",
        "the install pill beside the buttons",
        "the step-by-step analysis with highlighted code",
      ],
    },
    {
      key: "great-tables",
      name: "Great Tables",
      url: "https://posit-dev.github.io/great-tables/",
      repo: "posit-dev/great-tables",
      config: "great-docs.yml",
      index: "index.qmd",
      desc: "A magenta wordmark with table fragments floating behind it, and a table you build one layer at a time.",
      bring: [
        "the table fragments floating behind the wordmark",
        "the build-it-in-layers stepper",
        "the Examples gallery",
        "the Blog",
      ],
    },
    {
      key: "pointblank",
      name: "Pointblank",
      url: "https://posit-dev.github.io/pointblank/",
      repo: "posit-dev/pointblank",
      config: "great-docs.yml",
      index: "index.qmd",
      desc: "A validation report takes shape behind the hero, and the reference covers the Python API, the CLI and the MCP server.",
      bring: [
        "the validation report that builds behind the hero",
        "the one-part-at-a-time stepper",
        "the Demos section",
        "the CLI and MCP reference",
      ],
    },
    {
      key: "multimark",
      name: "multimark",
      url: "https://posit-dev.github.io/multimark/",
      repo: "posit-dev/multimark",
      config: "great-docs.yml",
      index: "index.qmd",
      desc: "Circuit traces run behind the hero, with the key numbers set under a gradient rule.",
      bring: ["the circuit-trace backdrop", "the stats under a gradient rule", "the CLI reference"],
    },
    {
      key: "nokap",
      name: "nokap",
      url: "https://posit-dev.github.io/nokap/",
      repo: "posit-dev/nokap",
      config: "great-docs.yml",
      index: "index.qmd",
      desc: "Viewfinder marks frame the hero and its mascot, and every page gets its own social card.",
      bring: ["the viewfinder marks around the hero", "a mascot in the hero", "the stat tiles", "the social cards"],
    },
    {
      key: "greenwood",
      name: "Greenwood",
      url: "https://rich-iannone.github.io/greenwood/",
      repo: "rich-iannone/greenwood",
      config: "python/great-docs.yml",
      index: "python/index.qmd",
      desc: "Survival curves behind a serif wordmark, a step-through analysis and separate references for Python and R.",
      bring: [
        "the curves behind the wordmark",
        "the serif wordmark",
        "the step-through analysis",
        "separate Python and R references",
      ],
    },
    {
      key: "whittaker",
      name: "Whittaker",
      url: "https://rich-iannone.github.io/whittaker/",
      repo: "rich-iannone/whittaker",
      config: "great-docs.yml",
      index: "index.qmd",
      desc: "Smooth curves behind an italic wordmark, with a Cookbook, Benchmarks and a six-step walkthrough.",
      bring: ["the curves behind the italic wordmark", "the six-step walkthrough", "the Cookbook", "the Benchmarks section"],
    },
    {
      key: "sweet-data",
      name: "Sweet Data",
      url: "https://rich-iannone.github.io/sweet-data/",
      repo: "rich-iannone/sweet-data",
      config: "docs/great-docs.yml",
      index: "docs/index.qmd",
      desc: "A terminal data viewer whose homepage plays a session of the viewer itself.",
      bring: ["the terminal session on the homepage", "the Demos section"],
    },
  ];

  function blob(site, path) {
    return "https://github.com/" + site.repo + "/blob/HEAD/" + path;
  }

  function joinList(items) {
    if (items.length < 2) return items.join("");
    return items.slice(0, -1).join(", ") + " and " + items[items.length - 1];
  }

  var gallery = $("#gd-home-gallery");
  if (gallery) {
    var row = $(".gd-home-sites", gallery);
    var shot = $$(".gd-home-brief-shot img", gallery);
    var nameEl = $(".gd-home-brief-name", gallery);
    var descEl = $(".gd-home-brief-desc", gallery);
    var chipsEl = $(".gd-home-chips", gallery);
    var pkgInput = $(".gd-home-pkg input", gallery);
    var promptEl = $("#gd-home-prompt");
    var linksEl = $(".gd-home-chat-links", gallery);
    var current = null;
    var picked = {};

    SITES.forEach(function (site) {
      var b = el(
        "button",
        { type: "button", role: "tab", "aria-selected": "false", "aria-label": site.name },
        '<img class="gd-only-light" src="assets/home/site-' + site.key + '.light.webp" alt="" loading="lazy">' +
          '<img class="gd-only-dark" src="assets/home/site-' + site.key + '.dark.webp" alt="" loading="lazy">' +
          "<span>" + esc(site.name) + "</span>"
      );
      b.className = "gd-home-site";
      row.appendChild(b);
    });

    function writePrompt() {
      var site = current;
      var pkg = pkgInput.value.trim();
      var who = pkg ? "<mark><code>" + esc(pkg) + "</code></mark>" : "our package";
      var chosen = site.bring.filter(function (_, i) {
        return picked[site.key][i];
      });
      var bring = chosen.length
        ? "Bring over <mark>" + esc(joinList(chosen)) + "</mark>"
        : "Bring over whatever suits us";
      promptEl.innerHTML =
        "We document " + who + " with Great Docs. Make our homepage look and feel like " +
        "<mark>" + esc(site.name) + "</mark>&rsquo;s (" + esc(site.url) + "). It&rsquo;s a " +
        "Great Docs site too, and its source is public: read " + esc(blob(site, site.config)) +
        " and " + esc(blob(site, site.index)) + " to see how it&rsquo;s done. " + bring +
        ", made about our package rather than copied. Then build the site, start the " +
        "preview and run <code>great-docs lint</code> and <code>great-docs check-links</code>.";
    }

    function showSite(i) {
      var site = SITES[i];
      current = site;
      if (!picked[site.key]) {
        picked[site.key] = site.bring.map(function (_, j) {
          return j < 2;
        });
      }
      shot[0].src = "assets/home/site-" + site.key + ".light.webp";
      shot[1].src = "assets/home/site-" + site.key + ".dark.webp";
      shot.forEach(function (img) {
        img.alt = "The homepage of " + site.name + ", built with Great Docs";
        // Restart the fade so the new picture eases in
        img.style.animation = "none";
        void img.offsetWidth;
        img.style.animation = "";
      });
      nameEl.innerHTML =
        esc(site.name) + '<a href="' + esc(site.url) + '">Visit the site</a>';
      descEl.textContent = site.desc;
      chipsEl.innerHTML = "";
      site.bring.forEach(function (label, j) {
        var c = el("button", {
          type: "button",
          class: "gd-home-chip",
          "aria-pressed": picked[site.key][j] ? "true" : "false",
        });
        c.textContent = label;
        c.addEventListener("click", function () {
          picked[site.key][j] = !picked[site.key][j];
          c.setAttribute("aria-pressed", picked[site.key][j] ? "true" : "false");
          writePrompt();
        });
        chipsEl.appendChild(c);
      });
      linksEl.innerHTML =
        '<a href="' + esc(site.url) + '">' + esc(site.name) + "</a>" +
        '<a href="' + esc(blob(site, site.config)) + '">' + esc(site.config) + "</a>" +
        '<a href="' + esc(blob(site, site.index)) + '">' + esc(site.index) + "</a>" +
        '<a href="' + esc(site.url) + 'llms.txt">llms.txt</a>';
      writePrompt();
    }

    pkgInput.addEventListener("input", function () {
      if (current) writePrompt();
    });
    tabs($$(".gd-home-site", row), showSite)(0, false);
  }

  // ── Ask for anything in the toolbox ───────────────────────────────────────────

  var asks = $(".gd-home-asks");
  if (asks) {
    var panels = $$(":scope > .gd-ask", asks);
    var list = el("div", { class: "gd-home-asks-list", role: "tablist", "aria-label": "Requests" });
    var bubble = el("p", { class: "gd-home-asks-bubble", "aria-live": "polite" });
    var stage = el("div", { class: "gd-home-asks-stage" });
    var typing = 0;

    panels.forEach(function (panel, i) {
      var tool = panel.getAttribute("data-tool");
      var guide = panel.getAttribute("data-guide");
      // Tools that aren't shortcodes say how they're written with a `made` attribute
      var custom = panel.getAttribute("data-made");
      var made = custom
        ? "<code>" + esc(custom) + "</code>"
        : tool === "mermaid"
          ? "a <code>{mermaid}</code> code block"
          : "<code>{{&lt; " + esc(tool) + " &gt;}}</code>";
      panel.insertBefore(
        el(
          "div",
          { class: "gd-home-ask-meta" },
          "<span><b>Made with</b>" + made + "</span>" +
            '<a href="user-guide/' + esc(guide) + '.html">How it works &rarr;</a>'
        ),
        panel.firstChild
      );
      panel.setAttribute("role", "tabpanel");
      stage.appendChild(panel);
      var b = el("button", { type: "button", role: "tab", "aria-selected": i === 0 ? "true" : "false" });
      b.textContent = panel.getAttribute("data-label");
      list.appendChild(b);
    });
    asks.appendChild(list);
    asks.appendChild(bubble);
    asks.appendChild(stage);

    function say(text) {
      var id = ++typing;
      if (reduced) {
        bubble.textContent = text;
        return;
      }
      var n = 0;
      function step() {
        if (id !== typing) return;
        n = Math.min(text.length, n + 2);
        bubble.innerHTML = esc(text.slice(0, n)) + (n < text.length ? '<span class="gd-home-caret"></span>' : "");
        if (n < text.length) setTimeout(step, 16);
      }
      step();
    }

    var firstAsk = true;
    tabs($$("button", list), function (i) {
      panels.forEach(function (p, j) {
        p.classList.toggle("is-active", i === j);
        p.setAttribute("aria-hidden", i === j ? "false" : "true");
      });
      var text = panels[i].getAttribute("data-ask");
      if (firstAsk) {
        firstAsk = false;
        bubble.textContent = text;
      } else {
        say(text);
      }
    })(0, false);
  }

  // ── Write a docstring, get a page ─────────────────────────────────────────────

  var SIG = [
    "def forecast(",
    "    station: str,",
    "    days: int = 7,",
    '    units: str = "metric",',
    ") -> Forecast:",
  ].join("\n");

  var SAMPLES = {
    numpy: [
      SIG,
      '    """',
      "    Get the weather forecast for a station.",
      "",
      "    Fetches the latest model run for `station` and",
      "    returns one reading per day, starting today.",
      "    Readings are cached for an hour, so calling this",
      "    often is cheap.",
      "",
      "    Parameters",
      "    ----------",
      "    station",
      '        The station\'s ICAO code, like `"CYYZ"` for',
      "        Toronto Pearson.",
      "    days",
      "        How many days to forecast, from 1 to 14.",
      "    units",
      '        Either `"metric"` or `"imperial"`.',
      "",
      "    Returns",
      "    -------",
      "    Forecast",
      "        The daily readings, ready to plot or print.",
      "",
      "    Examples",
      "    --------",
      '    >>> forecast("CYYZ", days=3)',
      '    """',
    ].join("\n"),
    google: [
      SIG,
      '    """Get the weather forecast for a station.',
      "",
      "    Fetches the latest model run for `station` and",
      "    returns one reading per day, starting today.",
      "    Readings are cached for an hour, so calling this",
      "    often is cheap.",
      "",
      "    Args:",
      "        station: The station's ICAO code, like",
      '            `"CYYZ"` for Toronto Pearson.',
      "        days: How many days to forecast, from 1",
      "            to 14.",
      '        units: Either `"metric"` or `"imperial"`.',

      "",
      "    Returns:",
      "        The daily readings, ready to plot or",
      "        print.",
      "",
      "    Examples:",
      '        >>> forecast("CYYZ", days=3)',
      '    """',
    ].join("\n"),
    sphinx: [
      SIG,
      '    """Get the weather forecast for a station.',
      "",
      "    Fetches the latest model run for ``station`` and",
      "    returns one reading per day, starting today.",
      "    Readings are cached for an hour, so calling this",
      "    often is cheap.",
      "",
      "    :param station: The station's ICAO code, like",
      '        ``"CYYZ"`` for Toronto Pearson.',
      "    :param days: How many days to forecast, from 1",
      "        to 14.",
      "    :param units: Either ``\"metric\"`` or",
      '        ``"imperial"``.',
      "    :returns: The daily readings, ready to plot or",
      "        print.",
      "",
      "    .. code-block:: python",
      "",
      '        forecast("CYYZ", days=3)',
      '    """',
    ].join("\n"),
  };

  // Split `s` at top-level commas, ignoring any inside brackets or quotes
  function splitTop(s) {
    var out = [];
    var depth = 0;
    var quote = null;
    var cur = "";
    for (var i = 0; i < s.length; i++) {
      var ch = s[i];
      if (quote) {
        if (ch === quote && s[i - 1] !== "\\") quote = null;
      } else if (ch === '"' || ch === "'") quote = ch;
      else if ("([{".indexOf(ch) >= 0) depth++;
      else if (")]}".indexOf(ch) >= 0) depth--;
      else if (ch === "," && depth === 0) {
        out.push(cur);
        cur = "";
        continue;
      }
      cur += ch;
    }
    if (cur.trim()) out.push(cur);
    return out.map(function (x) {
      return x.trim();
    });
  }

  function parseSignature(src) {
    var m = /def\s+([A-Za-z_]\w*)\s*\(/.exec(src);
    if (!m) return null;
    var i = m.index + m[0].length;
    var depth = 1;
    var start = i;
    while (i < src.length && depth > 0) {
      if (src[i] === "(") depth++;
      if (src[i] === ")") depth--;
      i++;
    }
    var params = splitTop(src.slice(start, i - 1))
      .filter(function (p) {
        return p && p !== "self" && p !== "cls" && p !== "*" && p !== "/";
      })
      .map(function (p) {
        var eq = p.indexOf("=");
        var head = eq >= 0 ? p.slice(0, eq) : p;
        var colon = head.indexOf(":");
        return {
          name: (colon >= 0 ? head.slice(0, colon) : head).trim(),
          ann: colon >= 0 ? head.slice(colon + 1).trim() : "",
          def: eq >= 0 ? p.slice(eq + 1).trim() : null,
        };
      });
    var rest = src.slice(i);
    var ret = /^\s*->\s*([^:]+?)\s*:/.exec(rest);
    return { name: m[1], params: params, ret: ret ? ret[1] : "", after: rest };
  }

  function dedent(lines) {
    var min = Infinity;
    lines.forEach(function (l) {
      if (l.trim()) min = Math.min(min, l.match(/^ */)[0].length);
    });
    if (min === Infinity) min = 0;
    return lines.map(function (l) {
      return l.slice(min);
    });
  }

  function extractDocstring(after) {
    var m = /("""|''')/.exec(after);
    if (!m) return null;
    var body = after.slice(m.index + 3);
    var end = body.indexOf(m[1]);
    if (end >= 0) body = body.slice(0, end);
    var lines = body.split("\n");
    var first = lines.shift();
    lines = dedent(lines);
    if (first.trim()) lines.unshift(first.trim());
    while (lines.length && !lines[0].trim()) lines.shift();
    while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
    return lines;
  }

  function detectStyle(lines) {
    var text = lines.join("\n");
    if (/^\s*-{3,}\s*$/m.test(text)) return "numpy";
    if (/^\s*:(param|returns?|rtype|type|raises)\b/m.test(text)) return "sphinx";
    if (/^(Args|Arguments|Parameters|Returns|Examples|Raises|Yields):\s*$/m.test(text)) return "google";
    return null;
  }

  // Leading paragraphs: the first is the summary, the rest are the description
  function splitIntro(lines) {
    var paras = [];
    var cur = [];
    lines.forEach(function (l) {
      if (l.trim()) cur.push(l.trim());
      else if (cur.length) {
        paras.push(cur.join(" "));
        cur = [];
      }
    });
    if (cur.length) paras.push(cur.join(" "));
    return { summary: paras.shift() || "", desc: paras };
  }

  // Entries of a section: a line at the section's own indent starts one, and the
  // lines indented under it continue it
  function entries(lines) {
    var out = [];
    lines.forEach(function (l) {
      if (!l.trim()) return;
      if (/^\S/.test(l) || !out.length) out.push({ head: l.trim(), body: [] });
      else out[out.length - 1].body.push(l.trim());
    });
    return out;
  }

  function parseDocstring(lines) {
    var style = detectStyle(lines);
    var doc = { style: style, summary: "", desc: [], params: {}, ptypes: {}, returns: null, examples: "" };
    var intro = [];
    var i;

    if (style === "numpy") {
      var sections = {};
      var name = null;
      for (i = 0; i < lines.length; i++) {
        if (lines[i + 1] !== undefined && /^\s*-{3,}\s*$/.test(lines[i + 1]) && lines[i].trim()) {
          name = lines[i].trim().toLowerCase();
          sections[name] = [];
          i++;
        } else if (name) sections[name].push(lines[i]);
        else intro.push(lines[i]);
      }
      entries(dedent(sections.parameters || [])).forEach(function (e) {
        var parts = e.head.split(/\s*:\s*/);
        doc.params[parts[0]] = e.body.join(" ");
        if (parts[1]) doc.ptypes[parts[0]] = parts[1];
      });
      var r = entries(dedent(sections.returns || []))[0];
      if (r) {
        var rp = r.head.split(/\s*:\s*/);
        doc.returns = { type: rp[1] || rp[0], desc: r.body.join(" ") };
      }
      doc.examples = dedent(sections.examples || []).join("\n").trim();
    } else if (style === "google") {
      var gs = {};
      var gname = null;
      lines.forEach(function (l) {
        var h = /^(\w[\w ]*):\s*$/.exec(l);
        if (h) {
          gname = h[1].toLowerCase();
          gs[gname] = [];
        } else if (gname) gs[gname].push(l);
        else intro.push(l);
      });
      entries(dedent(gs.args || gs.arguments || gs.parameters || [])).forEach(function (e) {
        var m = /^(\*{0,2}\w+)\s*(?:\(([^)]*)\))?\s*:\s*(.*)$/.exec(e.head);
        if (!m) return;
        doc.params[m[1]] = [m[3]].concat(e.body).join(" ").trim();
        if (m[2]) doc.ptypes[m[1]] = m[2];
      });
      var gr = dedent(gs.returns || []).join(" ").trim();
      if (gr) {
        var gm = /^([\w\[\]., |]+):\s+(.*)$/.exec(gr);
        doc.returns = gm ? { type: gm[1], desc: gm[2] } : { type: "", desc: gr };
      }
      doc.examples = dedent(gs.examples || gs.example || []).join("\n").trim();
    } else if (style === "sphinx") {
      var field = null;
      var inCode = false;
      var code = [];
      lines.forEach(function (l) {
        var f = /^:(\w+)\s*([^:]*):\s*(.*)$/.exec(l);
        if (/^\.\. code-block::/.test(l.trim())) {
          inCode = true;
          field = null;
          return;
        }
        if (inCode) {
          code.push(l);
          return;
        }
        if (f) {
          field = { kind: f[1], arg: f[2].trim(), text: [f[3]] };
          if (field.kind === "param") doc.params[field.arg] = "";
          finish();
        } else if (field && /^\s+\S/.test(l)) {
          field.text.push(l.trim());
          finish();
        } else {
          field = null;
          intro.push(l);
        }
      });
      function finish() {
        var t = field.text.join(" ").trim();
        if (field.kind === "param") doc.params[field.arg] = t;
        else if (field.kind === "type") doc.ptypes[field.arg] = t;
        else if (/^returns?$/.test(field.kind)) doc.returns = { type: (doc.returns || {}).type || "", desc: t };
        else if (field.kind === "rtype") doc.returns = { type: t, desc: (doc.returns || {}).desc || "" };
      }
      doc.examples = dedent(code).join("\n").trim();
    } else {
      intro = lines;
    }

    var parts = splitIntro(intro);
    doc.summary = parts.summary;
    doc.desc = parts.desc;
    return doc;
  }

  function inline(s) {
    return esc(s)
      .replace(/``([^`]+)``|`([^`]+)`/g, function (_, a, b) {
        return "<code>" + (a || b) + "</code>";
      })
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>");
  }

  // Color a value the way Pandoc colors Python
  function value(v) {
    if (/^(None)$/.test(v)) return '<span class="cn">' + v + "</span>";
    if (/^(True|False)$/.test(v)) return '<span class="bn">' + v + "</span>";
    if (/^-?\d/.test(v)) return '<span class="dv">' + esc(v) + "</span>";
    if (/^["']/.test(v)) return '<span class="st">' + esc(v) + "</span>";
    return esc(v);
  }

  function pyCode(src) {
    return esc(src).replace(
      /(&quot;[^&]*?&quot;|'[^']*')|\b(\d+)\b|^(&gt;&gt;&gt;)|\b([a-z_]\w*)(?=\()/gm,
      function (m, str, num, prompt, fn) {
        if (str) return '<span class="st">' + str + "</span>";
        if (num) return '<span class="dv">' + num + "</span>";
        if (prompt) return '<span class="op">' + prompt + "</span>";
        return '<span class="fu">' + fn + "</span>";
      }
    );
  }

  // Pandoc wraps every line of a code block in a span that starts with an anchor, and the
  // signature styles look for that anchor to tell a wrapped signature from overloads
  function codeLines(lines) {
    return lines
      .map(function (l) {
        return '<span><a aria-hidden="true" tabindex="-1"></a>' + l + "</span>";
      })
      .join("\n");
  }

  function renderPage(src) {
    var sig = parseSignature(src);
    if (!sig) {
      return { html: '<p class="gd-home-pc-empty">Write a <code>def</code> and its docstring to see its page.</p>' };
    }
    var lines = extractDocstring(sig.after) || [];
    var doc = parseDocstring(lines);
    var html = [];

    html.push(
      '<p class="gd-home-pc-title"><span class="doc-object-name doc-function doc-label doc-label-function">' +
        esc(sig.name) + "()</span></p>"
    );
    if (doc.summary) html.push('<div class="doc-subject"><p>' + inline(doc.summary) + "</p></div>");
    html.push('<div class="doc-usage-source"><p>Usage</p><p><a href="#gd-home-docpage">Source</a></p></div>');

    var sigLines = ['<span class="fu">' + esc(sig.name) + "</span>("];
    sig.params.forEach(function (p) {
      sigLines.push(
        '    <span class="va">' + esc(p.name) + "</span>" +
          (p.def !== null ? '<span class="op">=</span>' + value(p.def) : "") + ","
      );
    });
    sigLines.push(")");
    html.push(
      '<div class="doc-signature doc-function"><div class="sourceCode"><pre class="sourceCode pythonsignature">' +
        '<code class="sourceCode pythonsignature">' + codeLines(sigLines) + "</code></pre></div></div>"
    );

    if (doc.desc.length) {
      html.push(
        '<div class="doc-text">' +
          doc.desc.map(function (p) {
            return "<p>" + inline(p) + "</p>";
          }).join("") +
          "</div>"
      );
    }

    if (sig.params.length) {
      var items = sig.params.map(function (p) {
        var ann = p.ann || doc.ptypes[p.name] || "";
        var dt =
          '<span class="doc-parameter-name">' + esc(p.name) + "</span>" +
          (ann
            ? '<span class="doc-parameter-annotation-sep">:</span> <span class="doc-parameter-annotation">' +
              esc(ann) + "</span>"
            : "") +
          (p.def !== null
            ? ' <span class="doc-parameter-default-sep op">=</span> <span class="doc-parameter-default">' +
              value(p.def) + "</span>"
            : "");
        var d = doc.params[p.name];
        var dd = d ? "<p>" + inline(d) + "</p>" : '<p class="gd-home-pc-empty">Not described in the docstring yet.</p>';
        return "<dt><code>" + dt + "</code></dt><dd>" + dd + "</dd>";
      });
      html.push(
        '<section class="doc-parameters"><p class="gd-home-pc-h2">Parameters</p>' +
          '<div class="doc-definition-items"><dl>' + items.join("") + "</dl></div></section>"
      );
    }

    var rtype = sig.ret || (doc.returns && doc.returns.type) || "";
    if (doc.returns || sig.ret) {
      html.push(
        '<section class="doc-returns"><p class="gd-home-pc-h2">Returns</p><div class="doc-definition-items"><dl>' +
          '<dt><code><span class="doc-parameter-annotation">' + esc(rtype) + "</span></code></dt>" +
          "<dd><p>" + inline((doc.returns && doc.returns.desc) || "") + "</p></dd></dl></div></section>"
      );
    }

    if (doc.examples) {
      html.push(
        '<section class="doc-examples"><p class="gd-home-pc-h2">Examples</p>' +
          '<div class="sourceCode"><pre class="sourceCode python"><code class="sourceCode python">' +
          codeLines(pyCode(doc.examples).split("\n")) + "</code></pre></div></section>"
      );
    }
    return { html: html.join(""), style: doc.style };
  }

  // Color the Python in the editor, with the docstring's section markers picked out
  function highlightPython(src) {
    var out = "";
    var re =
      /("""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$))|(#.*)|("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')|\b(def|class)(\s+)([A-Za-z_]\w*)|\b(return|import|from|as|if|else|elif|for|in|async|await|with|None|True|False)\b|\b(\d+(?:\.\d+)?)\b|\b(str|int|float|bool|list|dict|tuple|Forecast)\b/g;
    var last = 0;
    var m;
    while ((m = re.exec(src))) {
      out += esc(src.slice(last, m.index));
      if (m[1]) {
        out +=
          '<span class="d">' +
          esc(m[1]).replace(
            /^(\s*)((?:Parameters|Returns|Examples|Raises|Notes|Args|Arguments|Yields)\s*:?|-{3,}|:\w+(?: \w+)?:|\.\. code-block::|&gt;&gt;&gt;)/gm,
            '$1<span class="dh">$2</span>'
          ) +
          "</span>";
      } else if (m[2]) out += '<span class="d">' + esc(m[2]) + "</span>";
      else if (m[3]) out += '<span class="s">' + esc(m[3]) + "</span>";
      else if (m[4]) out += '<span class="k">' + m[4] + "</span>" + m[5] + '<span class="f">' + m[6] + "</span>";
      else if (m[7]) out += '<span class="k">' + m[7] + "</span>";
      else if (m[8]) out += '<span class="n">' + m[8] + "</span>";
      else if (m[9]) out += '<span class="t">' + m[9] + "</span>";
      last = re.lastIndex;
    }
    out += esc(src.slice(last));
    // A trailing newline needs a character after it, or the overlay is a line short
    return out + "\n ";
  }

  var docpage = $("#gd-home-docpage");
  if (docpage) {
    var ta = $("textarea", docpage);
    var hl = $(".gd-home-editor-hl", docpage);
    var hlCode = $("code", hl);
    var body = $(".gd-home-pagecard-body", docpage);
    var bar = $(".gd-home-pagecard-bar", docpage);
    var styleTag = el("b");
    bar.appendChild(styleTag);
    var styleNames = { numpy: "NumPy style", google: "Google style", sphinx: "Sphinx style" };
    var pending = null;

    function update() {
      hlCode.innerHTML = highlightPython(ta.value);
      cancelAnimationFrame(pending);
      pending = requestAnimationFrame(function () {
        var page = renderPage(ta.value);
        body.innerHTML = page.html;
        styleTag.textContent = page.style ? styleNames[page.style] : "";
      });
    }
    ta.addEventListener("input", update);
    ta.addEventListener("scroll", function () {
      hl.scrollTop = ta.scrollTop;
      hl.scrollLeft = ta.scrollLeft;
    });
    // Tab inserts spaces rather than leaving the editor; Escape then Tab still leaves
    var escaped = false;
    ta.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        escaped = true;
        return;
      }
      if (e.key === "Tab" && !e.shiftKey && !escaped) {
        e.preventDefault();
        var s = ta.selectionStart;
        ta.setRangeText("    ", s, ta.selectionEnd, "end");
        update();
      }
      escaped = false;
    });
    tabs($$(".gd-home-editor-tabs button", docpage), function (_, b) {
      ta.value = SAMPLES[b.getAttribute("data-style")];
      ta.scrollTop = 0;
      update();
    })(0, false);
  }

  // ── Reference tabs ────────────────────────────────────────────────────────────

  var surfaces = $("#gd-home-surfaces");
  if (surfaces) {
    tabs($$(".gd-home-seg button", surfaces), function (_, b) {
      var key = b.getAttribute("data-surface");
      $$(".gd-home-surface", surfaces).forEach(function (s) {
        s.classList.toggle("is-active", s.getAttribute("data-surface") === key);
      });
    });
  }

  // ── Make it yours in a line ───────────────────────────────────────────────────

  var PRESETS = ["sky", "peach", "prism", "lilac", "slate", "honey", "dusk", "mint"];
  var BANNERS = [
    { key: "off", label: "Off" },
    { key: "info", label: "Info", bg: "#0d6efd", fg: "#ffffff" },
    { key: "success", label: "Success", bg: "#198754", fg: "#ffffff" },
    { key: "warning", label: "Warning", bg: "#ffc107", fg: "#000000" },
    { key: "danger", label: "Danger", bg: "#dc3545", fg: "#ffffff" },
    { key: "gradient", label: "Gradient" },
  ];
  var BANNER_TEXT = "Version 2.0 is out. See what's new";

  var theme = $("#gd-home-theme");
  if (theme) {
    var state = { navbar: "sky", glow: "lilac", banner: "off" };
    var mockNav = $(".gd-home-mock-nav", theme);
    var mockGlow = $(".gd-home-mock-glow", theme);
    var mockBanner = $(".gd-home-mock-banner", theme);
    var yaml = $(".gd-home-yaml code", theme);
    var applyBtn = $("[data-apply]", theme);
    var resetBtn = $("[data-reset]", theme);
    var original = null;
    var liveBanner = null;
    var lastYaml = [];

    function swatchRow(key, options) {
      var rowEl = $('.gd-home-swatches[data-key="' + key + '"]', theme);
      rowEl.setAttribute("role", "radiogroup");
      rowEl.setAttribute("aria-label", rowEl.previousElementSibling.textContent);
      var buttons = options.map(function (o) {
        var b = el("button", {
          type: "button",
          class: "gd-home-swatch",
          role: "radio",
          "aria-label": o.label,
          title: o.label,
        });
        if (o.preset) b.innerHTML = '<i class="gd-gradient-' + o.preset + '"></i>';
        else if (o.bg) b.innerHTML = '<i style="background:' + o.bg + '"></i>';
        else if (o.key === "gradient") b.innerHTML = '<i class="gd-gradient-prism"></i>';
        else b.innerHTML = '<i class="is-none"></i>';
        rowEl.appendChild(b);
        return b;
      });
      var shown = el("span", { class: "gd-home-theme-value" });
      rowEl.previousElementSibling.appendChild(shown);
      function mark() {
        buttons.forEach(function (b, i) {
          var on = options[i].key === state[key];
          b.setAttribute("aria-checked", on ? "true" : "false");
          b.tabIndex = on ? 0 : -1;
          if (on) shown.textContent = options[i].label;
        });
      }
      buttons.forEach(function (b, i) {
        b.addEventListener("click", function () {
          state[key] = options[i].key;
          mark();
          draw();
        });
        b.addEventListener("keydown", function (e) {
          var n = buttons.length;
          var to = null;
          if (e.key === "ArrowRight" || e.key === "ArrowDown") to = (i + 1) % n;
          if (e.key === "ArrowLeft" || e.key === "ArrowUp") to = (i - 1 + n) % n;
          if (to !== null) {
            e.preventDefault();
            buttons[to].focus();
            buttons[to].click();
          }
        });
      });
      mark();
    }

    function presetOptions() {
      return [{ key: "none", label: "None" }].concat(
        PRESETS.map(function (p) {
          return { key: p, label: p[0].toUpperCase() + p.slice(1), preset: p };
        })
      );
    }

    function stripGradients(node) {
      node.className = node.className.replace(/\bgd-gradient-\w+\b/g, "").trim();
    }

    function bannerStyle() {
      return state.navbar !== "none" ? state.navbar : "prism";
    }

    function styleBanner(node, base) {
      var b = BANNERS.filter(function (x) {
        return x.key === state.banner;
      })[0];
      var type = b.bg ? b.key : "info";
      node.className = (base ? base + " " : "") + "gd-announcement-banner gd-announcement-" + type;
      if (b.key === "gradient") {
        node.className += " gd-gradient-" + bannerStyle();
        node.style.background = "";
        node.style.color = "";
      } else {
        node.style.background = b.bg || "";
        node.style.color = b.fg || "";
      }
    }

    function yamlLines() {
      var out = [];
      if (state.navbar !== "none") out.push('<span class="k">navbar_style:</span> <span class="v">' + state.navbar + "</span>");
      if (state.glow !== "none") out.push('<span class="k">content_style:</span> <span class="v">' + state.glow + "</span>");
      if (state.banner !== "off") {
        out.push('<span class="k">announcement:</span>');
        out.push('  <span class="k">content:</span> <span class="v">"' + BANNER_TEXT + '"</span>');
        if (state.banner === "gradient") {
          out.push('  <span class="k">style:</span> <span class="v">' + bannerStyle() + "</span>");
        } else {
          out.push('  <span class="k">type:</span> <span class="v">' + state.banner + "</span>");
        }
        out.push('  <span class="k">url:</span> <span class="v">changelog.html</span>');
      }
      if (!out.length) out.push('<span class="c"># the defaults: a plain navbar and no glow</span>');
      return out;
    }

    function draw() {
      stripGradients(mockNav);
      if (state.navbar !== "none") mockNav.classList.add("gd-gradient-" + state.navbar);
      mockGlow.className = "gd-home-mock-glow" + (state.glow !== "none" ? " gd-content-glow-" + state.glow : "");
      mockBanner.hidden = state.banner === "off";
      if (state.banner !== "off") styleBanner(mockBanner, "gd-home-mock-banner");

      var lines = yamlLines();
      yaml.innerHTML = lines
        .map(function (l) {
          return lastYaml.indexOf(l) < 0 && lastYaml.length ? '<span class="is-new">' + l + "</span>" : l;
        })
        .join("\n");
      lastYaml = lines;
      if (original) applyToPage();
    }

    function applyToPage() {
      var navbar = $(".navbar");
      if (!original) {
        var glowNow = $(".gd-content-glow");
        original = {
          navbar: navbar ? navbar.className : "",
          glow: glowNow ? glowNow.className : null,
        };
      }
      if (navbar) {
        stripGradients(navbar);
        if (state.navbar !== "none") navbar.classList.add("gd-gradient-" + state.navbar);
      }
      var glow = $(".gd-content-glow");
      if (!glow && state.glow !== "none") {
        glow = el("div", { class: "gd-content-glow" });
        for (var i = 1; i <= 3; i++) glow.appendChild(el("div", { class: "gd-glow-pulse gd-glow-pulse-" + i }));
        document.body.appendChild(glow);
      }
      if (glow) {
        glow.className = "gd-content-glow" + (state.glow !== "none" ? " gd-content-glow-" + state.glow : "");
        glow.style.display = state.glow === "none" ? "none" : "";
      }
      if (state.banner === "off") {
        if (liveBanner) liveBanner.remove();
        liveBanner = null;
      } else {
        if (!liveBanner) {
          liveBanner = el("div", { role: "status" });
          liveBanner.innerHTML = '<a href="changelog.html" style="color:inherit;text-decoration:underline;">' + BANNER_TEXT + "</a>";
          // Same spot as the real banner: first thing in the fixed header
          var header = $("#quarto-header");
          if (header) header.insertBefore(liveBanner, header.firstChild);
          else document.body.insertBefore(liveBanner, document.body.firstChild);
        }
        styleBanner(liveBanner);
        liveBanner.style.cssText += "text-align:center;padding:8px 40px;font-size:0.92em;position:relative;";
      }
      padForBanner();
      resetBtn.hidden = false;
      applyBtn.textContent = "Showing on this page";
    }

    // The header is fixed, so the page needs to move down by the banner's height
    var basePad = null;
    function padForBanner() {
      if (basePad === null) basePad = document.body.style.paddingTop;
      document.body.style.paddingTop = basePad;
      if (!liveBanner) return;
      var pad = parseFloat(window.getComputedStyle(document.body).paddingTop) || 0;
      document.body.style.paddingTop = pad + liveBanner.offsetHeight + "px";
    }

    function reset() {
      var navbar = $(".navbar");
      if (original && navbar) navbar.className = original.navbar;
      var glow = $(".gd-content-glow");
      if (glow) {
        if (original && original.glow) {
          glow.className = original.glow;
          glow.style.display = "";
        } else glow.remove();
      }
      if (liveBanner) liveBanner.remove();
      liveBanner = null;
      padForBanner();
      original = null;
      resetBtn.hidden = true;
      applyBtn.textContent = "Try it on this page";
    }

    swatchRow("navbar", presetOptions());
    swatchRow("glow", presetOptions());
    swatchRow("banner", BANNERS);
    applyBtn.addEventListener("click", applyToPage);
    resetBtn.addEventListener("click", reset);
    draw();
  }

  // ── One site, two kinds of reader ─────────────────────────────────────────────

  var MAX_LINES = 160;

  function highlightMarkdown(text) {
    var inFence = false;
    var lines = text.split("\n");
    var more = lines.length - MAX_LINES;
    if (more > 0) lines = lines.slice(0, MAX_LINES);
    var out = lines.map(function (l) {
      var e = esc(l);
      if (/^\s*(```|~~~)/.test(l)) {
        inFence = !inFence;
        return '<span class="f">' + e + "</span>";
      }
      if (inFence) return '<span class="f">' + e + "</span>";
      if (/^#{1,6}\s/.test(l)) return '<span class="h">' + e + "</span>";
      if (/^---\s*$/.test(l) || /^>/.test(l)) return '<span class="m">' + e + "</span>";
      return e.replace(/\]\(([^)\s]+)\)/g, '](<span class="l">$1</span>)');
    });
    if (more > 0) out.push('<span class="m">… ' + more + " more lines</span>");
    return out.join("\n");
  }

  var readers = $("#gd-home-readers");
  if (readers) {
    var winBody = $(".gd-home-window-body", readers);
    var url = $(".gd-home-window-url", readers);
    var frame = $("iframe", readers);
    var URLS = {
      page: "reference/cli/timings.html",
      md: "reference/cli/timings.md",
      llms: "llms.txt",
      skill: "skill.md",
    };

    function fit() {
      var scale = winBody.clientWidth / 1280;
      frame.style.transform = "scale(" + scale + ")";
      frame.style.height = Math.ceil(winBody.clientHeight / scale) + "px";
    }
    window.addEventListener("resize", fit);
    onVisible(readers, function () {
      frame.src = frame.getAttribute("data-src");
      fit();
    });

    tabs($$(".gd-home-seg button", readers), function (_, b) {
      var key = b.getAttribute("data-view");
      url.textContent = URLS[key];
      $$(".gd-home-view", readers).forEach(function (v) {
        var on = v.getAttribute("data-view") === key;
        v.classList.toggle("is-active", on);
        if (on && v.tagName === "PRE" && !v.getAttribute("data-loaded")) {
          v.setAttribute("data-loaded", "1");
          var code = $("code", v);
          code.textContent = "Fetching " + v.getAttribute("data-src") + "…";
          fetch(v.getAttribute("data-src"))
            .then(function (r) {
              if (!r.ok) throw new Error(r.status);
              return r.text();
            })
            .then(function (t) {
              code.innerHTML = highlightMarkdown(t);
            })
            .catch(function () {
              code.innerHTML =
                'Open <a href="' + esc(v.getAttribute("data-src")) + '">' + esc(v.getAttribute("data-src")) +
                "</a> to read it.";
            });
        }
      });
      if (key === "page") fit();
    });
  }

  // ── Checks before you ship ────────────────────────────────────────────────────
  //
  // These are real runs on this site, trimmed where the output goes on for a while.

  var RULE = "═".repeat(60);
  var THIN = "─".repeat(60);
  var CHECKS = [
    {
      cmd: "great-docs lint",
      note: "Lint checks that every export has a docstring, that cross-references resolve and that <code>great-docs.yml</code> uses current settings. Here it caught a setting of ours that has since been renamed.",
      out: [
        "Using __all__ with 14 exports",
        "Auto-excluding 1 item(s): main",
        "",
        RULE,
        "📋 Documentation Lint Results",
        RULE,
        "",
        "Package: great_docs",
        "Exports checked: 10",
        "",
        THIN,
        "  config-key  [1 warning(s)]",
        THIN,
        "  ⚠️   github_style",
        "        Rename `github_style` to `repo_style`.",
        "",
        THIN,
        "⚠️  1 warning(s)",
      ],
    },
    {
      cmd: "great-docs seo",
      note: "The SEO audit reads the built site: the sitemap, <code>robots.txt</code>, structured data, titles, descriptions, canonical URLs and alt text.",
      out: [
        "",
        RULE,
        "📊 SEO Audit Results",
        RULE,
        "",
        "✅ sitemap.xml: 260 URLs indexed",
        "✅ robots.txt: includes sitemap reference",
        "✅ robots.txt: has user-agent rules",
        "✅ Analyzed 263 HTML pages",
        "✅ 174 pages have JSON-LD structured data",
        "",
        "⚠️  2 pages missing meta descriptions",
        "⚠️  3 pages have titles without the site name",
        "⚠️  2 images missing alt text",
        "",
        "❌ 3 pages missing canonical URLs",
        "",
        THIN,
        "❌ 1 issue(s) found",
      ],
    },
    {
      cmd: "great-docs check-links --docs-only",
      note: "Link checking visits every URL in your pages and docstrings, then lists what's broken and what redirects, with the file each one is in.",
      out: [
        "🔗 Checking links...",
        "   (documentation files only)",
        "",
        RULE,
        "📊 Link Check Summary",
        RULE,
        "",
        "   Total URLs found: 152",
        "   URLs checked: 148",
        "   URLs skipped: 4",
        "",
        "   ✅ OK: 133",
        "   ↪️  Redirects: 8",
        "   ❌ Broken: 7",
        "",
        THIN,
        "❌ Broken Links:",
        THIN,
        "",
        "   [404] https://posit-dev.github.io/pointblank/demos/",
        "   Error: HTTP 404",
        "   Found in:",
        "     • docs/user_guide/09-custom-sections.qmd",
        "",
        "   …",
      ],
    },
    {
      cmd: 'great-docs check-examples --no-docstrings --include "user_guide/3*"',
      note: "Example checking runs every code cell in your pages and the examples in your docstrings, and shows the error for any that fail.",
      out: [
        "Checking examples...",
        "   ► user_guide  ████████████████████████  2/2  100%",
        "  ✓ user_guide/32-table-previews.qmd (25 cells)",
        "  ✓ user_guide/33-table-explorer.qmd (8 cells)",
        "",
        "Results: 2 passed, 0 failed (33 cells checked)",
      ],
    },
  ];

  function termLine(l) {
    var e = esc(l);
    if (/^[═─]+$/.test(l)) return '<span class="dim">' + e + "</span>";
    if (/✅|✓|passed, 0 failed/.test(l)) return '<span class="ok">' + e + "</span>";
    if (/❌|✗|^\s*\[\d{3}\]/.test(l)) return '<span class="err">' + e + "</span>";
    if (/⚠|↪/.test(l)) return '<span class="warn">' + e + "</span>";
    if (/\ud83d[\udccb\udcca\udd17]/.test(l)) return '<span class="hd">' + e + "</span>";
    return e;
  }

  var checks = $("#gd-home-checks");
  if (checks) {
    var btnRow = $(".gd-home-checks-buttons", checks);
    var term = $(".gd-home-term-body", checks);
    var termCode = $("code", term);
    var note = $(".gd-home-checks-note", checks);
    var run = 0;

    CHECKS.forEach(function (c, i) {
      var b = el("button", { type: "button", role: "tab", "aria-selected": i === 0 ? "true" : "false" });
      b.textContent = c.cmd.split(" ").slice(0, 2).join(" ");
      btnRow.appendChild(b);
    });

    function play(i) {
      var c = CHECKS[i];
      var id = ++run;
      note.innerHTML = c.note;
      var prompt = '<span class="p">$</span> ';
      if (reduced) {
        termCode.innerHTML =
          prompt + '<span class="c">' + esc(c.cmd) + "</span>\n" + c.out.map(termLine).join("\n");
        return;
      }
      var n = 0;
      function typeCmd() {
        if (id !== run) return;
        n++;
        termCode.innerHTML = prompt + '<span class="c">' + esc(c.cmd.slice(0, n)) + '</span><span class="gd-home-caret"></span>';
        if (n < c.cmd.length) setTimeout(typeCmd, 22);
        else setTimeout(printOut, 350);
      }
      var k = 0;
      function printOut() {
        if (id !== run) return;
        k++;
        termCode.innerHTML =
          prompt + '<span class="c">' + esc(c.cmd) + "</span>\n" + c.out.slice(0, k).map(termLine).join("\n");
        term.scrollTop = term.scrollHeight;
        if (k < c.out.length) setTimeout(printOut, 45);
      }
      typeCmd();
    }

    var selectCheck = tabs($$("button", btnRow), play);
    termCode.innerHTML = '<span class="p">$</span> <span class="gd-home-caret"></span>';
    onVisible(checks, function () {
      selectCheck(0, false);
    });
  }
})();
