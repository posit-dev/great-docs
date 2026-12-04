--- Extract the visible text after Quarto expands shortcodes
local function plain_title(value)
  local inlines = quarto.utils.as_inlines(value)
  local fragment = pandoc.Pandoc({pandoc.Plain(inlines)})
  -- Reading the rendered fragment includes the text inside raw HTML tags.
  local rendered = pandoc.read(pandoc.write(fragment, "html"), "html")
  local text = pandoc.utils.stringify(rendered):gsub("%s+", " "):match("^%s*(.-)%s*$")
  return pandoc.MetaString(text)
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
