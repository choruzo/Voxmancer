"""Package-level metadata tests."""

import voxmancer


def test_package_docstring_contains_slogan() -> None:
    assert voxmancer.__doc__ is not None
    assert "Summon words from sound." in voxmancer.__doc__


def test_package_version_unchanged() -> None:
    assert voxmancer.__version__ == "0.0.0"
