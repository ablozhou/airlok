"""Validate a terminal local STS token at a downstream trust boundary."""

from contextlib import closing
import sqlite3
import time

import jwt

from .jwks import KeySource
from ..models import SecurityError, digest


class DispatchVerifier:
    def __init__(self, cfg, root, policy):
        self.cfg = cfg
        self.policy = policy
        self.keys = KeySource(cfg.signed, root)
        self.db = root / cfg.state_file
        self.db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS consumed_dispatches (jti TEXT PRIMARY KEY, expires INTEGER NOT NULL)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS dispatch_expiry ON consumed_dispatches(expires)"
            )

    def verify(self, token):
        trust = self.cfg.signed
        try:
            if len(token) > 16384:
                raise ValueError()
            header = jwt.get_unverified_header(token)
            kid = header["kid"]
            if header != {"kid": kid, "alg": "EdDSA", "typ": "at+jwt"}:
                raise ValueError()
            key = self.keys.snapshot(kid)[kid]
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["EdDSA"],
                issuer=trust.issuer,
                audience=trust.audience,
                options={
                    "strict_aud": True,
                    "require": [
                        "iss",
                        "aud",
                        "iat",
                        "exp",
                        "sub",
                        "act",
                        "jti",
                        "grant_id",
                        "action_id",
                        "action_digest",
                        "arguments_digest",
                        "policy_version",
                        "scope",
                        "tenant_id",
                        "project_id",
                        "client_id",
                        "resource",
                        "tool",
                    ],
                },
            )
            if (
                type(claims["exp"]) is not int
                or type(claims["iat"]) is not int
                or not 0 < claims["exp"] - claims["iat"] <= trust.max_lifetime
                or claims.get("delegation_depth") != 0
                or "expected_version" not in claims
            ):
                raise ValueError()
            return claims
        except Exception:
            raise SecurityError("INVALID_DISPATCH_TOKEN") from None

    def consume(self, claims, route, arguments, fields):
        resource, units = route.resolve(arguments)
        actor = self.policy.resolve_identity(claims["act"]["sub"])
        if (
            not actor
            or actor.tenant_id != claims["tenant_id"]
            or actor.workload_id != claims["client_id"]
            or claims["project_id"] != self.cfg.project
            or claims["policy_version"] != self.policy.version
            or claims["tool"] != route.action
            or claims["resource"] != resource
            or claims["scope"] != (route.scope or route.action)
            or claims["arguments_digest"] != digest(fields)
        ):
            raise SecurityError("DISPATCH_MISMATCH")
        # LocalSTS signs only after approval and debit. Do not debit the same grant twice.
        self.policy.require(
            actor,
            route.action,
            resource,
            units,
            frozenset(),
            project_id=self.cfg.project,
            arguments=fields,
        )
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            if now >= claims["exp"]:
                raise SecurityError("EXPIRED_DISPATCH")
            conn.execute("DELETE FROM consumed_dispatches WHERE expires<=?", (now,))
            try:
                conn.execute(
                    "INSERT INTO consumed_dispatches VALUES (?,?)", (claims["jti"], claims["exp"])
                )
            except sqlite3.IntegrityError:
                raise SecurityError("DISPATCH_REPLAY") from None
