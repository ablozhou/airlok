"""Trusted IAM configuration and provider contracts. No network or installs on import."""

from pathlib import Path
import os
import tomllib
from typing import Annotated, Literal, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .configuration import Name
from .models import Principal, SecurityError


class IdentityProvider(Protocol):
    def authenticate(self, token: str) -> Principal: ...


class TokenExchange(Protocol):
    def exchange(
        self, subject_token: str, *, tool: str, principal: Principal, permit: str
    ) -> str: ...


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Binding(Settings):
    subject: Name
    client_id: Name
    identity: Name


class Trust(Settings):
    issuer: Name
    jwks_file: Name | None = None
    jwks_url: Name | None = None
    ca_file: Name | None = None
    refresh_seconds: int = Field(default=300, ge=5, le=86400)
    algorithm: Literal["RS256", "ES256"] = "RS256"

    @model_validator(mode="after")
    def https(self):
        check_url(self.issuer)
        if bool(self.jwks_file) == bool(self.jwks_url):
            raise ValueError("Select exactly one JWKS source")
        if self.jwks_url:
            check_url(self.jwks_url)
        return self


def check_url(value):
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or "\\" in value
        or any(c.isspace() for c in value)
    ):
        raise ValueError("Expected a pinned HTTPS URL")


class OAuth(Trust):
    provider: Literal["keycloak", "jwt"]
    audience: Name
    bindings: list[Binding] = Field(min_length=1)
    max_lifetime: int = Field(default=900, ge=1, le=86400)

    @model_validator(mode="after")
    def unique(self):
        if len({(b.subject, b.client_id) for b in self.bindings}) != len(self.bindings):
            raise ValueError("Duplicate identity binding")
        return self


class Spire(Settings):
    refresh_seconds: int = Field(default=300, ge=5, le=86400)
    trust_domain: Annotated[str, StringConstraints(pattern=r"^[a-z0-9._-]{1,255}$")]
    audience: Name
    bundle_file: Name
    bindings: dict[Name, Name] = Field(min_length=1)

    @model_validator(mode="after")
    def domain(self):
        import re

        for subject in self.bindings:
            prefix = f"spiffe://{self.trust_domain}/"
            if (
                len(subject) > 2048
                or not subject.startswith(prefix)
                or any(
                    x in (".", "..") or not re.fullmatch(r"[a-zA-Z0-9._-]+", x)
                    for x in subject[len(prefix) :].split("/")
                )
            ):
                raise ValueError("Invalid SPIFFE ID or trust domain")
        return self


class Route(Settings):
    audience: Name
    scopes: list[Annotated[str, StringConstraints(pattern=r"^[\x21\x23-\x5B\x5D-\x7E]+$")]] = Field(
        min_length=1
    )


class ExternalSettings(Trust):
    endpoint: Name
    client_id: Name
    secret_env: Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]

    @model_validator(mode="after")
    def secure(self):
        check_url(self.endpoint)
        return self


class LocalSettings(Settings):
    issuer: Name
    key_file: Name
    rotation_seconds: int | None = Field(default=None, ge=3600)

    @model_validator(mode="after")
    def secure(self):
        check_url(self.issuer)
        return self


class STS(Settings):
    provider: Literal["local", "external"] = "external"
    local: LocalSettings | None = None
    external: ExternalSettings | None = None
    max_lifetime: int = Field(default=300, ge=1, le=3600)
    routes: dict[Name, Route] = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def legacy_external(cls, data):
        if isinstance(data, dict) and "endpoint" in data and "external" not in data:
            data = data.copy()
            data["external"] = {k: data.pop(k) for k in ExternalSettings.model_fields if k in data}
        return data

    @model_validator(mode="after")
    def selected(self):
        if getattr(self, self.provider) is None:
            raise ValueError("Missing selected STS settings")
        if (
            self.local
            and self.local.rotation_seconds
            and self.local.rotation_seconds <= self.max_lifetime
        ):
            raise ValueError("Rotation interval must exceed token lifetime")
        return self


class IAMConfig(Settings):
    version: Literal[1]
    delegates: list[Name] = Field(default_factory=list)
    local_tokens: dict[Name, Name] = Field(default_factory=dict)
    oauth: OAuth | None = None
    spire: Spire | None = None
    sts: STS | None = None

    @model_validator(mode="after")
    def providers(self):
        if self.local_tokens and (self.oauth or self.spire):
            raise ValueError("Static credentials require standalone identity mode")
        if not (self.oauth or self.spire or self.local_tokens):
            raise ValueError("Configure an identity provider")
        if self.sts and self.sts.provider == "external" and not self.oauth:
            raise ValueError("External STS requires an OAuth subject token")
        if self.sts and self.sts.provider == "local" and self.oauth:
            if self.sts.local.issuer == self.oauth.issuer:
                raise ValueError("Local STS must have a distinct issuer")
        return self

    @classmethod
    def load(cls, path):
        with Path(path).open("rb") as f:
            return cls.model_validate(tomllib.load(f))

    def requirements(self):
        external = self.sts and self.sts.provider == "external"
        network = external or (self.oauth and self.oauth.jwks_url)
        return ["PyJWT[crypto]>=2.10,<3"] + (["httpx>=0.27,<1"] if network else [])


class IAM:
    def __init__(
        self, providers: list[IdentityProvider], delegates, sts: TokenExchange | None = None
    ):
        self.providers = tuple(providers)
        self.delegates = delegates
        self.sts = sts

    def authenticate(self, token: str) -> Principal:
        for provider in self.providers:
            try:
                return provider.authenticate(token)
            except SecurityError:
                continue
        raise SecurityError("AUTHENTICATION_FAILED")

    @classmethod
    def load(cls, path, service, *, environ=None):
        from .plugins.federation import OAuthProvider, SpireProvider, EnterpriseSTS
        from .plugins.local_sts import LocalSTS, LocalTokens

        cfg = IAMConfig.load(path)
        root = Path(path).parent
        directory = service.policy.principal
        providers = []
        sts = None
        env = os.environ if environ is None else environ
        if cfg.local_tokens:
            providers.append(LocalTokens(cfg.local_tokens, service, env))
        if cfg.oauth:
            for b in cfg.oauth.bindings:
                directory(b.identity)
            oauth = OAuthProvider(cfg.oauth, root, service)
            providers.append(oauth)
            if cfg.sts and cfg.sts.provider == "external":
                sts = EnterpriseSTS(cfg.sts, root, oauth, env.get(cfg.sts.external.secret_env))
        if cfg.spire:
            for alias in cfg.spire.bindings.values():
                directory(alias)
            providers.append(SpireProvider(cfg.spire, root, service))
        if cfg.sts and cfg.sts.provider == "local":
            sts = LocalSTS(cfg.sts, root, providers, service)
        return cls(providers, {alias: directory(alias) for alias in cfg.delegates}, sts)
