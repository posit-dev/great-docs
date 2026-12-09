--- Stand-ins for the HTML features Great Docs relies on that Quarto 2 lacks (experimental)
---
--- Great Docs registers this filter only for a Quarto 2 render, and it reads its settings
--- from `gd-quarto2` in `_quarto.yml`. Quarto 2 ignores `shift-heading-level-by` for HTML
--- and the `metadata.html` partial, and writes the Open Graph and Twitter card tags but
--- `og:type`, so the filter shifts the headings and adds the partial's page tags and
--- `og:type`. It also titles each page with the partial's SEO title template.
---
--- Quarto 2 also dropped Quarto 1's doubled-brace escape, which shows a cell such as
--- ```` ```{{python}} ```` with single braces, so the filter removes the extra braces as
--- Quarto 1's `engine-escape.lua` does.

local pandoc = _G.pandoc --- @diagnostic disable-line:undefined-field
local quarto = _G.quarto --- @diagnostic disable-line:undefined-field

local stringify = pandoc.utils.stringify

--- @param value any
--- @return string|nil
local function text(value)
  if value == nil or value == false then
    return nil
  end
  local s = stringify(value)
  if s == "" then
    return nil
  end
  return s
end

--- Escape a value for a double-quoted HTML attribute
--- @param s string
--- @return string
local function attribute(s)
  return (s:gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;"):gsub('"', "&quot;"))
end

--- Read the markup of a head tag that Great Docs stores as inline raw HTML
---
--- Quarto 2 may read the stored form, `` `<meta ...>`{=html} ``, as raw HTML that keeps its
--- backticks and `{=html}`, or as plain text, so unwrap whichever arrives.
--- @param value any
--- @return string|nil
local function raw_markup(value)
  local parts = {}
  if type(value) == "string" then
    parts[1] = value
  elseif type(value) == "table" then
    for _, el in ipairs(value) do
      if (el.t == "RawInline" or el.t == "RawBlock") and el.format == "html" then
        parts[#parts + 1] = el.text
      end
    end
    if #parts == 0 then
      parts[1] = stringify(value)
    end
  end
  local markup = table.concat(parts)
  local fence = markup:match("^(`+)")
  if fence then
    local inner = markup:match("^" .. fence .. "(.-)" .. fence .. "{=html}$")
    if inner then
      markup = inner
    end
  end
  if markup == "" then
    return nil
  end
  return markup
end

local ENTITIES = { amp = "&", lt = "<", gt = ">", quot = '"', apos = "'", nbsp = "\u{a0}" }

--- The text of raw HTML: its tags dropped and its character references decoded
--- @param raw string
--- @return string
local function html_text(raw)
  return (raw:gsub("<[^>]*>", ""):gsub("&(#?)([xX]?)(%w+);", function(hash, hex, name)
    if hash == "" then
      return ENTITIES[name]
    end
    local code = tonumber(name, hex == "" and 10 or 16)
    return code and utf8.char(code)
  end))
end

--- The visible text of a site title written with Markdown or HTML
--- @param markdown string
--- @return string
local function plain_text(markdown)
  local blocks = pandoc.read(markdown, "markdown").blocks:walk({
    RawInline = function(raw)
      if raw.format == "html" then
        return pandoc.Str(html_text(raw.text))
      end
      return {}
    end,
  })
  return (stringify(blocks):gsub("%s+", " "):match("^%s*(.-)%s*$"))
end

--- Fill a title template's `{page_title}` and `{site_name}`
---
--- Text in the title and site name that looks like a key stays as written.
--- @param template string
--- @param page_title string
--- @param site_name string
--- @return string
local function fill_title(template, page_title, site_name)
  local values = { page_title = page_title, site_name = site_name }
  return (template:gsub("{([%w_]+)}", function(key)
    return values[key]
  end))
end

-- A code cell's language in doubled braces, e.g. `{{python}}`, with Quarto 1's capture of
-- the language in single braces
local ENGINE_ESCAPE = "{({+([^<}]+)}+)}"

