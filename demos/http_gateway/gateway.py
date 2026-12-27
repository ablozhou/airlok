"""Development gateway; credentials are injected by the operator, never committed."""

import os
import sys
from collections.abc import Mapping

import uvicorn
from airlok.adapters.http import create_app
from demos.business.app import create_demo_service
from airlok.configuration import ConfigurationError
from airlok.models import SecurityError


TOKEN_ROLES = {
    "AIRLOK_OWNER_TOKEN": "owner",
    "AIRLOK_REVIEWER_TOKEN": "reviewer",
    "AIRLOK_AGENT_TOKEN": "executor",
}


class GatewayConfigurationError(ValueError):
    """A user-correctable demo setting; messages never contain credential values."""


def load_tokens(environ: Mapping[str, str]) -> dict[str, str]:
    missing = [name for name in TOKEN_ROLES if not environ.get(name, "").strip()]
    if missing:
        raise GatewayConfigurationError(
            "Missing required environment variables: " + ", ".join(missing)
        )
    tokens = {name: environ[name] for name in TOKEN_ROLES}
    invalid = [
        name
        for name, value in tokens.items()
        if len(value) < 32 or not value.isascii() or any(char.isspace() for char in value)
    ]
    if invalid:
        raise GatewayConfigurationError(
            "Tokens must contain at least 32 ASCII characters without whitespace: "
            + ", ".join(invalid)
        )
    if len(set(tokens.values())) != len(tokens):
        raise GatewayConfigurationError("OWNER, REVIEWER and AGENT tokens must be different")
    return tokens


def app_factory(environ: Mapping[str, str] | None = None):
    environ = os.environ if environ is None else environ
    # Validate before creating state files or binding the server socket.
    iam_file = environ.get("AIRLOK_IAM_FILE")
    if iam_file is not None and (not iam_file.strip() or not environ.get("AIRLOK_POLICY_FILE")):
        raise GatewayConfigurationError("IAM requires AIRLOK_IAM_FILE and AIRLOK_POLICY_FILE")
    tokens = load_tokens(environ) if iam_file is None else {}
    try:
        service, people = create_demo_service(
            environ.get("AIRLOK_STATE_DIR") or ".airlok_data",
            policy_path=environ.get("AIRLOK_POLICY_FILE"),
        )
    except (ConfigurationError, SecurityError) as exc:
        raise GatewayConfigurationError(f"Invalid policy configuration: {exc}") from exc
    if iam_file is not None:
        from airlok.iam import IAM

        try:
            iam = IAM.load(iam_file, service, environ=environ)
        except Exception:
            raise GatewayConfigurationError(
                "Cannot load IAM. Check adapter dependencies, bindings, keys and secrets."
            ) from None
        return create_app(service, authenticator=iam, delegates=iam.delegates, sts=iam.sts)
    credentials = {value: people[TOKEN_ROLES[name]] for name, value in tokens.items()}
    return create_app(service, credentials, delegates={"executor": people["executor"]})


def main() -> int:
    try:
        app = app_factory()
    except GatewayConfigurationError as exc:
        print(f"Gateway configuration error: {exc}", file=sys.stderr)
        print(
            "Set the variables in the same terminal before starting the gateway. "
            "See demos/http_gateway/README.md (Windows / macOS / Linux).",
            file=sys.stderr,
        )
        return 2
    host = os.environ.get("AIRLOK_HOST", "127.0.0.1").strip() or "127.0.0.1"
    try:
        port = int(os.environ.get("AIRLOK_PORT", "8080"))
    except ValueError:
        print("Gateway configuration error: AIRLOK_PORT must be an integer", file=sys.stderr)
        return 2
    if not 1 <= port <= 65535:
        print(
            "Gateway configuration error: AIRLOK_PORT must be between 1 and 65535", file=sys.stderr
        )
        return 2
    uvicorn.run(app, host=host, port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
