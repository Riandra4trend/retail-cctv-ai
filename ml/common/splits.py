"""Leakage-free dataset splitting: frames from the same clip (or track) always stay in one split."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Hashable, Sequence


def _stable_fraction(key: str, seed: int) -> float:
    digest = hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()
    return int(digest[:12], 16) / float(16**12)


def group_split(
    groups: Sequence[Hashable],
    *,
    val: float = 0.15,
    test: float = 0.10,
    seed: int = 13,
) -> list[str]:
    """Assign each item to ``train``/``valid``/``test`` by hashing its group key.

    Deterministic (re-running gives the same split even when new clips are added) and
    leakage-free (all items of a group share a split). Returns one split name per item.
    """
    if not 0 <= val < 1 or not 0 <= test < 1 or val + test >= 1:
        raise ValueError("val and test must be fractions with val + test < 1")
    out: list[str] = []
    cache: dict[Hashable, str] = {}
    for g in groups:
        if g not in cache:
            f = _stable_fraction(str(g), seed)
            cache[g] = "test" if f < test else ("valid" if f < test + val else "train")
        out.append(cache[g])
    return out


def ensure_nonempty_splits(groups: Sequence[Hashable], splits: list[str]) -> list[str]:
    """Small datasets can hash every group into ``train``; move whole groups so that
    ``valid`` and ``test`` each get at least one group when there are >= 3 groups."""
    by_group: dict[Hashable, list[int]] = defaultdict(list)
    for i, g in enumerate(groups):
        by_group[g].append(i)
    if len(by_group) < 3:
        return splits
    present = {splits[idx[0]] for idx in by_group.values()}
    ordered = sorted(by_group, key=lambda g: str(g))
    for needed in ("valid", "test"):
        if needed in present:
            continue
        train_groups = [g for g in ordered if splits[by_group[g][0]] == "train"]
        if len(train_groups) <= 1:
            break
        donor = train_groups[-1]
        for i in by_group[donor]:
            splits[i] = needed
        present.add(needed)
    return splits
