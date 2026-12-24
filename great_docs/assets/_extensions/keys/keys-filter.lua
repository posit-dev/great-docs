-- keys-filter.lua — Quarto filter for keys marked up in Markdown
--
-- Usage in .qmd files:
--
--   Press `Ctrl+Shift+P`{.key} to open the command palette.
--   Press `Esc`{.key} to close it, and `+`{.key} or `Ctrl++`{.key} to zoom in.
--
-- Draws a code span with the `key` class as the `{{< keys >}}` shortcode's
-- key caps, split on `+` (a `+` with nothing before it is the plus key
-- itself). Unlike the shortcode, it keeps each key as written, so `s` stays
-- `s`. The key caps sit in a `<code>`, so the page's Markdown copy still has
-- the keys as code. Other formats keep the code span as it is.
--
-- All styling is handled via CSS classes in great-docs.scss.

-- Tooltip text for symbolic key labels (shown on hover)
local TOOLTIPS = {
    ["⌃"] = "Control",
    ["⌥"] = "Option",
    ["⇧"] = "Shift",
    ["⌘"] = "Command",
    ["⏎"] = "Enter",
    ["⇥"] = "Tab",
    ["⌫"] = "Delete",
    ["⎋"] = "Escape",
    ["␣"] = "Space",
    ["▲"] = "Up",
    ["▼"] = "Down",
    ["◀"] = "Left",
    ["▶"] = "Right",
    ["↑"] = "Up",
    ["↓"] = "Down",
    ["←"] = "Left",
    ["→"] = "Right",
}

--- Escape HTML special characters.
local function escape_html(s)
    return (s:gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;"):gsub('"', "&quot;"))
end

--- Render a single key label into an HTML <kbd> element.
local function render_key(label)
    local cls = label:match("^[Ff]%d%d?$") and "gd-keys gd-keys-fn" or "gd-keys"
    local tooltip = TOOLTIPS[label]
    local title = tooltip and (' title="' .. tooltip .. '"') or ""
    return '<kbd class="' .. cls .. '"' .. title .. ">" .. escape_html(label) .. "</kbd>"
end

--- The keys of a combination: "Ctrl+Shift+P" is Ctrl, Shift, P; "Ctrl++" is Ctrl, +.
local function split_shortcut(shortcut)
    local keys, rest = {}, shortcut
    while rest ~= "" do
        local key, after = rest:match("^(.-)%+(.*)$")
        if key == nil then
            key, after = rest, ""
        elseif key == "" then
            key = "+"
        end
        table.insert(keys, key)
        rest = after
    end
    return keys
end

function Code(code)
    if not code.classes:includes("key") or not FORMAT:match("html") then
        return nil
    end
    local caps = {}
    for _, key in ipairs(split_shortcut(code.text)) do
        table.insert(caps, render_key(key))
    end
    local joined = table.concat(caps, '<span class="gd-keys-sep">+</span>')
    return pandoc.RawInline("html", '<code class="gd-keys-combo">' .. joined .. "</code>")
end
