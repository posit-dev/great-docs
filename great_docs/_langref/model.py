"""
The packages and items that a language's API reference documents

A reader builds these from the language's own tooling, and the renderer writes pages from them.
Names are qualified, as in `gtx.io.csv.ReadOptions`, and docs are Markdown in which `[[name]]`
links to another item.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Kind = Literal["struct", "enum", "trait", "function", "method", "constant"]
"""What an item is; methods belong to the type they are declared on"""

TYPE_KINDS: tuple[Kind, ...] = ("struct", "enum", "trait")
"""The kinds of item that have members and methods"""


@dataclass(frozen=True)
class Member:
    """A field of a struct, or a variant of an enum"""

    name: str
    """The member's name"""

    type: str | None
    """The field's type, the variant's payload such as `(Coord)`, or `None` for a bare variant"""

    doc: str
    """The member's doc, or an empty string"""


@dataclass
class Item:
    """A documented type, function, method or constant"""

    name: str
    """The qualified name, such as `gtx.io.csv.ReadOptions.defaults`"""

    kind: Kind
    """What the item is"""

    signature: str
    """The declaration without its visibility, such as `fn ReadOptions.defaults() -> ReadOptions`"""

    doc: str = ""
    """The item's doc, or an empty string"""

    file: str | None = None
    """The declaring file relative to the project root, in POSIX form"""

    line: int | None = None
    """The declaration's first line, or `None` when it could not be found"""

    members: list[Member] = field(default_factory=list[Member])
    """A type's fields or variants, in declaration order"""

    methods: list[Item] = field(default_factory=list["Item"])
    """A type's methods, by name"""

    implements: list[str] = field(default_factory=list[str])
    """The traits a type implements, such as `Eq` and `Show`"""

    @property
    def local_name(self) -> str:
        """The last component of the name, such as `defaults` for a method"""
        return self.name.rsplit(".", 1)[-1]

    @property
    def is_type(self) -> bool:
        """Whether the item is a struct, enum or trait"""
        return self.kind in TYPE_KINDS

    @property
    def summary(self) -> str:
        """The first paragraph of the doc, on one line"""
        first = self.doc.strip().split("\n\n", 1)[0]
        return " ".join(first.split())


@dataclass(frozen=True)
class Prose:
    """A passage of a package's overview, such as the doc of one of its files"""

    namespace: str
    """The namespace the passage documents, which `[[name]]` links resolve within"""

    text: str
    """The passage, in Markdown"""


@dataclass
class Package:
    """A package and the items it makes public"""

    name: str
    """The package's name, such as `gtx.io.csv`"""

    directory: str
    """The package's directory relative to the project root, in POSIX form"""

    version: str | None = None
    """The package's version, if it declares one"""

    doc: str = ""
    """The package's own doc: a summary, without the name it often starts with"""

    overview: list[Prose] = field(default_factory=list[Prose])
    """The docs of the package's files, in file order"""

    items: list[Item] = field(default_factory=list[Item])
    """The package's types, functions and constants, with methods inside their types"""

    @property
    def types(self) -> list[Item]:
        """The package's structs, enums and traits"""
        return [item for item in self.items if item.is_type]

    @property
    def functions(self) -> list[Item]:
        """The package's free functions"""
        return [item for item in self.items if item.kind == "function"]

    @property
    def constants(self) -> list[Item]:
        """The package's constants"""
        return [item for item in self.items if item.kind == "constant"]


@dataclass
class Reference:
    """Everything a language's API reference documents"""

    language: str
    """The language's display name, such as `Blood`"""

    highlight: str
    """The code block class that highlights the language, such as `blood`"""

    packages: list[Package] = field(default_factory=list[Package])
    """The documented packages, in the order the reference lists them"""
