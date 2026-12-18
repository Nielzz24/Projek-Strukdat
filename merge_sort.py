"""Stable merge sort for application collections."""

from collections.abc import Callable, Iterable
from typing import Any, TypeVar

T = TypeVar("T")


def merge_sort(
    items: Iterable[T],
    *,
    key: Callable[[T], Any] | None = None,
    reverse: bool = False,
) -> list[T]:
    """Return a stable merge-sorted list without modifying the input."""
    values = [
        (key(item) if key is not None else item, item)
        for item in items
    ]
    width = 1

    while width < len(values):
        merged: list[tuple[Any, T]] = []
        step = width * 2
        for start in range(0, len(values), step):
            middle = min(start + width, len(values))
            end = min(start + step, len(values))
            left = start
            right = middle

            while left < middle and right < end:
                left_key = values[left][0]
                right_key = values[right][0]
                take_left = (
                    not left_key < right_key
                    if reverse
                    else not right_key < left_key
                )
                if take_left:
                    merged.append(values[left])
                    left += 1
                else:
                    merged.append(values[right])
                    right += 1

            merged.extend(values[left:middle])
            merged.extend(values[right:end])

        values = merged
        width = step

    return [item for _, item in values]
