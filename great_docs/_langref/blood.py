"""
Read a Blood workspace or package into an API reference

A workspace lists its packages in `workspace.blood`; a lone package has `package.blood` at the
project root. `blood map DIR --sig --docs --json` lists each package's public declarations, and
`blood show --docs --json NAME...` gives their full docs and the docs of their fields and
variants. The manifests and source files supply the rest: the package docs, the docs of each
file's namespace and the line of each declaration.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from .._subprocess import TEXT_MODE_KWARGS
from . import blood_signature
from .model import Item, Kind, Member, Package, Prose, Reference

__all__ = [
    "BloodError",
    "Manifest",
    "find_executable",
    "is_blood_project",
    "member_directories",
    "project_name",
    "read",
    "read_manifest",
]

WORKSPACE_FILE = "workspace.blood"
PACKAGE_FILE = "package.blood"

_TIMEOUT = 300
"""Seconds a `blood` command may take"""

_KINDS: dict[str, Kind] = {
    "struct": "struct",
    "enum": "enum",
    "trait": "trait",
    "fn": "function",
    "const": "constant",
}
"""The `blood map` kinds the reference documents, as reference kinds"""

_IMPL_RE = re.compile(r"^impl\s+(?P<trait>.+?)\s+for\s+(?P<type>\S+)\s*$")
_METHOD_RE = re.compile(r"^fn\s+(?P<receiver>[A-Za-z_]\w*)\.(?P<name>[A-Za-z_]\w*)")
_STRING_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
_FIELD_RE = re.compile(r'\b(?P<key>[a-z_]\w*)\s*:\s*"(?P<value>(?:[^"\\]|\\.)*)"')
_NAMESPACE_RE = re.compile(r"^\s*namespace\s+(?P<name>[A-Za-z_][\w.]*)")
_DOC_LINE_RE = re.compile(r"^\s*///\s?(?P<text>.*)$")
# A doc that starts by naming its package: "`gtx.io.csv`: reading and writing ..."
_NAMED_DOC_RE = re.compile(r"^`[^`]+`\s*[:—–-]\s*")


class BloodError(Exception):
    """A `blood` command failed or gave output that could not be read"""


@dataclass(frozen=True)
class Manifest:
    """What a `package.blood` declares about its package"""

    name: str
    """The package's name"""

    version: str | None
    """The package's version, if it has one"""

    entry: str | None
    """The function a program starts in, or `None` for a library"""

    doc: str
    """The doc above `Package`, or an empty string"""


Runner = Callable[[Sequence[str], Path], str]
"""Runs `blood` with arguments in a directory and returns its standard output"""


def is_blood_project(root: Path) -> bool:
    """
    Check whether a directory is a Blood workspace or package

    Parameters
    ----------
    root
        The project's root directory.

    Returns
    -------
    :
        Whether `root` holds `workspace.blood` or `package.blood`.
    """
    return (root / WORKSPACE_FILE).is_file() or (root / PACKAGE_FILE).is_file()


def find_executable(configured: str | None = None) -> str | None:
    """
    Locate the `blood` program

    Parameters
    ----------
    configured
        The `blood.executable` setting, if any.

    Returns
    -------
    :
        The configured program, else `blood` on `PATH`, else `~/.blood/bin/blood`, where the
        installer puts it. `None` when there is none.
    """
    if configured:
        return configured
    found = shutil.which("blood")
    if found:
        return found
    installed = Path.home() / ".blood" / "bin" / "blood"
    return str(installed) if installed.is_file() and os.access(installed, os.X_OK) else None


def member_directories(root: Path) -> list[Path]:
    """
    List the package directories of a workspace or a lone package

    Parameters
    ----------
    root
        The project's root directory.

    Returns
    -------
    :
        For a workspace, the directories its `members` patterns match that hold
        `package.blood`, in pattern order and sorted within each pattern. For a lone package,
        `root` itself. Otherwise, an empty list.
    """
    workspace = root / WORKSPACE_FILE
    if not workspace.is_file():
        return [root] if (root / PACKAGE_FILE).is_file() else []
    text = _strip_comments(workspace.read_text(encoding="utf-8"))
    members = re.search(r"\bmembers\s*:\s*\[(?P<list>[^\]]*)\]", text)
    if members is None:
        return []
    found: list[Path] = []
    for pattern in _STRING_RE.findall(members.group("list")):
        for path in sorted(root.glob(pattern)):
            if (path / PACKAGE_FILE).is_file() and path not in found:
                found.append(path)
    return found


