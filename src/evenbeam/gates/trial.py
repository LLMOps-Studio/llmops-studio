"""What a changed gate would say about gates that already ran."""

from .models import GateSummary, Suite


class SuiteTrial:
    """Applies the limits of a suite to the saved figures of a gate. No model
    is called, so a check without saved figures has no answer yet."""

    PASS = "PASS"
    FAIL = "FAIL"
    NOT_ENOUGH_DATA = "NOT_ENOUGH_DATA"
    # The figures do not tell it: a new check, or an old gate.
    UNKNOWN = "UNKNOWN"

    def __init__(self, suite: Suite) -> None:
        self._suite = suite

    def verdict(self, summary: GateSummary) -> tuple[str, str]:
        """The verdict, and the first reason when it is not PASS."""
        failed, few, unknown = [], [], []
        rates = {rate.name: rate for rate in summary.rates}
        for name, limit in self._suite.rate_limits().items():
            rate = rates.get(name)
            if rate is None:
                unknown.append(f"{name}: these gates did not run it")
            elif rate.n < self._suite.min_n.rate:
                few.append(f"{name}: {rate.n} rows, it needs {self._suite.min_n.rate}")
            elif rate.lower < limit:
                failed.append(f"{name}: {rate.lower:.2f} < {limit:.2f}")
        latency = self._suite.checks.latency
        if latency is not None:
            if summary.latency is None:
                unknown.append("latency: not measured")
            elif summary.latency.p95 > latency.p95_max_s:
                failed.append(
                    f"latency: {summary.latency.p95:.1f} s > {latency.p95_max_s:g} s"
                )
        if self._suite.checks.vs_baseline is not None:
            failed += [
                f"{check.name}: worse than production"
                for check in summary.checks
                if check.kind not in ("rate", "latency") and check.verdict == self.FAIL
            ]
        for verdict, reasons in (
            (self.FAIL, failed),
            (self.NOT_ENOUGH_DATA, few),
            (self.UNKNOWN, unknown),
        ):
            if reasons:
                return verdict, reasons[0]
        return self.PASS, ""
