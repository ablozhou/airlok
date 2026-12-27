"""Inbound HTTP authorization for a single co-located application."""

import json
import re
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import httpx
from pydantic import Field, model_validator
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response
from starlette.routing import Route as Endpoint

from .body_limit import RequestBodyLimit
from ..configuration import Name
from ..iam import IAM, IAMConfig, Trust
from ..interception import Operation, Settings, load_admission
from ..models import SecurityError
from ..store import Store


class Route(Operation):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: Name
    scope: Name | None = None

    def pattern(self):
        if not self.path.startswith("/"):
            raise ValueError("Expected an absolute path")
        segments = []
        for segment in self.path.split("/")[1:]:
            if re.fullmatch(r"\{[a-zA-Z_][a-zA-Z_0-9]*\}", segment):
                segments.append("(?P<" + segment[1:-1] + ">[A-Za-z0-9_-]+)")
            elif re.fullmatch(r"[a-zA-Z0-9_-]+", segment) or self.path == "/":
                segments.append(re.escape(segment))
            else:
                raise ValueError("Invalid route segment")
        if not segments:
            raise ValueError("Expected an absolute path")
        return re.compile("/" + "/".join(segments))


class Signed(Trust):
    algorithm: Literal["EdDSA"] = "EdDSA"
    audience: Name
    max_lifetime: int = Field(default=300, ge=1, le=3600)


class Sidecar(Settings):
    policy: Name
    project: Name
    iam: Name | None = None
    signed: Signed | None = None
    upstream_port: int = Field(ge=1, le=65535)
    listen_port: int = Field(default=15080, ge=1, le=65535)
    grant_required: bool = False
    forward_authorization: bool = False
    routes: list[Route] = Field(min_length=1)
    state_file: Name | None = None

    @model_validator(mode="after")
    def ports(self):
        if bool(self.iam) == bool(self.signed):
            raise ValueError("Select exactly one trust mode")
        if self.signed:
            if not self.state_file or self.grant_required or self.forward_authorization:
                raise ValueError("Signed dispatch requires replay state and no token forwarding")
            if len({r.action for r in self.routes}) != len(self.routes):
                raise ValueError("Bind each signed action to exactly one route")
            for route in self.routes:
                if any("{" + key + "}" not in route.resource for key in route.pattern().groupindex):
                    raise ValueError("All path fields must be bound to the signed resource")
        if self.listen_port == self.upstream_port:
            raise ValueError("Sidecar cannot forward to itself")
        return self

    @classmethod
    def load(cls, path):
        with Path(path).open("rb") as stream:
            return cls.model_validate(tomllib.load(stream)["sidecar"])


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def _invalid_number(value):
    raise ValueError("Invalid JSON number")