def read_manifest(directory: Path) -> Manifest | None:
    """
    Read a package's name, version, entry point and doc from its `package.blood`

    Parameters
    ----------
    directory
        The package's directory.

    Returns
    -------
    :
        The manifest, or `None` when the directory has no readable `package.blood` that names
        its package.
    """
    try:
        text = (directory / PACKAGE_FILE).read_text(encoding="utf-8")
    except OSError:
        return None
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if re.match(r"^\s*Package\s*\{", line)), None)
    if start is None:
        return None
    fields = {
        match.group("key"): match.group("value")
        for match in _FIELD_RE.finditer(_top_level(_strip_comments("\n".join(lines[start:]))))
    }
    name = fields.get("name")
    if not name:
        return None
    return Manifest(
        name=name,
        version=fields.get("version"),
        entry=fields.get("entry"),
        doc=_doc_above(lines, start),
    )


def project_name(root: Path) -> str | None:
    """
    Name a Blood project for the site

    Parameters
    ----------
    root
        The project's root directory.

    Returns
    -------
    :
        The directory's name for a workspace, the package's name for a lone package, or
        `None` when `root` is not a Blood project.
    """
    if (root / WORKSPACE_FILE).is_file():
        return root.resolve().name
    manifest = read_manifest(root)
    return manifest.name if manifest else None


def read(
    root: Path,
    *,
    executable: str,
    packages: Sequence[str] = (),
    exclude: Sequence[str] = (),
    report: Callable[[str], None] = print,
    runner: Runner | None = None,
) -> Reference:
    """
    Read the public API of a Blood workspace or package

    Parameters
    ----------
    root
        The project's root directory.
    executable
        The `blood` program.
    packages
        The packages to document, in order. When empty, every library package is documented
        in name order; a package with an `entry` is a program and is left out.
    exclude
        Package names and qualified item names to leave out, which may use `*` and `?`
        wildcards.
    report
        Receives a line about each package left out.
    runner
        Runs `blood`, in place of a subprocess.

    Returns
    -------
    :
        The reference. Derived `impl` declarations become the traits their types implement,
        methods belong to their types, and declarations of private types are left out.

    Raises
    ------
    BloodError
        If `blood` fails or its output cannot be read.
    """
    run = runner or _subprocess_runner(executable)
    manifests: dict[str, tuple[Path, Manifest]] = {}
    for directory in member_directories(root):
        manifest = read_manifest(directory)
        if manifest is not None:
            manifests[manifest.name] = (directory, manifest)

    selected: list[str] = []
    if packages:
        for name in packages:
            if name in manifests:
                selected.append(name)
            else:
                report(f"No package `{name}` in the project; `blood.packages` names it")
    else:
        for name in sorted(manifests):
            entry = manifests[name][1].entry
            if entry:
                report(f"Leaving out `{name}`, a program (entry `{entry}`)")
            else:
                selected.append(name)
    selected = [name for name in selected if not _matches(name, exclude)]

    reference = Reference(language="Blood", highlight="blood")
    for name in selected:
        directory, manifest = manifests[name]
        package = _read_package(root, directory, manifest, run, exclude)
        reference.packages.append(package)
    return reference


