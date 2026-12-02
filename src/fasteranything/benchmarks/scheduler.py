"""Deterministic balanced block scheduling (AB/BA and Williams balanced multi-target)."""

from __future__ import annotations

import hashlib
import random
from collections.abc import Sequence

from .models import BlockSchedule


def derive_schedule_seed(
    benchmark_plan_sha256: str,
    target_set_sha256: str,
    *,
    salt: str = "fasteranything-benchmarks-v1",
) -> int:
    """Derive a reproducible 64-bit integer seed from fixed plan and target-set digests."""
    digest = hashlib.sha256(
        f"{salt}:{benchmark_plan_sha256}:{target_set_sha256}".encode("utf-8")
    ).digest()
    return int.from_bytes(digest[:8], "big")


def build_williams_square(n: int) -> list[list[int]]:
    """Build a balanced Williams design for ``n`` treatments.

    - For even ``n`` (including ``n == 2``, i.e. exact AB/BA), returns ``n`` rows
      balancing both position and first-order carryover effects.
    - For odd ``n >= 3``, returns ``2 * n`` rows (forward + reversed Williams squares)
      balancing both position and first-order carryover effects.
    """
    if n < 2:
        raise ValueError("Williams design requires at least 2 targets")

    first_row = [0]
    for step in range(1, n):
        if step % 2 == 1:
            first_row.append((step + 1) // 2)
        else:
            first_row.append(n - step // 2)

    forward = [[(value + shift) % n for value in first_row] for shift in range(n)]
    if n % 2 == 0:
        return forward
    reversed_rows = [list(reversed(row)) for row in forward]
    return [*forward, *reversed_rows]


def generate_block_schedule(
    target_ids: Sequence[str],
    block_ids: Sequence[str],
    *,
    seed: int,
) -> BlockSchedule:
    """Create a deterministic sequential block schedule for 2 or more targets.

    - For 2 targets: exact alternating AB/BA pairs across consecutive blocks.
    - For 3+ targets: seeded Williams balanced block cycles so every target appears
      equally across positions and neighbor transitions across each cycle.
    """
    targets = list(target_ids)
    blocks = list(block_ids)
    if len(targets) < 2 or len(set(targets)) != len(targets):
        raise ValueError("schedule requires at least 2 unique target_ids")
    if not blocks or len(set(blocks)) != len(blocks):
        raise ValueError("schedule requires at least 1 unique block_id")

    rng = random.Random(seed)
    n = len(targets)
    block_orders: dict[str, list[str]] = {}

    if n == 2:
        first, second = (targets[0], targets[1]) if rng.randrange(2) == 0 else (targets[1], targets[0])
        for idx, block_id in enumerate(blocks):
            block_orders[block_id] = [first, second] if idx % 2 == 0 else [second, first]
        return BlockSchedule(
            design="ab_ba",
            seed=seed,
            target_ids=targets,
            block_ids=blocks,
            block_orders=block_orders,
        )

    template = build_williams_square(n)
    cycle_len = len(template)
    cycle_rows: list[list[str]] = []
    for idx, block_id in enumerate(blocks):
        pos = idx % cycle_len
        if pos == 0:
            permuted_targets = targets.copy()
            rng.shuffle(permuted_targets)
            row_indices = list(range(cycle_len))
            rng.shuffle(row_indices)
            cycle_rows = [
                [permuted_targets[col] for col in template[row_i]] for row_i in row_indices
            ]
        block_orders[block_id] = cycle_rows[pos]

    return BlockSchedule(
        design="williams_balanced",
        seed=seed,
        target_ids=targets,
        block_ids=blocks,
        block_orders=block_orders,
    )
