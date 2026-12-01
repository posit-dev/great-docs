"""
Publish the package-level paths of objects a module-laid-out reference documents
"""

from __future__ import annotations

import pytest

from great_docs._apiref.collect import build_manifest
from great_docs._apiref.inventory import create_inventory
from tests.support import MakeReference

PACKAGE = "reexport_demo"

FILES = {
    "__init__.py": '''
        """Demo package"""
        from .maths import *
        from .frames import *
        from .maths import add as plus
        import os as _os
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
            "sections": [{"title": "Modules", "contents": [{"name": "maths"}, {"name": "frames"}]}],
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

    # The documented items keep the short names, so `findinds` stays as ambiguous as before.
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