def _read_package(
    root: Path, directory: Path, manifest: Manifest, run: Runner, exclude: Sequence[str]
) -> Package:
    """
    Read one package's public declarations and docs

    Parameters
    ----------
    root
        The project's root directory, where `blood` runs.
    directory
        The package's directory.
    manifest
        The package's manifest.
    run
        Runs `blood`.
    exclude
        Qualified item names to leave out.

    Returns
    -------
    :
        The package.
    """
    relative = (
        directory.resolve().relative_to(root.resolve()).as_posix() if directory != root else "."
    )
    data = _json(run(["map", relative, "--sig", "--docs", "--json"], root), "blood map")
    sigs = cast("list[dict[str, Any]]", data.get("sigs") or [])
    prefix = "" if relative == "." else f"{relative}/"
    # A lone package's map also covers the cached dependencies under `.blood/`.
    sigs = [
        sig
        for sig in sigs
        if str(sig.get("file", "")).startswith(prefix)
        and not str(sig.get("file", "")).startswith(".blood/")
        and sig.get("visibility", "pub") == "pub"
    ]

    package = Package(
        name=manifest.name,
        directory=relative,
        version=manifest.version,
        doc=_package_doc(manifest.doc),
        overview=_overview(root, directory),
    )

    items: dict[str, Item] = {}
    impls: list[tuple[str, str]] = []
    methods: list[Item] = []
    for sig in sigs:
        kind = str(sig.get("kind", ""))
        name = str(sig.get("name", ""))
        text = blood_signature.strip_visibility(str(sig.get("sig", "")))
        if kind == "impl":
            match = _IMPL_RE.match(text)
            if match:
                impls.append((match.group("type"), match.group("trait")))
            continue
        if kind not in _KINDS or not name or _matches(name, exclude):
            continue
        item = Item(
            name=name,
            kind=_KINDS[kind],
            signature=text,
            doc=str(sig.get("doc") or ""),
            file=str(sig.get("file") or "") or None,
        )
        if kind == "fn" and _METHOD_RE.match(text):
            item.kind = "method"
            methods.append(item)
        else:
            items[name] = item

    for method in methods:
        owner = items.get(method.name.rsplit(".", 1)[0])
        # A method of a private type is not part of the API.
        if owner is not None and owner.is_type:
            owner.methods.append(method)
    for type_name, trait in impls:
        owner = items.get(type_name)
        if owner is not None and owner.is_type and trait not in owner.implements:
            owner.implements.append(trait)

    documented = list(items.values())
    for item in documented:
        item.methods.sort(key=lambda method: method.local_name)
        item.implements.sort()
    _add_details(root, documented, run)
    _add_lines(root, documented)
    package.items = sorted(documented, key=lambda item: (_kind_order(item.kind), item.local_name))
    return package


def _kind_order(kind: Kind) -> int:
    """The position of a kind in a package's listing: types, then functions, then constants"""
    return {"struct": 0, "enum": 0, "trait": 0, "function": 1, "constant": 2}.get(kind, 3)


def _add_details(root: Path, items: list[Item], run: Runner) -> None:
    """
    Replace each item's first-paragraph doc with its full doc, and add members

    Parameters
    ----------
    root
        The project's root directory, where `blood` runs.
    items
        The package's types, functions and constants, with their methods.
    run
        Runs `blood`.
    """
    targets = [*items, *(method for item in items for method in item.methods)]
    if not targets:
        return
    # Two names keep the output's shape: a single name comes back as the item itself.
    names = [target.name for target in targets]
    data = _json(run(["show", "--docs", "--json", *names, *names[:1]], root), "blood show")
    shown = cast("list[dict[str, Any]]", data.get("items") or ([data] if "name" in data else []))
    by_name = {str(entry.get("name")): entry for entry in shown}
    for target in targets:
        entry = by_name.get(target.name)
        if entry is None:
            continue
        doc = entry.get("doc")
        if isinstance(doc, str) and doc.strip():
            target.doc = doc
        if target.is_type:
            target.members = [
                Member(
                    name=str(member.get("name", "")),
                    type=cast("str | None", member.get("ty")),
                    doc=str(member.get("doc") or ""),
                )
                for member in cast("list[dict[str, Any]]", entry.get("member_docs") or [])
                if member.get("name")
            ]


def _add_lines(root: Path, items: list[Item]) -> None:
    """
    Find the line where each item and method is declared

    Parameters
    ----------
    root
        The project's root directory, which file paths are relative to.
    items
        The package's types, functions and constants, with their methods.
    """
    sources: dict[str, list[str]] = {}
    for target in [*items, *(method for item in items for method in item.methods)]:
        if not target.file:
            continue
        if target.file not in sources:
            try:
                sources[target.file] = (root / target.file).read_text(encoding="utf-8").splitlines()
            except OSError:
                sources[target.file] = []
        declared = target.name.rsplit(".", 2 if target.kind == "method" else 1)
        local = ".".join(declared[1:])
        keyword = {"function": "fn", "method": "fn", "constant": "const"}.get(
            target.kind, target.kind
        )
        pattern = re.compile(rf"^\s*(?:pub\s+)?{keyword}\s+{re.escape(local)}\b")
        target.line = next(
            (number for number, line in enumerate(sources[target.file], 1) if pattern.match(line)),
            None,
        )


