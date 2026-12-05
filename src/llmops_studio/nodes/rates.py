"""Builds Rate payloads with the shared Wilson interval."""

from llmops_common.stats.proportions import WilsonScore

from .payloads import Rate


class RateBuilder:
    def __init__(self, confidence: float = 0.95) -> None:
        self.confidence = confidence

    def of(self, name: str, k: int, n: int) -> Rate:
        """``k`` successes of ``n``. With n = 0 the interval is [0, 1]: no
        evidence either way, which the gate reports as NOT_ENOUGH_DATA."""
        if n == 0:
            return Rate(
                name=name,
                k=0,
                n=0,
                proportion=0.0,
                lower=0.0,
                upper=1.0,
                confidence=self.confidence,
            )
        interval = WilsonScore.interval(k, n, self.confidence)
        return Rate(
            name=name,
            k=k,
            n=n,
            proportion=interval.proportion,
            lower=interval.lower,
            upper=interval.upper,
            confidence=self.confidence,
        )
