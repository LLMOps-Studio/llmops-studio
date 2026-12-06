"""Quantiles from Prometheus histogram buckets."""

import math
from collections.abc import Iterable


class Histogram:
    """Cumulative bucket counts by upper bound, merged over label sets.

    The quantile interpolates linearly inside the bucket, like PromQL's
    histogram_quantile. A quantile in the +Inf bucket gives the highest
    finite bound: the true value is at least that.
    """

    def __init__(self) -> None:
        self._buckets: dict[float, float] = {}

    def add(self, upper_bound: float, cumulative_count: float) -> None:
        self._buckets[upper_bound] = (
            self._buckets.get(upper_bound, 0.0) + cumulative_count
        )

    def merge(self, others: Iterable["Histogram"]) -> "Histogram":
        merged = Histogram()
        for histogram in (self, *others):
            for bound, count in histogram._buckets.items():
                merged.add(bound, count)
        return merged

    @property
    def count(self) -> int:
        return int(self._buckets.get(math.inf, 0.0))

    def quantile(self, q: float) -> float | None:
        total = self._buckets.get(math.inf, 0.0)
        if total <= 0:
            return None
        rank = q * total
        lower_bound, lower_count = 0.0, 0.0
        finite = sorted(bound for bound in self._buckets if bound != math.inf)
        for bound in finite:
            count = self._buckets[bound]
            if count >= rank:
                if count == lower_count:
                    return bound
                share = (rank - lower_count) / (count - lower_count)
                return lower_bound + (bound - lower_bound) * share
            lower_bound, lower_count = bound, count
        return finite[-1] if finite else None
