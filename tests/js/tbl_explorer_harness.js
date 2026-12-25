// Run `tbl-explorer.js` on a stub table, filter and sort it, and print the rows it shows, as JSON.
//
//     node tbl_explorer_harness.js <tbl-explorer.js> <options JSON>
//
// Options:
//
// - `data`: the JSON text that `tbl_explorer()` embeds in the page
// - `contains`: a "contains" filter to add, as `[column, value, whether to match case]`
// - `sort`: the columns whose headers to click, in order
//
// Prints:
//
// - `rows`: the text of each row's cells
// - `missing`: the text of the cells highlighted as missing
// - `marked`: the HTML of each cell with highlighted matches

'use strict';

const fs = require('fs');
const vm = require('vm');

const [scriptPath, optionsJson] = process.argv.slice(2);
const options = JSON.parse(optionsJson);
const { columns, config } = JSON.parse(options.data);

const escape = (text) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const unescape = (html) =>
    html.replace(/<[^>]*>/g, '').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');

class Element {
    constructor(tag, className = '', children = []) {
        Object.assign(this, { tag, className, dataset: {}, style: {}, attributes: {}, listeners: {} });
        this.children = [];
        children.forEach((child) => this.appendChild(child));
    }
    get names() { return this.className.split(/\s+/).filter(Boolean); }
    get classList() {
        return {
            add: (...names) => { this.className = [...new Set([...this.names, ...names])].join(' '); },
            remove: (...names) => { this.className = this.names.filter((n) => !names.includes(n)).join(' '); },
            contains: (name) => this.names.includes(name),
            toggle(name, on) { if (on) this.add(name); else this.remove(name); },
        };
    }
    set innerHTML(html) { this.children = html ? [{ html }] : []; }
    get innerHTML() { return this.children.map((c) => c.html ?? `<${c.tag}>${c.innerHTML}</${c.tag}>`).join(''); }
    set textContent(text) { this.innerHTML = escape(String(text)); }
    get textContent() { return unescape(this.innerHTML); }
    appendChild(child) { child.parentNode = this; this.children.push(child); return child; }
    insertBefore(child) { return this.appendChild(child); }
    removeChild(child) { this.children = this.children.filter((c) => c !== child); }
    replaceChild(child, old) { this.removeChild(old); this.appendChild(child); }
    setAttribute(name, value) { this.attributes[name] = String(value); }
    addEventListener(type, listener) { (this.listeners[type] = this.listeners[type] || []).push(listener); }
    click() { this.listeners.click.forEach((listener) => listener({ stopPropagation() {} })); }
    getBoundingClientRect() { return { height: 0 }; }
    // Supports `tag`, `.class`, `tag.class`, `tag:not(.class)` and `ancestor descendant`.
    matches(simple) {
        const [, tag, cls, not] = /^(\w*)(?:\.([\w-]+))?(?::not\(\.([\w-]+)\))?/.exec(simple);
        return (!tag || this.tag === tag) && (!cls || this.names.includes(cls)) && !this.names.includes(not);
    }
    querySelectorAll(selector) {
        const [first, ...rest] = selector.split(' ');
        const found = this.children.filter((c) => c instanceof Element)
            .flatMap((c) => [...(c.matches(first) ? [c] : []), ...c.querySelectorAll(first)]);
        return rest.length ? found.flatMap((c) => c.querySelectorAll(rest.join(' '))) : found;
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

const headers = columns.map((column) => {
    const header = new Element('th', 'gt_col_heading');
    header.textContent = column.name;
    return header;
});
if (config.showRowNumbers) headers.unshift(new Element('th', 'gt_col_heading'));
const table = new Element('table', '', [new Element('thead', '', headers), new Element('tbody')]);
const data = new Element('script', 'gd-tbl-data');
data.textContent = options.data;
const explorer = new Element('div', 'gd-tbl-explorer', [data, new Element('div', 'gd-tbl-scroll', [table])]);

vm.runInNewContext(fs.readFileSync(scriptPath, 'utf8'), {
    document: {
        readyState: 'complete',
        querySelector: () => null,
        querySelectorAll: () => [explorer],
        createElement: (tag) => new Element(tag),
        createTextNode: (text) => ({ html: escape(text) }),
        addEventListener() {},
    },
    setTimeout() {},
});

const option = (text) =>
    explorer.querySelectorAll('.gd-tbl-fw-option').find((button) => button.textContent.startsWith(text));
if (options.contains) {
    const [column, value, matchCase] = options.contains;
    explorer.querySelector('.gd-tbl-filter-add').click();
    option(column).click();
    option('contains').click();
    explorer.querySelector('.gd-tbl-fw-input').value = value;
    if (matchCase) explorer.querySelector('.gd-tbl-fw-case').click();
    explorer.querySelector('.gd-tbl-fw-commit').click();
}
for (const column of options.sort || []) {
    headers.find((header) => header.textContent === column).click();
}

const cells = (row) => row.querySelectorAll('td').filter((cell) => !cell.names.includes('gd-tbl-rownum'));
const rows = table.querySelectorAll('tbody tr:not(.gd-tbl-placeholder-row)').map(cells);
process.stdout.write(JSON.stringify({
    rows: rows.map((row) => row.map((cell) => cell.textContent)),
    missing: rows.flat().filter((cell) => cell.names.includes('gd-tbl-missing')).map((cell) => cell.textContent),
    marked: rows.flat().map((cell) => cell.innerHTML).filter((html) => html.includes('gd-tbl-highlight')),
}));
