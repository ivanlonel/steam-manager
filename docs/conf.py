"""Configure the Sphinx documentation site."""

from datetime import UTC, datetime
from functools import partial
from importlib.metadata import version as installed_version
from pathlib import Path
from typing import Final

import keyring
from cyclopts.docs.rst import generate_rst_docs

from steam_manager.cli import ask_secret, connect_to_steam, make_app

project: Final[str] = "steam-manager"
author: Final[str] = "Ivan Donisete Lonel"
copyright: Final[str] = f"2026, {author}"  # noqa: A001  # Sphinx reads this exact name
release: Final[str] = installed_version(project)
version: Final[str] = release

extensions: Final[list[str]] = [
    "sphinx.ext.autodoc",
    "sphinx.ext.autosummary",
    "sphinx.ext.intersphinx",
    "sphinx.ext.viewcode",
    "myst_parser",
    "sphinx_autodoc_typehints",  # after sphinx.ext.autodoc, whose output it post-processes
    "sphinx_copybutton",
    "sphinx_rtd_theme",
]
source_suffix: Final[dict[str, str]] = {".md": "markdown", ".rst": "restructuredtext"}
# The design and the plans are working documents for contributors, read on GitHub.
exclude_patterns: Final[list[str]] = ["_build", "superpowers"]

# Unresolved cross-references are warnings, and the build treats warnings as errors.
nitpicky: Final[bool] = True
# httpx2 documents itself with MkDocs, so there is no inventory to link its classes to.
# DeclarativeBase's attribute docstrings use SQLAlchemy's private shorthands (_orm., _schema.),
# which only its own documentation resolves.
nitpick_ignore_regex: Final[list[tuple[str, str]]] = [
    ("py:class", r"httpx2\..*"),
    # Protobuf publishes no inventory either, and its messages of _client.proto have no page.
    ("py:class", r"google\.protobuf\..*"),
    ("py:class", r"steam_manager\.steam\._client_pb2\..*"),
    # A class's own type parameter, which the type of one of its attributes can name.
    ("py:class", r"[A-Z]"),
    # FastAPI and Starlette document themselves with MkDocs, which publishes no inventory.
    ("py:(class|exc)", r"(fastapi|starlette)\..*"),
    ("py:class", r"_(orm|schema)\..*"),
]
# SQLAlchemy builds each mapped class's __init__ inside sqlalchemy.orm.instrumentation, whose
# TYPE_CHECKING block uses relative imports that can't run outside that package.
suppress_warnings: Final[list[str]] = ["sphinx_autodoc_typehints.guarded_import"]


def typehints_fixup_module_name(module: str) -> str:
    """
    Name a module as its documentation does, so that links to its members resolve.

    :param module: Where a class is defined.
    :return: Where it is documented.
    """
    return "sqlalchemy.types" if module == "sqlalchemy.sql.type_api" else module


autodoc_default_options: Final[dict[str, bool]] = {"members": True, "undoc-members": True}
autodoc_member_order: Final[str] = "bysource"
autosummary_generate: Final[bool] = True
# Honour a module's __all__ where it has one (models/lookups.py keeps pydantic's names out).
autosummary_ignore_module_all: Final[bool] = False
# Sphinx 9.2 waits forever for an inventory by default: CI's build once hung 20 minutes on one.
intersphinx_timeout: Final[int] = 30
intersphinx_mapping: Final[dict[str, tuple[str, None]]] = {
    "cyclopts": ("https://cyclopts.readthedocs.io/en/stable/", None),
    "pydantic": ("https://docs.pydantic.dev/latest/", None),
    "python": ("https://docs.python.org/3/", None),
    "rich": ("https://rich.readthedocs.io/en/stable/", None),
    "sqlalchemy": ("https://docs.sqlalchemy.org/en/21/", None),
}

myst_enable_extensions: Final[list[str]] = ["colon_fence", "deflist", "linkify", "substitution"]
_WHEEL: Final[str] = (
    f"https://github.com/ivanlonel/steam-manager/releases/download/v{release}/"
    f"steam_manager-{release}-py3-none-any.whl"
)
# A code block shows a substitution as written, so each command's whole block is one.
myst_substitutions: Final[dict[str, str]] = {
    "release": release,
    "install_block": f"```text\nuv tool install {_WHEEL}\n```",
    "install_extras_block": (
        f'```text\nuv tool install "steam-manager[web,parquet,excel] @ {_WHEEL}"\n```'
    ),
    "uvx_block": f"```text\nuvx --from {_WHEEL} steam-manager --help\n```",
}
# Links such as sync.md#augmented-steams-hourly-limit reach a page's sections.
myst_heading_anchors: Final[int] = 3

copybutton_exclude: Final[str] = ".linenos, .go, .gp"

html_theme: Final[str] = "sphinx_rtd_theme"


def write_command_reference(target: Path) -> None:
    """
    Write the command line's reference page from its commands' docstrings, as ``--help`` shows.

    :param target: The page to write.
    """
    # Nothing runs: the app is only read. STEAM_MANAGER_HOME spares the platform's lookup.
    app = make_app(
        environ={"STEAM_MANAGER_HOME": "unused"},
        connect=connect_to_steam,
        now=partial(datetime.now, UTC),
        credentials=keyring.get_keyring,
        read_secret=ask_secret,
        steam_folders=tuple,
    )
    page = "Commands\n========\n\n" + generate_rst_docs(app, recursive=True, no_root_title=True)
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(page.encode())  # LF on every platform, as the repository's files


write_command_reference(Path(__file__).parent / "reference" / "generated" / "commands.rst")
