from __future__ import annotations

from pathlib import Path

from grudgekeep.replay.bundle import Bundle, BundleError, load


def load_all(directory: Path) -> list[Bundle]:
    directory = Path(directory)
    if not directory.is_dir():
        return []
    bundles = []
    for path in sorted(directory.glob("*.json")):
        try:
            bundles.append(load(path))
        except (BundleError, ValueError, KeyError, TypeError) as err:
            raise BundleError(f"{path.name}: {err}") from None
    return sorted(bundles, key=lambda b: b.id)


def find(directory: Path, key: str) -> Bundle:
    matches = [b for b in load_all(directory) if key and b.id.startswith(key)]
    exact = [b for b in matches if b.id == key]
    if exact:
        return exact[0]
    if not matches:
        raise BundleError(f"no saved test matches {key!r} in {directory}")
    if len(matches) > 1:
        raise BundleError(f"{key!r} matches more than one saved test: {[b.id for b in matches]}")
    return matches[0]
