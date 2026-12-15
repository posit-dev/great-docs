--- Resolve documentation references against a prebuilt index
---
--- great-docs writes `_inv/index.lua` before Quarto runs. This filter parses a
--- reference, looks the name up, and renders the result. It does no merging,
--- no priority arithmetic and no inventory parsing.

local quarto = _G.quarto --- @diagnostic disable-line:undefined-field
local pandoc = _G.pandoc --- @diagnostic disable-line:undefined-field

-- Pandoc percent-encodes the backticks that carry a reference target; Quarto 2
-- keeps them as they are written.
local QUOTED = { "^%%60(.*)%%60$", "^`(.*)`$" }

local index = nil

--- Check whether a file can be read
--- @param path string
--- @return boolean
local function file_exists(path)
  local f = io.open(path, "r")
  if f then
    f:close()
    return true
  end
  return false
end

--- Read the index, keeping a compiled copy for the other pandoc processes
--- @return table
local function load_index()
  -- The offset is relative to the page's directory, which Quarto 1 runs filters
  -- in; Quarto 2 runs them in the project directory.
  local root = quarto.project.directory or quarto.project.offset or "."
  local binary = root .. "/_inv/index.luac"
  local source = root .. "/_inv/index.lua"

  if file_exists(binary) then
    local compiled = loadfile(binary)
    if compiled then
      return compiled()
    end
  end

  local chunk = loadfile(source)
  if not chunk then
    return { prefixes = {}, names = {}, role_synonyms = {}, callable_roles = {}, ambiguous = {} }
  end

  -- Rename rather than write in place: a parallel render must never load a
  -- half-written file. The token comes from this process's own table address.
  local token = (tostring({}):gsub("[^%w]", ""))
  local tmp = binary .. "." .. token
  local out = io.open(tmp, "wb")
  if out then
    out:write(string.dump(chunk))
    out:close()
    os.rename(tmp, binary)
  end

  return chunk()
end

--- @return table
local function get_index()
  if index == nil then
    index = load_index()
  end
  return index
end

