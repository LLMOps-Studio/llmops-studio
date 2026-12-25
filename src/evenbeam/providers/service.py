"""The Providers page of the platform admin, the projects that may use
each provider, and the cost of runs."""

import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select

from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.client.gateway import GatewayChatClient
from evenbeam.db import Database
from evenbeam.db.tables import (
    ProjectRow,
    ProviderLimitRow,
    ProviderPriceRow,
    ProviderProjectRow,
    TeamRow,
)
from evenbeam.errors import ConflictError, ForbiddenError, NotFoundError, StudioError
from evenbeam.projects import ProjectScope
from evenbeam.runs import RunUsage

from .client import GatewayAdminClient
from .models import (
    EgressChange,
    ModelAdd,
    ModelPlace,
    OllamaReport,
    PriceList,
    ProjectName,
    ProviderAccess,
    ProviderAccessChange,
    ProviderPrice,
    ProviderReport,
    UpstreamModels,
)


class ProviderService:
    PERMISSION = "platform.admin"
    # How long the model -> provider map of the gateway is kept.
    PROVIDERS_TTL_S = 60.0

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        admin: GatewayAdminClient,
        gateway: GatewayChatClient,
    ) -> None:
        self._database = database
        self._policy = policy
        self.admin = admin
        self.gateway = gateway
        self._providers: dict[str, str] = {}
        self._providers_at = float("-inf")
        self._local: dict[str, bool] = {}
        self._local_at = float("-inf")
        self._scope = ProjectScope(policy)

    async def report(self, principal: Principal) -> ProviderReport:
        self._policy.require(principal, self.PERMISSION)
        return await self.admin.providers()

    async def set_egress(
        self, principal: Principal, change: EgressChange
    ) -> ProviderReport:
        """Change the egress mode, the allowlist, or both. Audit:
        gateway.egress."""
        self._policy.require(principal, self.PERMISSION)
        before = await self.admin.providers()
        report = await self.admin.set_egress(change.mode, change.allowlist)
        detail = {"before": before.allowlist, "after": report.allowlist}
        if before.egress_mode != report.egress_mode:
            detail["mode"] = [before.egress_mode, report.egress_mode]
        await self._changed(
            principal, "gateway.egress", "gateway:allowlist", detail, change.reason
        )
        return report

    async def set_key(
        self, principal: Principal, provider: str, key: str | None
    ) -> ProviderReport:
        """Send a provider key to the gateway, or forget it (None). The audit
        entry says who and when, never the key."""
        self._policy.require(principal, self.PERMISSION)
        report = await self.admin.set_key(provider, key)
        action = "provider.key.set" if key else "provider.key.remove"
        await self._changed(principal, action, f"provider:{provider}")
        return report

    async def add_provider(
        self, principal: Principal, name: str, base_url: str
    ) -> ProviderReport:
        self._policy.require(principal, self.PERMISSION)
        report = await self.admin.add_provider(name, base_url)
        await self._changed(
            principal, "provider.add", f"provider:{name}", {"base_url": base_url}
        )
        return report

    async def remove_provider(self, principal: Principal, name: str) -> ProviderReport:
        self._policy.require(principal, self.PERMISSION)
        report = await self.admin.remove_provider(name)
        await self._changed(principal, "provider.remove", f"provider:{name}")
        return report

    async def upstream_models(
        self, principal: Principal, provider: str
    ) -> UpstreamModels:
        """The models that a provider offers; this tests its key too."""
        self._policy.require(principal, self.PERMISSION)
        return await self.admin.upstream_models(provider)

    async def add_model(self, principal: Principal, body: ModelAdd) -> ProviderReport:
        self._policy.require(principal, self.PERMISSION)
        report = await self.admin.add_model(body.name, body.provider, body.model)
        await self._changed(
            principal,
            "model.add",
            f"model:{body.name}",
            {"provider": body.provider, "model": body.model},
        )
        return report

    async def remove_model(self, principal: Principal, name: str) -> ProviderReport:
        self._policy.require(principal, self.PERMISSION)
        report = await self.admin.remove_model(name)
        await self._changed(principal, "model.remove", f"model:{name}")
        return report

    async def ollama(self, principal: Principal) -> OllamaReport:
        self._policy.require(principal, self.PERMISSION)
        return await self.admin.ollama()

    async def set_ollama(self, principal: Principal, url: str | None) -> OllamaReport:
        """Use the Ollama at ``url`` for the next request."""
        self._policy.require(principal, self.PERMISSION)
        report = await self.admin.set_ollama(url)
        await self._changed(
            principal, "gateway.ollama", "provider:ollama", {"url": report.url}
        )
        return report

    async def _changed(
        self,
        principal: Principal,
        action: str,
        target: str,
        detail: dict[str, Any] | None = None,
        reason: str = "",
    ) -> None:
        """Forget what the gateway said before, and write the audit entry."""
        self._providers_at = self._local_at = float("-inf")
        async with self._database.session() as session, session.begin():
            AuditLog.add(
                session,
                principal.user_id,
                action,
                target,
                reason=reason,
                detail=detail,
            )

    async def prices(self, principal: Principal) -> PriceList:
        self._policy.require(principal, self.PERMISSION)
        return PriceList(prices=list((await self._price_rows()).values()))

    async def set_prices(self, principal: Principal, body: PriceList) -> PriceList:
        """Replace the price of each provider in ``body``; others stay."""
        self._policy.require(principal, self.PERMISSION)
        now = datetime.now(UTC)
        async with self._database.session() as session, session.begin():
            for price in body.prices:
                row = await session.get(ProviderPriceRow, price.provider)
                if row is None:
                    row = ProviderPriceRow(provider=price.provider)
                    session.add(row)
                row.input_per_million = price.input_per_million
                row.output_per_million = price.output_per_million
                row.updated_by = principal.user_id
                row.updated_at = now
            AuditLog.add(
                session,
                principal.user_id,
                "provider.prices",
                "providers",
                detail={
                    "prices": [
                        price.model_dump(exclude={"updated_at"})
                        for price in body.prices
                    ]
                },
            )
        return PriceList(prices=list((await self._price_rows()).values()))

    # ------------------------------------------------- provider access

    async def access(self, principal: Principal) -> list[ProviderAccess]:
        """The providers that only some projects may use."""
        self._policy.require(principal, self.PERMISSION)
        async with self._database.session() as session:
            return await self._access(session)

    async def project_names(self, principal: Principal) -> list[ProjectName]:
        """Every project that is not archived, by name only: an admin opens
        a provider also to the projects of a team that they are not in."""
        self._policy.require(principal, self.PERMISSION)
        async with self._database.session() as session:
            rows = await session.execute(
                select(ProjectRow.slug, ProjectRow.name, TeamRow.slug)
                .outerjoin(TeamRow, TeamRow.id == ProjectRow.team_id)
                .where(ProjectRow.archived_at.is_(None))
            )
            names = [
                ProjectName(slug=slug, name=name, team=team)
                for slug, name, team in rows.tuples()
            ]
        return sorted(names, key=lambda item: item.name.lower())

    async def set_access(
        self, principal: Principal, provider: str, change: ProviderAccessChange
    ) -> list[ProviderAccess]:
        """Open ``provider`` to the projects of ``change`` only, or to every
        project (None). Audit: provider.projects."""
        self._policy.require(principal, self.PERMISSION)
        async with self._database.session() as session, session.begin():
            before = {a.provider: a.projects for a in await self._access(session)}
            await session.execute(
                delete(ProviderProjectRow).where(
                    ProviderProjectRow.provider == provider
                )
            )
            limit = await session.get(ProviderLimitRow, provider)
            if change.projects is None:
                if limit is not None:
                    await session.delete(limit)
            else:
                if limit is None:
                    limit = ProviderLimitRow(provider=provider)
                    session.add(limit)
                limit.updated_by = principal.user_id
                limit.updated_at = datetime.now(UTC)
                for slug in sorted(set(change.projects)):
                    project = await session.scalar(
                        select(ProjectRow).where(ProjectRow.slug == slug)
                    )
                    if project is None:
                        raise NotFoundError(f"project '{slug}' does not exist")
                    session.add(
                        ProviderProjectRow(provider=provider, project_id=project.id)
                    )
            AuditLog.add(
                session,
                principal.user_id,
                "provider.projects",
                f"provider:{provider}",
                reason=change.reason,
                detail={"before": before.get(provider), "after": change.projects},
            )
            await session.flush()
            return await self._access(session)

    async def check(
        self, principal: Principal, project_id: int, models: set[str]
    ) -> None:
        """403 when a model of ``models`` runs on a provider that the project
        may not use. Audit: provider.denied."""
        if not models:
            return
        async with self._database.session() as session:
            limited = await self._limited(session)
            if not limited:
                return
            providers = await self._model_providers()
            if not providers:
                raise ConflictError(
                    "the gateway does not answer: the providers of the models"
                    " cannot be checked"
                )
            allowed = set(
                await session.scalars(
                    select(ProviderProjectRow.provider).where(
                        ProviderProjectRow.project_id == project_id
                    )
                )
            )
            denied = sorted(
                {
                    (model, providers[model])
                    for model in models
                    if providers.get(model) in limited
                    and providers[model] not in allowed
                }
            )
            if not denied:
                return
            project = await session.get(ProjectRow, project_id)
            slug = project.slug if project else str(project_id)
        async with self._database.session() as session, session.begin():
            AuditLog.add(
                session,
                principal.user_id,
                "provider.denied",
                f"project:{slug}",
                detail={
                    "models": [m for m, _ in denied],
                    "providers": [p for _, p in denied],
                },
                project_id=project_id,
            )
        model, provider = denied[0]
        raise ForbiddenError(
            f"project '{slug}' may not use provider '{provider}' (model '{model}')"
        )

    async def models_in(
        self, principal: Principal, project: str, models: list[str]
    ) -> list[str]:
        """``models`` that ``project`` may use; the principal reads it."""
        async with self._database.session() as session:
            row = await self._scope.require(
                session, principal, project, "agent.read", write=False
            )
            project_id = row.id
        return await self.models_for(project_id, models)

    async def models_for(self, project_id: int, models: list[str]) -> list[str]:
        """``models`` without those that the project may not use."""
        async with self._database.session() as session:
            limited = await self._limited(session)
            if not limited:
                return models
            allowed = set(
                await session.scalars(
                    select(ProviderProjectRow.provider).where(
                        ProviderProjectRow.project_id == project_id
                    )
                )
            )
        providers = await self._model_providers()
        return [
            model
            for model in models
            if providers.get(model) not in limited or providers[model] in allowed
        ]

    @staticmethod
    async def _limited(session) -> set[str]:
        return set(await session.scalars(select(ProviderLimitRow.provider)))

    @staticmethod
    async def _access(session) -> list[ProviderAccess]:
        limits = list(await session.scalars(select(ProviderLimitRow.provider)))
        rows = await session.execute(
            select(ProviderProjectRow.provider, ProjectRow.slug).join(
                ProjectRow, ProjectRow.id == ProviderProjectRow.project_id
            )
        )
        projects: dict[str, list[str]] = {provider: [] for provider in limits}
        for provider, slug in rows:
            projects.setdefault(provider, []).append(slug)
        return [
            ProviderAccess(provider=provider, projects=sorted(slugs))
            for provider, slugs in sorted(projects.items())
        ]

    # ------------------------------------------------------------- cost

    async def price(self, usage: RunUsage) -> RunUsage:
        """Fill the provider and the cost of each model of ``usage``."""
        providers = await self._model_providers()
        prices = await self._price_rows()
        total = None
        for model in usage.models:
            model.provider = providers.get(model.model, model.provider)
            price = prices.get(model.provider)
            if price is None or (
                price.input_per_million == 0 and price.output_per_million == 0
            ):
                continue
            model.cost = (
                model.prompt_tokens * price.input_per_million
                + model.completion_tokens * price.output_per_million
            ) / 1_000_000
            total = (total or 0.0) + model.cost
        usage.cost = total
        return usage

    async def places(self, models: list[str]) -> list[ModelPlace]:
        """The provider of each model, and whether it is a local one."""
        providers = await self._model_providers()
        local = await self._local_providers()
        return [
            ModelPlace(
                name=model,
                provider=providers.get(model),
                local=local.get(providers.get(model, "")),
            )
            for model in models
        ]

    async def _local_providers(self) -> dict[str, bool]:
        """Provider -> runs on this installation; empty when not known."""
        if time.monotonic() - self._local_at > self.PROVIDERS_TTL_S:
            try:
                report = await self.admin.providers()
            except StudioError:
                return self._local
            self._local = {item.name: item.local for item in report.providers}
            self._local_at = time.monotonic()
        return self._local

    async def _model_providers(self) -> dict[str, str]:
        if time.monotonic() - self._providers_at > self.PROVIDERS_TTL_S:
            found = await self.gateway.model_providers()
            if found is not None:
                self._providers = found
                self._providers_at = time.monotonic()
        return self._providers

    async def _price_rows(self) -> dict[str, ProviderPrice]:
        async with self._database.session() as session:
            rows = (
                await session.scalars(
                    select(ProviderPriceRow).order_by(ProviderPriceRow.provider)
                )
            ).all()
        return {
            row.provider: ProviderPrice(
                provider=row.provider,
                input_per_million=row.input_per_million,
                output_per_million=row.output_per_million,
                updated_at=row.updated_at,
            )
            for row in rows
        }
