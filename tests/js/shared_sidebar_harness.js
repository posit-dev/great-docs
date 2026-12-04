// Run a shared sidebar's script inside a stub sidebar and print the sidebar's HTML, as JSON.
//
//     node shared_sidebar_harness.js <script> <page> [<parent id>]
//
// - `script`: a copy of `shared-sidebar.js` that `share-sidebars.py` filled in
// - `page`: the page's `data-page`, such as `reference/a.html`
// - `parent id`: the id of the element holding the script (default `quarto-sidebar`)
//
// Prints the HTML the script gives the sidebar, or `null` when it leaves the sidebar alone.

'use strict';

const fs = require('fs');
const vm = require('vm');

const [scriptPath, page, parentId = 'quarto-sidebar'] = process.argv.slice(2);

const UNSET = {};
const sidebar = { id: parentId, innerHTML: UNSET };
const document = {
    currentScript: {
        parentNode: sidebar,
        getAttribute: (name) => (name === 'data-page' ? page : null),
    },
};

vm.runInNewContext(fs.readFileSync(scriptPath, 'utf8'), { document }, { filename: scriptPath });
process.stdout.write(JSON.stringify(sidebar.innerHTML === UNSET ? null : sidebar.innerHTML));
