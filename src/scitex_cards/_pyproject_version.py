"""Find a source checkout and read its declared package version."""

from pathlib import Path

# Covers <root>/src/<package>/__init__.py without an unbounded walk.
_PYPROJECT_SEARCH_DEPTH = 5


def find_source_root(module_file: Path) -> Path | None:
    """Find the nearest pyproject.toml above the module, within the search limit."""
    current = module_file.parent
    for _ in range(_PYPROJECT_SEARCH_DEPTH):
        if (current / "pyproject.toml").is_file():
            return current
        if current.parent == current:
            break
        current = current.parent
    return None


def read_pyproject_version(root: Path) -> str | None:
    """Read the source's version without consulting installed metadata."""
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover - Python 3.10
        try:
            import tomli as tomllib
        except ModuleNotFoundError:
            return None

    try:
        with (root / "pyproject.toml").open("rb") as file:
            data = tomllib.load(file)
    except (OSError, ValueError):
        return None
    project = data.get("project")
    if isinstance(project, dict):
        version = project.get("version")
        if isinstance(version, str):
            return version
    return None
