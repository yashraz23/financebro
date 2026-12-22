"""Splitting a shared cost between group members (SPEC §7.2; docs/money-core.md).

Every function returns one integer per member, in member order, that adds up exactly to the total.
Equal, shares and percent splits use the largest-remainder rule: each member gets the floor of
their exact share, then leftover units go one at a time to the largest remainders, ties going to
the earlier member. A negative total (a refund) is split by its absolute value and negated.
"""

from collections.abc import Sequence

BASIS_POINTS_TOTAL = 10_000


class SplitError(ValueError):
    """The split can't be done as asked (bad weights, or amounts that don't add up)."""


def _check_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SplitError(f"{name} must be an int")
    return value


def _largest_remainder(total_minor: int, weights: Sequence[int]) -> list[int]:
    total = _check_int(total_minor, "total_minor")
    weight_sum = sum(weights)
    if weight_sum <= 0:
        raise SplitError("weights must add up to more than 0")
    sign, magnitude = (-1, -total) if total < 0 else (1, total)

    floors: list[int] = []
    remainders: list[int] = []
    for w in weights:
        q, r = divmod(magnitude * w, weight_sum)
        floors.append(q)
        remainders.append(r)

    leftover = magnitude - sum(floors)  # always 0 <= leftover < len(weights)
    # Largest remainder first; ties go to the earlier member (smaller index).
    order = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
    for i in order[:leftover]:
        floors[i] += 1
    return [sign * share for share in floors]


def split_equal(total_minor: int, members: int) -> list[int]:
    """$100.00 by 3 -> [3334, 3333, 3333]."""
    count = _check_int(members, "members")
    if count < 1:
        raise SplitError("a split needs at least one member")
    return _largest_remainder(total_minor, [1] * count)


def split_shares(total_minor: int, shares: Sequence[int]) -> list[int]:
    """$80.00 by shares 2, 1, 1 -> [4000, 2000, 2000]."""
    if not shares:
        raise SplitError("a split needs at least one member")
    for s in shares:
        if _check_int(s, "share") < 1:
            raise SplitError("each share must be a whole number of at least 1")
    return _largest_remainder(total_minor, list(shares))


def split_percent(total_minor: int, basis_points: Sequence[int]) -> list[int]:
    """Percentages in basis points (25% = 2500), which must add up to exactly 10000."""
    if not basis_points:
        raise SplitError("a split needs at least one member")
    for bp in basis_points:
        if _check_int(bp, "basis points") < 0:
            raise SplitError("percentages can't be negative")
    if sum(basis_points) != BASIS_POINTS_TOTAL:
        raise SplitError("percentages must add up to exactly 100%")
    return _largest_remainder(total_minor, list(basis_points))


def split_exact(total_minor: int, amounts: Sequence[int]) -> list[int]:
    """Exact amounts per member, which must add up to the total."""
    total = _check_int(total_minor, "total_minor")
    if not amounts:
        raise SplitError("a split needs at least one member")
    values = [_check_int(a, "amount") for a in amounts]
    if sum(values) != total:
        raise SplitError(f"the amounts add up to {sum(values)}, not {total}")
    return values
