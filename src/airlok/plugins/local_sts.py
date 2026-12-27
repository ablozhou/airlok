"""Embedded access-token issuer for authorized connector dispatches."""

import hashlib
import threading

import jwt

from .identity import JWTAuthenticator
from ..connectors import FederatedConnector
from ..models import SecurityError, canonical, digest
from ..permits import encode, load_or_create_key


class LocalTokens:
    """Resolve operator-provided bearer credentials against the current directory."""

    def __init__(self, bindings, service, env):
        self.service = service
        self.aliases = {}
        for alias, variable in bindings.items():
            service.policy.principal(alias)
            token = env.get(variable, "")
            if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
                raise ValueError("Missing or invalid local credential")
            key = hashlib.sha256(token.encode()).digest()
            if key in self.aliases:
                raise ValueError("Duplicate local credential")
            self.aliases[key] = alias

    def authenticate(self, token):
        if isinstance(token, str) and len(token) <= 16384:
            alias = self.aliases.get(hashlib.sha256(token.encode()).digest())
            if alias:
                return self.service.policy.principal(alias)
        raise SecurityError("AUTHENTICATION_FAILED")


class LocalSTS:
    def __init__(self, cfg, root, providers, service):
        self.cfg = cfg
        self.service = service
        self.providers = tuple(providers)
        self._base = root / cfg.local.key_file
        self._lock = threading.Lock()
        self._epoch = None
        self._ring(service.clock())

    def _path(self, epoch):
        if not self.cfg.local.rotation_seconds:
            return self._base
        return self._base.with_name(f"{self._base.name}.{epoch}.key")

    def _load(self, epoch):
        key = load_or_create_key(self._path(epoch))
        public = key.public_key().public_bytes_raw()
        kid = hashlib.sha256(public).hexdigest()[:24]
        if kid == self.service.signer.verifier.key_id:
            raise ValueError("STS and permit signing keys must be distinct")
        return key, dict(
            kty="OKP", crv="Ed25519", use="sig", alg="EdDSA", kid=kid, x=encode(public)
        )

    def _ring(self, now):
        period = self.cfg.local.rotation_seconds
        epoch = int(now // period) if period else 0
        with self._lock:
            if self._epoch != epoch:
                key, current = self._load(epoch)
                previous = None
                if period and self._path(epoch - 1).exists():
                    previous = self._load(epoch - 1)[1]
                self._epoch, self._key = epoch, key
                self._current, self._previous = current, previous
            keys = [self._current.copy()]
            if period and self._previous and now % period < self.cfg.max_lifetime:
                keys.append(self._previous.copy())
            return self._key, keys

    def public_jwks(self):
        return {"keys": self._ring(self.service.clock())[1]}

    def _subject_expiry(self, token, principal, scopes):
        for provider in self.providers:
            try:
                if isinstance(provider, LocalTokens):
                    who, claims = provider.authenticate(token), {}
                else:
                    who, claims = provider.verify_identity(token)
            except SecurityError:
                continue
            if who.key != principal.key:
                break
            # OAuth access tokens constrain scope. SVIDs only attest identity.
            if isinstance(provider, JWTAuthenticator) and not set(scopes).issubset(
                claims["scope"].split()
            ):
                break
            return claims.get("exp", float("inf"))
        raise SecurityError("AUTHENTICATION_FAILED")

    def exchange(self, subject_token, *, tool, principal, permit):
        try:
            route = self.cfg.routes[tool]
            expiry = self._subject_expiry(subject_token, principal, route.scopes)
            return self._issue(principal, tool, permit, route, expiry)
        except Exception:
            raise SecurityError("TOKEN_EXCHANGE_FAILED") from None

    def _issue(self, principal, tool, permit, route, expiry):
        svc = self.service
        with svc._transaction() as conn:
            now = svc.clock()
            proof = svc.signer.verifier.verify(permit, audience=svc.audience, now=now)
            row, task, spec = svc._action(
                conn, principal, proof["action_id"], actor=True, active=True
            )
            execution = conn.execute(
                "SELECT claims FROM executions WHERE id=? AND action_id=? AND status='DISPATCHED'",
                (proof["execution_id"], row["id"]),
            ).fetchone()
            if (
                not execution
                or execution["claims"] != canonical(proof)
                or proof["holder"] != principal.key
                or proof["action_digest"] != row["digest"]
                or proof["policy_version"] != svc.policy.version
                or spec["tool"] != tool
                or not isinstance(svc.connectors[tool], FederatedConnector)
            ):
                raise SecurityError("INVALID_DISPATCH")
            chain = svc._lineage(conn, row["grant_id"], holder=principal.key)
            owner = svc.policy.resolve_identity(chain[-1]["holder"])
            expires = int(
                min(
                    expiry,
                    proof["expires_at"],
                    now + self.cfg.max_lifetime,
                    *(grant["expires"] for grant in chain),
                )
            )
            if not owner or expires <= now:
                raise SecurityError("GRANT_INACTIVE")
            claims = dict(
                iss=self.cfg.local.issuer,
                sub=owner.subject_id,
                aud=route.audience,
                iat=int(now),
                exp=expires,
                jti=proof["execution_id"],
                client_id=principal.workload_id,
                act={"sub": principal.key},
                scope=" ".join(route.scopes),
                tenant_id=task["tenant"],
                project_id=task["project"],
                task_id=task["id"],
                grant_id=row["grant_id"],
                parent_grant_id=chain[0]["parent_id"],
                action_id=row["id"],
                action_digest=row["digest"],
                arguments_digest=digest(spec["arguments"]),
                policy_version=proof["policy_version"],
                expected_version=spec.get("expected_version"),
                tool=tool,
                resource=spec["resource"],
                delegation_depth=0,
            )
            key, keys = self._ring(now)
            return jwt.encode(
                claims, key, algorithm="EdDSA", headers={"kid": keys[0]["kid"], "typ": "at+jwt"}
            )