def create_sidecar(path, *, service=None, environ=None):
    cfg = Sidecar.load(path)
    root = Path(path).parent
    admission = load_admission(root, cfg, service)
    if cfg.signed:
        from ..plugins.dispatch_verifier import DispatchVerifier

        verifier = DispatchVerifier(cfg, root, admission.policy)
    else:
        iam_path = root / cfg.iam
        identity = IAMConfig.load(iam_path)
        if identity.sts:
            raise ValueError("Use an identity-only IAM file for inbound requests")
        if not service and identity.oauth and not cfg.state_file:
            raise ValueError("OAuth revocation checks require state_file")
        host = service or SimpleNamespace(
            policy=admission.policy, store=Store(root / cfg.state_file) if cfg.state_file else None
        )
        iam = IAM.load(iam_path, host, environ=environ)
    routes = [(r.method, r.pattern(), r) for r in cfg.routes]

    async def handle(request):
        def reject(status, code):
            return JSONResponse(
                {"error": code}, status_code=status, headers={"Cache-Control": "no-store"}
            )

        headers = request.headers
        auth = headers.get("authorization", "")
        scheme, _, token = auth.partition(" ")
        if len(headers.getlist("authorization")) != 1 or scheme.lower() != "bearer" or not token:
            return reject(401, "AUTHENTICATION_FAILED")
        try:
            if cfg.signed:
                claims = await run_in_threadpool(verifier.verify, token)
            else:
                principal = await run_in_threadpool(iam.authenticate, token)
        except SecurityError:
            return reject(401, "AUTHENTICATION_FAILED")
        path = request.scope["path"]
        if (
            request.scope["query_string"]
            or request.scope.get("raw_path") != path.encode()
            or "content-encoding" in headers
            or "upgrade" in headers
            or len(headers.getlist("content-type")) > 1
        ):
            return reject(400, "UNSUPPORTED_REQUEST")
        matches = [
            (r, m)
            for method, pattern, r in routes
            if request.method == method and (m := pattern.fullmatch(path))
        ]
        if len(matches) != 1:
            return reject(403, "ROUTE_DENIED")
        route, match = matches[0]
        arguments = match.groupdict()
        fields = {}
        body = await request.body()
        outgoing = {"Accept-Encoding": "identity"}
        for name in ("accept", "idempotency-key", "if-match", "x-request-id"):
            if name in headers:
                outgoing[name] = headers[name]
        if cfg.forward_authorization:
            outgoing["authorization"] = auth
        if body:
            if (
                request.method == "GET"
                or headers.get("content-type", "").split(";")[0].strip().lower()
                != "application/json"
            ):
                return reject(415, "JSON_REQUIRED")
            try:
                fields = json.loads(
                    body.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_number
                )
                if not isinstance(fields, dict) or fields.keys() & arguments.keys():
                    raise ValueError("Invalid argument binding")
                arguments.update(fields)
            except (ValueError, RecursionError):
                return reject(400, "INVALID_ARGUMENTS")
            outgoing["content-type"] = "application/json"
        grants = headers.getlist("x-airlok-grant")
        if len(grants) > 1:
            return reject(400, "INVALID_GRANT")
        try:
            if cfg.signed:
                if grants:
                    return reject(403, "UNEXPECTED_GRANT")
                await run_in_threadpool(verifier.consume, claims, route, arguments, fields)
                outgoing["idempotency-key"] = claims["jti"]
                outgoing.pop("if-match", None)
                if claims["expected_version"] is not None:
                    outgoing["if-match"] = str(claims["expected_version"])
            else:
                await run_in_threadpool(
                    admission.check, principal, route, arguments, grants[0] if grants else None
                )
        except SecurityError as exc:
            return reject(403, exc.code)
        try:
            async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=10
            ) as client:
                url = f"http://127.0.0.1:{cfg.upstream_port}{path}"
                async with client.stream(
                    request.method, url, content=body, headers=outgoing
                ) as response:
                    if 300 <= response.status_code < 400 and response.status_code != 304:
                        return reject(502, "UPSTREAM_REDIRECT")
                    data = bytearray()
                    async for chunk in response.aiter_raw(chunk_size=65536):
                        data.extend(chunk)
                        if len(data) > 8 * 1024 * 1024:
                            return reject(502, "RESPONSE_TOO_LARGE")
                    allowed = {
                        "content-type",
                        "content-encoding",
                        "etag",
                        "retry-after",
                        "x-request-id",
                    }
                    result_headers = {k: v for k, v in response.headers.items() if k in allowed}
                    result_headers["cache-control"] = "no-store"
                    return Response(
                        bytes(data), status_code=response.status_code, headers=result_headers
                    )
        except httpx.HTTPError:
            return reject(502, "UPSTREAM_UNAVAILABLE")

    app = Starlette(
        routes=[Endpoint("/{path:path}", handle, methods=["GET", "POST", "PUT", "PATCH", "DELETE"])]
    )
    app.router.redirect_slashes = False
    app.add_middleware(RequestBodyLimit)
    return app


def serve(path):
    import uvicorn

    app = create_sidecar(path)
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=Sidecar.load(path).listen_port,
        proxy_headers=False,
        access_log=False,
        ws="none",
    )
