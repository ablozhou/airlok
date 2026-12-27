"""Pinned identity providers and a connector-side RFC 8693 client."""

import json
from urllib.parse import quote_plus

import jwt

from .identity import JWTAuthenticator
from .jwks import KeySource, tls_context
from ..models import SecurityError

ACCESS = "urn:ietf:params:oauth:token-type:access_token"


def verify(token, keys, audience, issuer=None):
    if not isinstance(token, str) or len(token) > 16384:
        raise ValueError("Invalid token")
    header = jwt.get_unverified_header(token)
    if set(header) - {"typ", "alg", "kid"}:
        raise ValueError("Unsupported header")
    if issuer is None and header.get("typ", "JWT") not in ("JWT", "JOSE"):
        raise ValueError("Invalid SVID header")
    keys = keys.snapshot(header.get("kid"))
    key = (
        keys[header["kid"]]
        if "kid" in header
        else next(iter(keys.values()))
        if len(keys) == 1
        else None
    )
    if not key or header["alg"] != key.algorithm_name:
        raise ValueError("Invalid signing key")
    required = ["exp", "aud", "sub"] + (["iss", "iat"] if issuer else [])
    claims = jwt.decode(
        token,
        key.key,
        algorithms=[key.algorithm_name],
        audience=audience,
        issuer=issuer,
        options={"require": required},
    )
    if type(claims["exp"]) is not int:
        raise ValueError("Invalid expiration")
    return claims


class OAuthProvider(JWTAuthenticator):
    def __init__(self, cfg, root, service):
        self.provider = cfg.provider
        self._key_source = KeySource(cfg, root)
        super().__init__(
            issuer=cfg.issuer,
            audience=cfg.audience,
            jwks=None,
            bindings={(b.subject, b.client_id): b.identity for b in cfg.bindings},
            policy_provider=lambda: service.policy,
            store=service.store,
            algorithms=(cfg.algorithm,),
            max_lifetime=cfg.max_lifetime,
            leeway=0,
        )

    def verify_identity(self, token):
        principal, claims = super().verify_identity(token)
        if self.provider == "keycloak" and claims.get("typ") != "Bearer":
            raise SecurityError("AUTHENTICATION_FAILED")
        if self.provider == "jwt" and jwt.get_unverified_header(token).get("typ") not in (
            "at+jwt",
            "application/at+jwt",
        ):
            raise SecurityError("AUTHENTICATION_FAILED")
        return principal, claims


class SpireProvider:
    def __init__(self, cfg, root, service):
        self.cfg = cfg
        self.service = service
        self.keys = KeySource(cfg, root, spire=True)

    def authenticate(self, token):
        return self.verify_identity(token)[0]

    def verify_identity(self, token):
        try:
            claims = verify(token, self.keys, self.cfg.audience)
            return self.service.policy.principal(self.cfg.bindings[claims["sub"]]), claims
        except Exception:
            raise SecurityError("AUTHENTICATION_FAILED") from None


class EnterpriseSTS:
    """Only trusted connector code selects a tool after Airlok authorizes execution."""

    def __init__(self, cfg, root, oauth, secret):
        import httpx

        if not secret or not secret.strip():
            raise ValueError("Missing STS client secret")
        self.cfg = cfg
        cfg = cfg.external
        self.keys = KeySource(cfg, root)
        self._tls = tls_context(cfg, root)
        self.oauth = oauth
        self._auth = httpx.BasicAuth(quote_plus(cfg.client_id), quote_plus(secret))

    def exchange(self, subject_token, *, tool, principal, permit=None):
        import httpx

        try:
            who, parent = self.oauth.verify_identity(subject_token)
            route = self.cfg.routes[tool]
            scopes = set(route.scopes)
            if who.key != principal.key or not scopes.issubset(parent["scope"].split()):
                raise ValueError("Invalid subject or scopes")
            data = dict(
                grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
                subject_token=subject_token,
                subject_token_type=ACCESS,
                requested_token_type=ACCESS,
                audience=route.audience,
                scope=" ".join(route.scopes),
            )
            with httpx.Client(
                timeout=5, trust_env=False, follow_redirects=False, verify=self._tls
            ) as client:
                with client.stream(
                    "POST", self.cfg.external.endpoint, data=data, auth=self._auth
                ) as resp:
                    if resp.status_code != 200:
                        raise ValueError("Exchange rejected")
                    body = bytearray()
                    for chunk in resp.iter_bytes(chunk_size=8192):
                        body.extend(chunk)
                        if len(body) > 65536:
                            raise ValueError("Oversized STS response")
            result = json.loads(body)
            if (
                result["issued_token_type"] != ACCESS
                or result["token_type"].lower() != "bearer"
                or ("scope" in result and set(result["scope"].split()) != scopes)
            ):
                raise ValueError("Unexpected token response")
            token = result["access_token"]
            child = verify(token, self.keys, route.audience, self.cfg.external.issuer)
            if (
                child["sub"] != parent["sub"]
                or child["aud"] not in (route.audience, [route.audience])
                or set(child["scope"].split()) != scopes
                or child["exp"] > parent["exp"]
                or type(child["iat"]) is not int
                or not 0 < child["exp"] - child["iat"] <= self.cfg.max_lifetime
            ):
                raise ValueError("Invalid exchanged claims")
            return token
        except Exception:
            raise SecurityError("TOKEN_EXCHANGE_FAILED") from None
