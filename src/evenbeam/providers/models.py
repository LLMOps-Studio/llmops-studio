"""Providers of the gateway, the egress allowlist and token prices."""

from datetime import datetime

from pydantic import BaseModel, Field


class ProviderStatus(BaseModel):
    """One provider of the gateway. The value of a key is never shown."""

    name: str
    kind: str
    local: bool
    host: str
    key_env: str
    key_set: bool
    # True: egress lets requests reach this provider.
    allowed: bool


class ProviderReport(BaseModel):
    egress_mode: str
    allowlist: list[str]
    providers: list[ProviderStatus]


class ModelPlace(BaseModel):
    """Where a model of the gateway runs."""

    name: str
    # None: the gateway does not tell it.
    provider: str | None = None
    # True: the model runs on a server of this installation, so no text
    # leaves it. None: not known.
    local: bool | None = None


class EgressChange(BaseModel):
    """The hosts of remote providers that the gateway may reach. In
    local-only mode no remote host is reachable, whatever the list."""

    allowlist: list[str] = Field(max_length=50)
    reason: str = Field(default="", max_length=500)


class ProviderAccess(BaseModel):
    """The projects that may use a provider. None: every project."""

    provider: str = Field(min_length=1, max_length=64)
    projects: list[str] | None = None


class ProviderAccessChange(BaseModel):
    # None: open the provider to every project again.
    projects: list[str] | None = Field(default=None, max_length=500)
    reason: str = Field(default="", max_length=500)


class ProviderPrice(BaseModel):
    """Price per 1M tokens, in the currency the admin uses. 0: free."""

    provider: str = Field(min_length=1, max_length=64)
    input_per_million: float = Field(default=0.0, ge=0)
    output_per_million: float = Field(default=0.0, ge=0)
    updated_at: datetime | None = None


class PriceList(BaseModel):
    prices: list[ProviderPrice] = Field(max_length=100)