--- Remove the extra braces from an escaped cell, as Quarto 1 does
---
--- A code block whose language is escaped shows the cell, fences and all. In the text of
--- other code blocks, the escape is removed from fence openers and from inline cells after
--- a backtick. Quarto 1 marks a block with no language that shows an opener as Markdown.
--- @param block table
--- @return table|nil
function CodeBlock(block)
  local classes = block.classes
  if #classes == 1 or (#classes == 2 and classes[2] == "code-annotation-code") then
    local engine = classes[1]:match(ENGINE_ESCAPE)
    if engine then
      block.text = "```" .. engine .. "\n" .. block.text .. "\n```"
      classes[1] = "markdown"
      return block
    end
  end
  if not block.text:find("{{", 1, true) then
    return nil
  end
  local text, openers = block.text:gsub("```" .. ENGINE_ESCAPE, "```%1")
  if openers > 0 and #classes == 0 then
    classes:insert(1, "markdown")
  end
  local lines = {}
  for line in (text .. "\n"):gmatch("(.-)\n") do
    lines[#lines + 1] = line:gsub("([^`]+`+)" .. ENGINE_ESCAPE, "%1%2")
  end
  block.text = table.concat(lines, "\n")
  return block
end

--- Remove the extra braces from an escaped inline cell, e.g. `` `{{python}} 1 + 1` ``
--- @param code table
--- @return table|nil
function Code(code)
  if not code.text:find("{{", 1, true) or code.text:match("^{{<") then
    return nil
  end
  code.text = code.text:gsub("^" .. ENGINE_ESCAPE, "%1"):gsub("^(`+)" .. ENGINE_ESCAPE, "%1%2")
  return code
end

--- Shift every heading as Pandoc's `--shift-heading-level-by` does
---
--- A heading shifted below level 1 becomes a paragraph. When the document opens with a
--- heading that a negative shift moves to level 0, the heading becomes the title.
--- @param doc table
--- @param by integer
--- @return table
local function shift_headings(doc, by)
  local blocks = doc.blocks
  if by < 0 and #blocks > 0 and blocks[1].t == "Header" and blocks[1].level + by == 0 then
    doc.meta.title = pandoc.MetaInlines(blocks[1].content)
    blocks:remove(1)
  end
  doc.blocks = blocks:walk({
    Header = function(header)
      if header.level + by > 0 then
        header.level = header.level + by
        return header
      end
      return pandoc.Para(header.content)
    end,
  })
  return doc
end

--- The page's tags that the metadata partial would write
--- @param meta table
--- @return string[]
local function partial_tags(meta)
  local tags = {}
  local robots = text(meta.robots)
  if robots then
    tags[#tags + 1] = '<meta name="robots" content="' .. attribute(robots) .. '">'
  end
  if meta["gd-auto-generated"] then
    tags[#tags + 1] = '<meta name="gd-auto-generated" content="true">'
  end
  for _, entry in ipairs(meta["gd-head-tags"] or {}) do
    local markup = raw_markup(entry)
    if markup then
      tags[#tags + 1] = markup
    end
  end
  return tags
end

function Pandoc(doc)
  local meta = doc.meta
  local settings = meta["gd-quarto2"]
  if type(settings) ~= "table" then
    return nil
  end
  local site_title = text(settings["site-title"])
  -- Great Docs sets `gd-seo-site-name` for a site title with markup, which Quarto 1 writes in
  -- page titles as plain text
  if site_title and meta["gd-seo-site-name"] ~= nil then
    site_title = plain_text(site_title)
  end

  local by = meta["shift-heading-level-by"] or settings["shift-heading-level-by"]
  if type(by) ~= "number" then
    by = tonumber(by and stringify(by))
  end
  if by and by ~= 0 then
    doc = shift_headings(doc, math.floor(by))
  end

  -- Quarto 1 titles a page with an empty title after the site
  if meta.title ~= nil and text(meta.title) == nil and meta.pagetitle == nil and site_title then
    doc.meta.pagetitle = pandoc.MetaString(site_title)
  end

  -- Quarto 1 titles a page whose title isn't the site title with the template. Quarto 2
  -- keeps a title set here, unless it's the page's own title (from a template of
  -- `{page_title}` alone), which it follows with " – " and the site title.
  local template = text(settings["title-template"])
  local page_title = text(doc.meta.pagetitle) or text(doc.meta.title)
  if template and site_title and page_title and page_title ~= site_title then
    doc.meta.pagetitle = pandoc.MetaString(fill_title(template, page_title, site_title))
  end

  local tags = partial_tags(meta)
  -- Quarto 2 writes the other card tags
  local cards = settings["social-cards"] and meta["open-graph"] ~= false
  if cards and not meta["gd-own-social-cards"] then
    tags[#tags + 1] = '<meta property="og:type" content="website">'
  end

  for _, tag in ipairs(tags) do
    quarto.doc.include_text("in-header", tag)
  end
  return doc
end
