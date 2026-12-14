"""The Providers page of the platform admin, and the cost of runs."""

import time
from datetime import UTC, datetime

from sqlalchemy import select

from llmops_studio.audit import AuditLog
from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.client.gateway import GatewayChatClient
from llmops_studio.db import Database
from llmops_studio.db.tables import ProviderPriceRow
from llmops_studio.runs import RunUsage

from .client import GatewayAdminClient
from .models import EgressChange, PriceList, ProviderPrice, ProviderReport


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
        self._providers_at = 0.0

    async def report(self, principal: Principal) -> ProviderReport:
        self._policy.require(principal, self.PERMISSION)
        return await self.admin.providers()

    async def set_allowlist(
        self, principal: Principal, change: EgressChange
    ) -> ProviderReport:
        self._policy.require(principal, self.PERMISSION)
        before = await self.admin.providers()
        report = await self.admin.set_allowlist(change.allowlist)
        async with self._database.session() as session, session.begin():
            AuditLog.add(
                session,
                principal.user_id,
                "gateway.egress",
                "gateway:allowlist",
                reason=change.reason,
                detail={"before": before.allowlist, "after": report.allowlist},
            )
        return report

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
