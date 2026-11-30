"""Tests for the package root."""

import importlib
import importlib.metadata
import pkgutil
import re
from typing import Final

import steam_manager


def test_version_matches_the_installed_metadata() -> None:
    """The package reports the version it was installed with."""
    assert steam_manager.__version__ == importlib.metadata.version("steam-manager")


def test_version_is_a_release_number() -> None:
    """The version has the three numeric parts a release tag needs."""
    assert re.fullmatch(r"\d+\.\d+\.\d+", steam_manager.__version__)


# Its names are re-exported, and documented, on the package's own page.
PAGED_ON_THE_PACKAGE: Final = {"steam_manager.db.schema.base"}


def test_each_package_with_all_lists_its_submodules() -> None:
    """The docs page each submodule a package lists, by the package's name for it: the module."""
    hidden = []
    for package in pkgutil.walk_packages(steam_manager.__path__, "steam_manager."):
        if not package.ispkg:
            continue
        module = importlib.import_module(package.name)
        if not hasattr(module, "__all__"):
            continue
        for sub in pkgutil.iter_modules(module.__path__):
            name = f"{package.name}.{sub.name}"
            attribute = getattr(module, sub.name, None)
            paged = sub.name in module.__all__ and getattr(attribute, "__name__", "") == name
            if sub.name[0] != "_" and not paged and name not in PAGED_ON_THE_PACKAGE:
                hidden.append(name)

    assert not hidden
