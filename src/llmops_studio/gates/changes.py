"""What differs between the inputs of two gates of the same version."""

from .models import InputChange, ResolvedInputs, ResolvedModel


class InputChanges:
    """Compares the resolved inputs field by field. A new Ollama digest, a
    new dataset or corpus sha256, another saved prompt or another suite file
    is a change: the version behaves differently or is measured differently.
    """

    MODEL_FIELDS = ("provider", "upstream", "digest")

    @classmethod
    def between(
        cls,
        before: ResolvedInputs,
        after: ResolvedInputs,
        before_suite: str,
        after_suite: str,
    ) -> list[InputChange]:
        changes: list[InputChange] = []
        if before_suite != after_suite:
            changes.append(
                InputChange(field="suite", before=before_suite, after=after_suite)
            )
        # A gate without a baseline (the nightly gate) does not compare it.
        roles = (
            ("candidate", "baseline", "judge")
            if after.baseline
            else ("candidate", "judge")
        )
        for role in roles:
            cls._models(changes, role, getattr(before, role), getattr(after, role))
        for name in ("dataset_sha256", "corpus_sha256", "prompt_ref"):
            old, new = getattr(before, name), getattr(after, name)
            if old != new:
                changes.append(
                    InputChange(
                        field=name,
                        before=None if old is None else str(old),
                        after=None if new is None else str(new),
                    )
                )
        return changes

    @classmethod
    def _models(
        cls,
        changes: list[InputChange],
        role: str,
        before: ResolvedModel | None,
        after: ResolvedModel | None,
    ) -> None:
        if before is None and after is None:
            return
        if before is None or after is None or before.name != after.name:
            changes.append(
                InputChange(
                    field=f"{role}.name",
                    before=before.name if before else None,
                    after=after.name if after else None,
                )
            )
            return
        for name in cls.MODEL_FIELDS:
            old, new = getattr(before, name), getattr(after, name)
            if old != new:
                changes.append(
                    InputChange(field=f"{role}.{name}", before=old, after=new)
                )

    @staticmethod
    def describe(changes: list[InputChange]) -> str:
        """One line for a report: ``candidate.digest a1b2 → c3d4; …``."""
        return "; ".join(
            f"{change.field} {(change.before or '-')[:12]} → {(change.after or '-')[:12]}"
            for change in changes
        )
