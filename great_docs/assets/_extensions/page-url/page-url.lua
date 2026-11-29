-- Add the preferred page address to metadata during Quarto rendering.
--
-- Read the preferred site URL from `gd-base-url` in `_quarto.yml`. The URL
-- must end with a slash. Skip pages when this setting is absent.
--
-- Write a canonical link when `gd-canonical` is true, and an Open Graph
-- `og:url` when `gd-og-url` is true. Both hold the same address.
--
-- Use directory URLs for index pages: `guide/index.html` becomes `<base>guide/`,
-- and `index.html` becomes `<base>`. Skip `404.html`, which a host serves at
-- every missing address.

--- Return the page path relative to the project output directory.
---@param output_file string  Absolute path of the rendered page.
---@param output_dir string|nil  Absolute path of the project output directory.
---@return string|nil
local function page_path(output_file, output_dir)
    local path = output_file:gsub("\\", "/")
    if output_dir == nil then return nil end
    local root = output_dir:gsub("\\", "/"):gsub("/$", "") .. "/"
    if path:sub(1, #root) ~= root then return nil end
    return path:sub(#root + 1)
end

--- Build the preferred URL for a page, using directory URLs for index pages.
---@param base string  Site address with a trailing slash.
---@param path string  Page path relative to the site root.
---@return string
local function page_url(base, path)
    if path == "index.html" then return base end
    local dir = path:match("^(.*/)index%.html$")
    if dir then return base .. dir end
    return base .. path
end

function Meta(meta)
    local base = meta["gd-base-url"]
    if base == nil or quarto.doc.output_file == nil then return nil end

    local path = page_path(quarto.doc.output_file, quarto.project.output_directory)
    if path == nil or path == "404.html" then return nil end

    local url = page_url(pandoc.utils.stringify(base), path)
    if meta["gd-canonical"] == true then
        quarto.doc.include_text("in-header", '<link rel="canonical" href="' .. url .. '">')
    end
    -- A page whose own header includes declare Open Graph tags keeps them alone
    if meta["gd-og-url"] == true and meta["gd-own-social-cards"] ~= true then
        quarto.doc.include_text("in-header", '<meta property="og:url" content="' .. url .. '">')
    end
    return nil
end
