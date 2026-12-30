/**
 * Shared sidebar for Great Docs
 *
 * A long reference sidebar is written once to a copy of this script instead
 * of into every page that shows it (see `share-sidebars.py`). Each of those
 * pages keeps Quarto's short sidebar and loads the script from inside it:
 *
 *   <script src="gd-sidebar-reference.js" data-page="reference/a.html"></script>
 *
 * The script runs while the page loads, before the scripts that read the
 * sidebar, and replaces the short sidebar with the full one as Quarto renders
 * it on the page: links rebased to the page, the page's own link marked as
 * current and the sections around it open. A page that the sidebar doesn't list,
 * such as a class member's, names the page whose link to mark in `data-current`.
 *
 * Quarto 1 writes sidebar links from the site root (`../reference/a.html`);
 * Quarto 2 (experimental) writes them from the page (`a.html`) and marks up
 * collapsed sections a little differently. The script reads both.
 *
 * `share-sidebars.py` replaces the `GD_SHARED_SIDEBAR` placeholder with
 * `{"template": <the page the sidebar was rendered on>, "nav": <its HTML>}`.
 */
(function (sidebar) {
  "use strict";

  var UL_TAG = /<(\/?)ul(?:\s[^>]*)?>/g;
  var UL_COLLAPSED =
    '<ul id="([^"]+)"(?: aria-labelledby="[^"]*")?' +
    ' class="collapse list-unstyled sidebar-section depth\\d+ ?">';
  var LINK = /(\s(?:href|src)=")([^"]*)/g;
  var NOT_RELATIVE = /^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|[\/#?])/;

  function escapeRegExp(text) {
    return text.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
  }

  /** The prefix Quarto gives links on a page to reach the site root */
  function offset(page) {
    var depth = page.split("/").length - 1;
    return depth ? new Array(depth + 1).join("../") : "./";
  }

  function dirname(page) {
    var slash = page.lastIndexOf("/");
    return slash === -1 ? "" : page.slice(0, slash);
  }

  /** The segments of a relative path with `.` and `..` resolved */
  function segments(path) {
    var parts = [];
    path.split("/").forEach(function (part) {
      if (part === "" || part === ".") return;
      if (part === ".." && parts.length && parts[parts.length - 1] !== "..") {
        parts.pop();
      } else {
        parts.push(part);
      }
    });
    return parts;
  }

  /** The relative path from directory `start` to `path`, as `posixpath.relpath` gives it */
  function relpath(path, start) {
    var to = segments(path);
    var from = segments(start);
    var common = 0;
    while (common < to.length && common < from.length && to[common] === from[common]) {
      common++;
    }
    var parts = [];
    for (var i = common; i < from.length; i++) parts.push("..");
    return parts.concat(to.slice(common)).join("/") || ".";
  }

  /** Point the links of a sidebar taken from page `source` at page `target` */
  function rebase(nav, source, target) {
    var from = offset(source);
    var to = offset(target);
    var sourceDir = dirname(source);
    var targetDir = dirname(target);
    return nav.replace(LINK, function (match, attribute, url) {
      if (url.indexOf(from) === 0) return attribute + to + url.slice(from.length);
      if (sourceDir === targetDir || !url || NOT_RELATIVE.test(url)) return match;
      // A link from the page, as Quarto 2 writes it
      var parts = /^([^#?]*)(.*)$/.exec(url);
      var path = parts[1];
      var moved = relpath(sourceDir ? sourceDir + "/" + path : path, targetDir);
      return attribute + moved + (/\/$/.test(path) ? "/" : "") + parts[2];
    });
  }

  /** Open a collapsed sidebar section, as Quarto does around the current page */
  function expand(nav, sectionId) {
    var id = escapeRegExp(sectionId);
    nav = nav.replace(
      new RegExp(
        '(<ul id="' +
          id +
          '"(?: aria-labelledby="[^"]*")? class="collapse list-unstyled sidebar-section' +
          ' depth\\d+) ?">'
      ),
      '$1 show">'
    );
    return nav.replace(
      new RegExp(
        '(class="[^"]*?) collapsed(" data-bs-toggle="collapse" data-bs-target="#' +
          id +
          '"\\s+(?:role="navigation"|aria-controls="' +
          id +
          '") aria-expanded=)"false"',
        "g"
      ),
      '$1$2"true"'
    );
  }

  /** The template's sidebar as Quarto renders it on `page`, with the link to `current` marked */
  function forPage(nav, template, page, current) {
    nav = rebase(nav, template, page);
    var prefix = offset(page);
    var targets = [prefix + current, current.slice(current.lastIndexOf("/") + 1)];
    if (/\/index\.html$/.test(current)) {
      targets.push(prefix + current.slice(0, -"index.html".length));
    }
    var link = new RegExp(
      '<a href="(?:' +
        targets.map(escapeRegExp).join("|") +
        ')" class="sidebar-item-text sidebar-link(?=")'
    ).exec(nav);
    if (link === null) return nav;
    var linkEnd = link.index + link[0].length;

    // The sections that hold the link, and the link's own section if it has one
    var openSections = [];
    var before = nav.slice(0, link.index);
    var tag;
    while ((tag = UL_TAG.exec(before)) !== null) {
      if (tag[1]) {
        openSections.pop();
      } else {
        openSections.push(tag[0]);
      }
    }
    var nextItem = nav.indexOf("<li", linkEnd);
    var own = new RegExp(UL_COLLAPSED).exec(
      nav.slice(linkEnd, nextItem === -1 ? nav.length : nextItem)
    );

    nav = nav.slice(0, linkEnd) + " active" + nav.slice(linkEnd);
    var collapsed = [];
    openSections.forEach(function (section) {
      var match = new RegExp("^" + UL_COLLAPSED).exec(section);
      if (match) collapsed.push(match[1]);
    });
    if (own) collapsed.push(own[1]);
    collapsed.forEach(function (sectionId) {
      nav = expand(nav, sectionId);
    });
    return nav;
  }

  var script = document.currentScript;
  var element = script && script.parentNode;
  if (!element || element.id !== "quarto-sidebar") return;
  var page = script.getAttribute("data-page");
  var current = script.getAttribute("data-current") || page;
  element.innerHTML = forPage(sidebar.nav, sidebar.template, page, current);
})(GD_SHARED_SIDEBAR);
