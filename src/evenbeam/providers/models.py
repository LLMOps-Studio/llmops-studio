"""Providers of the gateway, the egress allowlist and token prices."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, SecretStr


class ProviderStatus(BaseModel):
    """One provider of the gateway. The value of a key is never shown."""

    name: str
    kind: str
    local: bool
    host: str
    key_env: str
    key_set: bool
    # app: entered in the app; env: from the .env file; none: no key.
    # "" from a gateway before v1.1.
    key_source: str = ""
    # True: egress lets requests reach this provider.
    allowed: bool
    # True: a server that an admin added in the app.
    added: bool = False


class ModelStatus(BaseModel):
    """A model name of the gateway that is not one of the local Ollama."""

    name: str
    provider: str
    model: str
    # True: an admin added it in the app.
    added: bool


class ProviderReport(BaseModel):
    egress_mode: str
    # True: EGRESS_LOCKED of the installation keeps the mode.
    egress_locked: bool = False
    allowlist: list[str]
    providers: list[ProviderStatus]
    models: list[ModelStatus] = Field(default_factory=list)


class UpstreamModels(BaseModel):
    """The models that a provider offers with its key."""

    provider: str
    models: list[str]


class OllamaServer(BaseModel):
    """An address with an answer from Ollama."""

    url: str
    models: list[str]
    this_computer: bool


class OllamaReport(BaseModel):
    """The Ollama in use, and the ones found on this computer."""

    url: str
    connected: bool
    # True: an admin chose the address in the app.
    changed: bool
    found: list[OllamaServer]


class ModelPlace(BaseModel):
    """Where a model of the gateway runs."""

    name: str
    # None: the gateway does not tell it.
    provider: str | None = None
    # True: the model runs on a server of this installation, so no text
    # leaves it. None: not known.
    local: bool | None = None


class EgressChange(BaseModel):
    """The egress mode and the hosts of remote providers that the gateway
    may reach. None: no change. In local-only mode no remote host is
    reachable, whatever the list."""

    mode: Literal["local-only", "allowlist"] | None = None
    allowlist: list[str] | None = Field(default=None, max_length=50)
    reason: str = Field(default="", max_length=500)


class ProviderKeyChange(BaseModel):
    """A key goes in only: no answer and no audit entry has it."""

    key: SecretStr = Field(min_length=8, max_length=500)


class ProviderAdd(BaseModel):
    """An OpenAI-compatible server, for example vLLM or LM Studio."""

    base_url: str = Field(min_length=8, max_length=300)


class ModelAdd(BaseModel):
    """A model of a provider, and the name that agents use for it."""

    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")
    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=200)


class OllamaChange(BaseModel):
    """None: the first address of the installation."""

    url: str | None = Field(default=None, max_length=300)


class ProviderAccess(BaseModel):
    """The projects that may use a provider. None: every project."""

    provider: str = Field(min_length=1, max_length=64)
    projects: list[str] | None = None


class ProjectName(BaseModel):
    """A project as an admin sees it in a choice: its name, no content."""

    slug: str
    name: str
    # None: a personal project.
    team: str | None = None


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
