"""
Publish the package-level paths of objects a module-laid-out reference documents
"""

from __future__ import annotations

import pytest

from great_docs._apiref.collect import build_manifest
from great_docs._apiref.inventory import create_inventory
from great_docs._interlinks import AliasClaims, Index, build_index
from tests.support import MakeReference

PACKAGE = "reexport_demo"

MODULE_LAYOUT = [{"title": "Modules", "contents": [{"name": "maths"}, {"name": "frames"}]}]
PACKAGE_LAYOUT = [
    {"title": "API", "contents": [{"name": "findinds"}, {"name": "Frame"}, {"name": "load"}]}
]

FILES = {
    "__init__.py": '''
        """Demo package"""
        from .maths import *
        from .frames import *
        from .maths import add as plus
        import os as _os

        def load(path):
            """Load a file"""
            return path
        ''',
    "maths.py": '''
        """Maths helpers"""
        __all__ = ["add", "findinds"]

        def add(a, b):
            """Add two numbers"""
            return a + b

        def findinds(x):
            """Find indices"""
            return x
        ''',
    "frames.py": '''
        """Frames"""
        __all__ = ["Frame"]

        class Frame:
            """A frame"""

            def findinds(self, x):
                """Find indices in a frame"""
                return x

            def load(self, path):
                """Load a frame"""
                return path
        ''',
}


@pytest.mark.parametrize("dynamic", [False, True], ids=["static", "dynamic"])
def test_a_module_reference_publishes_the_package_level_names(
    make_reference: MakeReference, dynamic
):
    ref = make_reference(
        {
            "package": PACKAGE,
            "dynamic": dynamic,
            "sections": MODULE_LAYOUT,
        },
        package_files=FILES,
    )

    entries = {e.name: e for e in create_inventory(PACKAGE, "1", ref.items).entries}

    findinds = entries[f"{PACKAGE}.findinds"]
    assert findinds.uri == f"reference/maths.html#{PACKAGE}.maths.findinds"
    assert findinds.dispname == f"{PACKAGE}.maths.findinds"
    assert findinds.role == "function"

    # A documented member of a re-exported class is reachable through it.
    method = entries[f"{PACKAGE}.Frame.findinds"]
    assert method.uri == entries[f"{PACKAGE}.frames.Frame.findinds"].uri
    assert method.role == "method"

    # A re-export under another name, and a private import, which is no export.
    assert entries[f"{PACKAGE}.plus"].uri == entries[f"{PACKAGE}.maths.add"].uri
    assert f"{PACKAGE}._os" not in entries

    # The documented items keep the short names they claim.
    assert all(not item.aliases for item in ref.items if item.dispname is not None)


def test_a_package_level_reference_publishes_no_further_names(make_reference: MakeReference):
    ref = make_reference(
        {
            "package": PACKAGE,
            "dynamic": False,
            "sections": [{"title": "API", "contents": [{"name": "findinds"}, {"name": "Frame"}]}],
        },
        package_files=FILES,
    )

    documented_only = build_manifest(ref.resolved, dir=ref.settings.dir).items

    assert [item.name for item in ref.items] == [item.name for item in documented_only]


def _index(make_reference: MakeReference, sections: list[dict[str, object]]) -> Index:
    """Build the index the build and `great-docs lint` resolve references against"""
    ref = make_reference(
        {"package": PACKAGE, "dynamic": False, "sections": sections}, package_files=FILES
    )
    inventory = create_inventory(PACKAGE, "1", ref.items)
    return build_index(inventory, AliasClaims.make(ref.items), [])


@pytest.mark.parametrize("sections", [MODULE_LAYOUT, PACKAGE_LAYOUT], ids=["modules", "package"])
def test_a_name_reexported_from_a_submodule_outranks_a_method(
    make_reference: MakeReference, sections
):
    index = _index(make_reference, sections)

    assert "findinds" not in index.dropped
    assert index.names["findinds"] == index.names[f"{PACKAGE}.findinds"]
    assert index.names["Frame.findinds"] == index.names[f"{PACKAGE}.Frame.findinds"]
    assert index.names["findinds"] != index.names["Frame.findinds"]


def test_a_name_defined_in_the_package_ties_with_a_method(make_reference: MakeReference):
    index = _index(make_reference, PACKAGE_LAYOUT)

    assert index.dropped["load"] == (f"{PACKAGE}.Frame.load", f"{PACKAGE}.load")
