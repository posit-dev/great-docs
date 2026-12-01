// Run `dark-mode-toggle.js` in a stub page, click its toggle, and print the resulting modes, as JSON.
//
//     node dark_mode_toggle_harness.js <dark-mode-toggle.js> <options JSON>
//
// Options:
//
// - `quarto`: the modes of Quarto's stylesheets in page order, such as `["light", "dark"]`, for a
//   `site.theme` with both modes; omit it for a theme with one mode
// - `stored`: the visitor's stored preference, `light` or `dark` (default none)
// - `systemDark`: whether the visitor's system prefers dark (default false)
// - `clicks`: how many times to click the toggle after the page loads (default 0)
//
// Prints:
//
// - `body`: the page's mode from the body's `quarto-dark` class, `light` or `dark`
// - `quarto`: the mode of Quarto's active stylesheet, or `null` without Quarto's stylesheets
// - `quartoSwitches`: how many times Quarto's colour-scheme switch ran

'use strict';

const fs = require('fs');
const vm = require('vm');

const [scriptPath, optionsJson] = process.argv.slice(2);
const options = JSON.parse(optionsJson);

function classList() {
    const names = new Set();
    return {
        add: (name) => names.add(name),
        remove: (name) => names.delete(name),
        contains: (name) => names.has(name),
    };
}

function element() {
    const listeners = {};
    return {
        classList: classList(),
        style: {},
        attributes: {},
        listeners,
        setAttribute(name, value) { this.attributes[name] = value; },
        getAttribute(name) { return this.attributes[name] ?? null; },
        removeAttribute(name) { delete this.attributes[name]; },
        addEventListener(type, listener) {
            (listeners[type] = listeners[type] || []).push(listener);
        },
        appendChild() {},
        insertBefore() {},
        querySelector: () => null,
    };
}

// Quarto keeps the primary stylesheet enabled and switches the alternate one, which follows it.
const sheets = (options.quarto || []).map((mode, index) => {
    const sheet = element();
    sheet.attributes['data-mode'] = mode;
    sheet.rel = index === 0 ? 'stylesheet' : 'disabled-stylesheet';
    return sheet;
});
let quartoSwitches = 0;
function quartoToggleColorScheme() {
    quartoSwitches += 1;
    const alternate = sheets[1];
    alternate.rel = alternate.rel === 'stylesheet' ? 'disabled-stylesheet' : 'stylesheet';
}

const storage = {};
if (options.stored) storage['great-docs-theme'] = options.stored;

const html = element();
const body = element();
const toggle = element();
const collapse = element();
const documentListeners = {};
const window = {
    matchMedia: () => ({ matches: Boolean(options.systemDark), addEventListener() {} }),
};
if (sheets.length) window.quartoToggleColorScheme = quartoToggleColorScheme;

const context = {
    window,
    localStorage: {
        getItem: (key) => storage[key] ?? null,
        setItem: (key, value) => { storage[key] = String(value); },
        removeItem: (key) => { delete storage[key]; },
    },
    document: {
        // Pages load the script while the document is still being parsed.
        readyState: 'loading',
        documentElement: html,
        body,
        addEventListener(type, listener) {
            (documentListeners[type] = documentListeners[type] || []).push(listener);
        },
        createElement: element,
        getElementById: (id) => ({ navbarCollapse: collapse, 'dark-mode-toggle': toggle })[id] ?? null,
        querySelector: () => null,
        querySelectorAll: (selector) =>
            selector.includes('quarto-color-scheme') ? sheets : [],
    },
};

vm.runInNewContext(fs.readFileSync(scriptPath, 'utf8'), context);
for (const listener of documentListeners.DOMContentLoaded || []) listener();
for (let i = 0; i < (options.clicks || 0); i++) {
    for (const listener of toggle.listeners.click || []) listener();
}

let quarto = null;
for (const sheet of sheets) {
    if (sheet.rel === 'stylesheet') quarto = sheet.getAttribute('data-mode');
}
process.stdout.write(JSON.stringify({
    body: body.classList.contains('quarto-dark') ? 'dark' : 'light',
    quarto,
    quartoSwitches,
}));
