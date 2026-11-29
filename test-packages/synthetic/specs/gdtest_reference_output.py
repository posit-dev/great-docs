"""
gdtest_reference_output — API and CLI references under a configured directory.

Dimensions: A1, B1, C1, D1, E1+E6, F6, G1, H7
Focus: `reference.output: api`. The API reference index, its object pages and the
CLI reference publish under `api/` and `api/cli/` instead of `reference/`. The
navbar's Reference link, both sidebars, the reference switcher, keyboard
navigation, `objects.inv`, `llms.txt` and the sitemap all use `api/`, and the
site has no `reference/` directory.
"""

SPEC = {
    "name": "gdtest_reference_output",
    "description": "API and CLI references published under api/ via reference.output",
    "dimensions": ["A1", "B1", "C1", "D1", "E1", "E6", "F6", "G1", "H7"],
    "pyproject_toml": {
        "project": {
            "name": "gdtest-reference-output",
            "version": "0.1.0",
            "description": "A package whose references publish under api/",
            "scripts": {
                "gdtest-ro": "gdtest_reference_output.cli:main",
            },
        },
        "build-system": {
            "requires": ["setuptools"],
            "build-backend": "setuptools.build_meta",
        },
    },
    "files": {
        "gdtest_reference_output/__init__.py": '''\
            """A package whose API and CLI references publish under api/."""

            __version__ = "0.1.0"
            __all__ = ["Greeter", "greet"]


            class Greeter:
                """
                A greeter that remembers its greeting.

                Parameters
                ----------
                greeting
                    The word that starts every greeting.
                """

                def __init__(self, greeting: str = "Hello"):
                    self.greeting = greeting

                def greet(self, name: str) -> str:
                    """
                    Greet someone.

                    Parameters
                    ----------
                    name
                        Who to greet.

                    Returns
                    -------
                    str
                        The greeting. See also [](`~gdtest_reference_output.greet`).
                    """
                    return f"{self.greeting}, {name}!"


            def greet(name: str) -> str:
                """
                Greet someone with the default greeting.

                Uses [](`~gdtest_reference_output.Greeter`).

                Parameters
                ----------
                name
                    Who to greet.

                Returns
                -------
                str
                    The greeting.
                """
                return Greeter().greet(name)
        ''',
        "gdtest_reference_output/cli.py": '''\
            """CLI entry point using Click."""

            import click


            @click.command()
            @click.argument("name")
            @click.option("--greeting", "-g", default="Hello", help="The greeting word.")
            def main(name: str, greeting: str) -> None:
                """Greet NAME from the command line."""
                click.echo(f"{greeting}, {name}!")
        ''',
        "README.md": """\
            # gdtest-reference-output

            A test package whose references publish under `api/`.
        """,
    },
    "config": {
        "reference": {
            "output": "api",
        },
        "cli": {
            "enabled": True,
        },
    },
    "expected": {
        "detected_name": "gdtest-reference-output",
        "detected_module": "gdtest_reference_output",
        "detected_parser": "numpy",
        "export_names": ["Greeter", "greet"],
        "num_exports": 2,
        "section_titles": ["Classes", "Functions"],
        "has_user_guide": False,
        "cli_enabled": True,
        "coverage_exclude": ["nodoc", "bigcl", "ug", "supp", "hdg"],
    },
}