def _overview(root: Path, directory: Path) -> list[Prose]:
    """
    Collect the docs of a package's files, which sit above their `namespace` lines

    Parameters
    ----------
    root
        The project's root directory.
    directory
        The package's directory.

    Returns
    -------
    :
        Each documented file's doc and namespace, in path order. Files under another
        package's directory or the `.blood` cache are skipped.
    """
    passages: list[Prose] = []
    for path in sorted(directory.rglob("*.blood")):
        relative = path.relative_to(directory)
        if path.name in (PACKAGE_FILE, WORKSPACE_FILE) or ".blood" in relative.parts[:-1]:
            continue
        if any((path.parents[i] / PACKAGE_FILE).is_file() for i in range(len(relative.parts) - 1)):
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for index, line in enumerate(lines):
            match = _NAMESPACE_RE.match(line)
            if match:
                doc = _doc_above(lines, index)
                if doc:
                    passages.append(Prose(namespace=match.group("name"), text=doc))
                break
    return passages


def _doc_above(lines: list[str], index: int) -> str:
    """
    Read the `///` lines directly above a line

    Parameters
    ----------
    lines
        A file's lines.
    index
        The line the doc belongs to.

    Returns
    -------
    :
        The doc's text without the `///` markers, or an empty string.
    """
    doc: list[str] = []
    for line in reversed(lines[:index]):
        match = _DOC_LINE_RE.match(line)
        if match is None:
            break
        doc.append(match.group("text"))
    return "\n".join(reversed(doc)).strip()


def _package_doc(doc: str) -> str:
    """
    Turn a package's doc into a summary

    Parameters
    ----------
    doc
        The doc above `Package`, such as "`gtx.io.csv`: reading and writing delimited text."

    Returns
    -------
    :
        The doc without the name it starts with, and with a capital first letter.
    """
    text = _NAMED_DOC_RE.sub("", doc.strip(), count=1)
    return text[:1].upper() + text[1:]


def _matches(name: str, patterns: Sequence[str]) -> bool:
    """Whether a name matches any `blood.exclude` pattern"""
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def _strip_comments(text: str) -> str:
    """Remove `//` comments, leaving strings as they are"""
    return re.sub(r'("(?:[^"\\]|\\.)*")|//[^\n]*', lambda m: m.group(1) or "", text)


def _top_level(text: str) -> str:
    """
    Keep the text directly inside the first `{ ... }` block

    Parameters
    ----------
    text
        Text starting with a block such as `Package { ... }`.

    Returns
    -------
    :
        The block's own text, without the nested brackets and their contents, so that
        `Dep { name: ... }` entries do not shadow the package's fields.
    """
    kept: list[str] = []
    depth = 0
    in_string = False
    previous = ""
    for char in text:
        if in_string:
            if depth == 1:
                kept.append(char)
            if char == '"' and previous != "\\":
                in_string = False
        elif char == '"':
            in_string = True
            if depth == 1:
                kept.append(char)
        elif char in "{[(":
            depth += 1
        elif char in "}])":
            depth -= 1
            if depth == 0:
                break
        elif depth == 1:
            kept.append(char)
        previous = char
    return "".join(kept)


def _json(output: str, command: str) -> dict[str, Any]:
    """
    Parse a `blood` command's JSON output

    Parameters
    ----------
    output
        The command's standard output.
    command
        The command, for the error message.

    Returns
    -------
    :
        The output's object.

    Raises
    ------
    BloodError
        If the output is not a JSON object, or reports an error without results.
    """
    try:
        data = json.loads(output)
    except json.JSONDecodeError as error:
        raise BloodError(f"`{command}` gave output that is not JSON: {error}") from None
    if not isinstance(data, dict):
        raise BloodError(f"`{command}` gave JSON that is not an object")
    result = cast("dict[str, Any]", data)
    if result.get("ok") is False and "items" not in result and "error" in result:
        message = result.get("message") or result.get("error")
        raise BloodError(f"`{command}` failed: {message}")
    return result


def _subprocess_runner(executable: str) -> Runner:
    """
    Make a runner that starts `blood` as a subprocess

    Parameters
    ----------
    executable
        The `blood` program.

    Returns
    -------
    :
        A runner whose output is the command's standard output. A command that fails with
        nothing on standard output raises `BloodError` with its error output.
    """

    def run(args: Sequence[str], cwd: Path) -> str:
        try:
            result = subprocess.run(
                [executable, *args],
                cwd=cwd,
                capture_output=True,
                timeout=_TIMEOUT,
                check=False,
                **TEXT_MODE_KWARGS,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise BloodError(f"Could not run `blood {args[0]}`: {error}") from None
        # `blood` reports errors as JSON on standard output, with a non-zero status.
        if result.returncode != 0 and not result.stdout.strip():
            detail = result.stderr.strip() or f"exit status {result.returncode}"
            raise BloodError(f"`blood {args[0]}` failed: {detail}")
        return result.stdout

    return run
