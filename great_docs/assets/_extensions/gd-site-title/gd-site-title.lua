local ENTITIES = { amp = "&", lt = "<", gt = ">", quot = '"', apos = "'", nbsp = "\u{a0}" }

--- The text of raw HTML: its tags dropped and its character references decoded
local function html_text(raw)
  return (raw:gsub("<[^>]*>", ""):gsub("&(#?)([xX]?)(%w+);", function(hash, hex, name)
    if hash == "" then
      return ENTITIES[name]
    end
    local code = tonumber(name, hex == "" and 10 or 16)
    return code and utf8.char(code)
  end))
end

--- Extract the visible text after Quarto expands shortcodes
local function plain_title(value)
  local inlines = quarto.utils.as_inlines(value)
  local text
  if quarto.version[1] == 1 then
    local fragment = pandoc.Pandoc({pandoc.Plain(inlines)})
    -- Reading the rendered fragment includes the text inside raw HTML tags.
    local rendered = pandoc.read(pandoc.write(fragment, "html"), "html")
    text = pandoc.utils.stringify(rendered)
  else
    -- Quarto 2 has no HTML reader
    text = pandoc.utils.stringify(inlines:walk({
      RawInline = function(raw)
        if raw.format == "html" then
          return pandoc.Str(html_text(raw.text))
        end
        return {}
      end,
    }))
  end
  return pandoc.MetaString(text:gsub("%s+", " "):match("^%s*(.-)%s*$"))
end

function Meta(meta)
  if meta["gd-seo-site-name"] == nil then
    return
  end

  meta["gd-seo-site-name"] = plain_title(meta["gd-seo-site-name"])
  if meta.pagetitle ~= nil then
    meta.pagetitle = plain_title(meta.pagetitle)
  end
  return meta
end