--- Split a string on a separator
--- @param str string
--- @param sep string
--- @return string[]
local function split_on(str, sep)
  local tokens = {}
  for s in string.gmatch(str, "([^" .. sep .. "]+)") do
    tokens[#tokens + 1] = s
  end
  return tokens
end

--- @param name string
--- @return string
local function short_name(name)
  local tokens = split_on(name, "%.")
  return tokens[#tokens]
end

--- Give a role its standard name
---
--- The vocabulary comes from the index, so the filter holds none of its own.
--- A synonym mapping to the empty string is Sphinx's generic role, which
--- constrains nothing, so the reference is left with no role at all.
--- @param role string
--- @return string|nil
local function standard_role(role)
  local synonyms = get_index().role_synonyms
  local standard = synonyms and synonyms[role]
  if standard == nil then
    return role
  end
  if standard == "" then
    return nil
  end
  return standard
end

--- Read the name between a target's backticks
---
--- Anchored so a URL that merely contains an encoded backtick pair in its query
--- string, say, is left as an ordinary link rather than misread as a reference
--- target.
--- @param token string
--- @return string|nil
local function quoted_name(token)
  for _, pattern in ipairs(QUOTED) do
    local name = token:match(pattern)
    if name then
      return name
    end
  end
  return nil
end

--- Read a link target into a reference
---
--- Accepts `~pkg.Name` and the Sphinx role forms `:func:`x``,
--- `:py:class:`x`` and `:external+numpy:py:class:`x``.
---
--- @param target string
--- @return table|nil
local function parse_target(target)
  local ref = {}

  if target:sub(1, 1) == ":" then
    local tokens = split_on(target, ":")
    if #tokens == 2 then
      ref.role = standard_role(tokens[1])
      ref.name = quoted_name(tokens[2])
    elseif #tokens == 3 then
      ref.domain = tokens[1]
      ref.role = standard_role(tokens[2])
      ref.name = quoted_name(tokens[3])
    elseif #tokens == 4 then
      ref.source = tokens[1]:match("external%+(.*)")
      ref.domain = tokens[2]
      ref.role = standard_role(tokens[3])
      ref.name = quoted_name(tokens[4])
    end
  else
    ref.name = quoted_name(target)
  end

  if not ref.name then
    return nil
  end

  if ref.name:sub(1, 1) == "~" then
    ref.shortened = true
    ref.name = ref.name:sub(2)
  end

  return ref
end

--- Rewrite a leading module alias into the roots it stands for
--- @param name string
--- @return string[]
local function alias_forms(name)
  local head, rest = name:match("^([%w_]+)%.(.+)$")
  if not head then
    return {}
  end
  local roots = get_index().prefixes[head]
  if not roots then
    return {}
  end
  local forms = {}
  for _, root in ipairs(roots) do
    forms[#forms + 1] = root .. "." .. rest
  end
  return forms
end

--- Find the entry a reference points at, as written
---
--- Two local objects can claim the same short name. An unqualified reference
--- to that name stays unresolved. Do not expand it through a source alias,
--- even if the source publishes the expanded name. A source-qualified
--- reference may still resolve to the external object.
--- @param ref table
--- @param local_only boolean
--- @return table|nil
local function lookup_written(ref, local_only)
  local ambiguous = get_index().ambiguous or {}
  if ambiguous[ref.name] and not ref.source then
    return nil
  end

  local candidates = { ref.name }
  for _, form in ipairs(alias_forms(ref.name)) do
    candidates[#candidates + 1] = form
  end

  for _, name in ipairs(candidates) do
    local claimed_twice = ambiguous[name] and not ref.source
    local entries = get_index().names[name]
    if entries and not claimed_twice then
      for _, entry in ipairs(entries) do
        local matches = (not ref.role or entry.role == ref.role)
          and (not ref.domain or entry.domain == ref.domain)
          and (not ref.source or entry.source == ref.source)
          and (not local_only or entry["local"])
        if matches then
          return entry
        end
      end
    end
  end

  return nil
end

-- The documented object whose documentation the walk is in, from the anchor
-- that starts it, or `nil` outside the API reference
local scope = nil

--- Find the entry a reference points at
---
--- A reference that does not resolve as written, inside an object's
--- documentation, is tried as a name in that object's scope, innermost first:
--- `top_k_by` in `pkg.Series.top_k` tries `pkg.Series.top_k.top_k_by`, then
--- `pkg.Series.top_k_by`, then `pkg.top_k_by`. That is how a docstring's See
--- Also names its siblings. Only local objects answer.
--- @param ref table
--- @param local_only boolean
--- @return table|nil
local function lookup(ref, local_only)
  local entry = lookup_written(ref, local_only)
  if entry or not scope or ref.source then
    return entry
  end

  local path = scope
  while path do
    local scoped = { name = path .. "." .. ref.name, role = ref.role, domain = ref.domain }
    entry = lookup_written(scoped, true)
    if entry then
      return entry
    end
    path = path:match("^(.+)%.[^.]+$")
  end
  return nil
end

--- Start an object's scope at the anchor that begins its documentation
--- @param identifier string
local function enter(identifier)
  local entries = identifier ~= "" and get_index().names[identifier]
  for _, entry in ipairs(entries or {}) do
    if entry["local"] then
      scope = identifier
      return
    end
  end
end

--- Build the text shown for a resolved reference
---
--- Which roles name something a reader calls comes from the index, so the
--- filter holds no vocabulary of its own. An index written without that key
--- adds no parentheses rather than guessing at the roles.
--- @param ref table
--- @param entry table
--- @return string
local function link_text(ref, entry)
  local text = ref.shortened and short_name(ref.name) or ref.name
  local callable = get_index().callable_roles
  if get_index().add_function_parentheses and callable and callable[entry.role] then
    text = text .. "()"
  end
  return text
end

--- @param content table
--- @param uri string
--- @param classes string[]
--- @return table
local function make_link(content, uri, classes)
  return pandoc.Link(content, uri, "", pandoc.Attr("", classes))
end

--- Resolve an explicit reference
---
--- With `linked` false, a resolved reference renders as it would unresolved,
--- with the resolved display text. A name in a type annotation, which has the
--- `gd-type-link` class, keeps the class when it resolves and stays as its
--- text without a warning when it does not: `str` or a type from a project
--- with no inventory is not a mistake in the docstring.
--- @param link table
--- @param linked boolean
local function reference(link, linked)
  local ref = parse_target(link.target)
  if not ref then
    -- Not a reference. Leave the link alone and do not descend: a code span in
    -- an ordinary label must not become a link inside a link.
    return link, false
  end

  local entry = lookup(ref, false)
  local authored = #link.content > 0
  local type_name = link.classes:includes("gd-type-link")

  if not entry and not type_name then
    quarto.log.warning("interlinks: no match for " .. ref.name)
  end

  if not entry or not linked then
    if authored then
      return link.content, false
    end
    local text = entry and link_text(ref, entry)
      or (ref.shortened and short_name(ref.name) or ref.name)
    return pandoc.Code(text), false
  end

  if authored then
    local classes = type_name and { "gdls-link", "gd-type-link" } or { "gdls-link" }
    return make_link(link.content, entry.uri, classes), false
  end

  -- The anchor carries the monospace styling itself, so the text is plain.
  return make_link({ pandoc.Str(link_text(ref, entry)) }, entry.uri, { "gdls-link", "gdls-code" }),
    false
end

--- Split a code span into its display prefix, name and call parentheses
--- @param text string
--- @return string|nil, string|nil, string|nil
local function parse_code(text)
  local prefix = ""
  local rest = text

  if rest:sub(1, 3) == "~~." then
    prefix, rest = "~~.", rest:sub(4)
  elseif rest:sub(1, 2) == "~~" then
    prefix, rest = "~~", rest:sub(3)
  end

  local parens = ""
  if rest:sub(-2) == "()" then
    parens, rest = "()", rest:sub(1, -3)
  end

  if not rest:match("^[%a_][%w_%.]*$") then
    return nil, nil, nil
  end

  return prefix, rest, parens
end

--- Link a code span that names a documented object
---
--- With `linked` false, the span stays code and only loses its display prefix.
--- @param code table
--- @param linked boolean
local function code_span(code, linked)
  if code.classes:includes("gd-no-link") then
    return nil
  end

  local prefix, name, parens = parse_code(code.text)
  if not name then
    return nil
  end

  -- Not through the scope: a parameter often shares a sibling method's name
  local entry = linked and lookup_written({ name = name }, true)
  local short = short_name(name)

  if not entry then
    if prefix == "~~." then
      return pandoc.Code("." .. short .. parens, code.attr)
    elseif prefix == "~~" then
      return pandoc.Code(short .. parens, code.attr)
    end
    return nil
  end

  local display
  if prefix == "~~." then
    display = "." .. short .. parens
  elseif prefix == "~~" then
    display = short .. parens
  else
    display = name .. parens
  end

  return make_link({ pandoc.Str(display) }, entry.uri, { "gdls-link", "gdls-code" })
end

-- A page sets `gd-autolink: false` to keep its code spans unlinked. The
-- generated changelog does, since release notes are not written against this
-- site's API.
local autolink = true

-- Set for each document, since Quarto 2 can run several in one Lua state
local function Meta(meta)
  autolink = meta["gd-autolink"] ~= false
  scope = nil
end

local function Div(div)
  enter(div.identifier)
end

local function Link(link)
  return reference(link, true)
end

local function Code(code)
  return code_span(code, autolink)
end

--- Show references in a heading as code rather than links
---
--- A link would sit inside the heading's own anchor target, and Quarto drops
--- links when it copies a heading into the table of contents. Rendering code
--- keeps the code font in both places.
--- @param header table
local function Header(header)
  enter(header.identifier)
  header.content = header.content:walk({
    traverse = "topdown",
    Link = function(link)
      return reference(link, false)
    end,
    Code = function(code)
      return code_span(code, false)
    end,
  })
  return header, false
end

return {
  { Meta = Meta },
  {
    traverse = "topdown",
    Div = Div,
    Header = Header,
    Link = Link,
    Code = Code,
  },
}
