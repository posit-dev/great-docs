"""
The homepage body for a project with no index page or README
"""

from __future__ import annotations

from urllib.parse import quote

__all__ = ["markdown"]


def markdown(
    package_name: str | None,
    description: str,
    *,
    reference_index: str | None,
    user_guide_entry: str | None,
) -> str:
    """
    Write a landing page from the package's name and description

    The page shows the description, a `pip install` command and links to the API reference
    and the user guide when the site has them.

    Parameters
    ----------
    package_name
        The package name, or `None` if it is unknown.
    description
        The package description, or `""` if it has none.
    reference_index
        The API reference index page relative to the project, or `None` when the site has
        no API reference.
    user_guide_entry
        The guide's first published page, or `None` when the site has no guide.

    Returns
    -------
    :
        The page body in Markdown, without front matter.
    """
    name = package_name or "Package"
    lines = [f"## {name}", ""]
    if description:
        lines += [description, ""]
    lines += ["### Installation", "", "```bash", f"pip install {name}", "```", ""]

    links: list[str] = []
    if reference_index is not None:
        links.append(f"- [API Reference]({reference_index}) — Full API documentation")
    if user_guide_entry is not None:
        links.append(f"- [User Guide]({quote(user_guide_entry)}) — Guides and tutorials")
    if links:
        lines += ["### Get Started", "", *links, ""]

    return "\n".join(lines) + "\n"
