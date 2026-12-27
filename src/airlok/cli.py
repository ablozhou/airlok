import argparse
import json
import shutil
import sys


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Normalize only Python entry points. Leave all application arguments intact.
    entry = 0
    if argv[:1] == ["--config"]:
        entry = 2
    elif argv and argv[0].startswith("--config="):
        entry = 1
    if entry < len(argv) and (
        argv[entry] in ("python", "python3", sys.executable, "-m")
        or (not argv[entry].startswith("-") and argv[entry].endswith(".py"))
    ):
        argv = ["run", *argv[:entry], "--", *argv[entry:]]
    parser = argparse.ArgumentParser(
        prog="airlok",
        description="Multi-agent authorization and controlled execution",
        epilog="Launch with airlok [--config FILE] app.py, airlok python app.py or airlok -m MODULE.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Report optional dependencies and runner availability")
    run = sub.add_parser("run", help="Start a Python host with configured interception")
    run.add_argument("--config")
    run.add_argument("command_line", nargs=argparse.REMAINDER)
    sidecar = sub.add_parser("sidecar", help="Serve inbound HTTP on a dedicated pod port")
    sidecar.add_argument("--config", required=True)
    iam = sub.add_parser("iam", help="Validate IAM settings or install adapter dependencies")
    iam.add_argument("operation", choices=["validate", "install"])
    iam.add_argument("config")
    policy = sub.add_parser(
        "policy", help="Validate or explain trusted TOML/JSON policy configuration"
    )
    commands = policy.add_subparsers(dest="operation", required=True)
    commands.add_parser("schema", help="Print the configuration JSON schema")
    commands.add_parser("validate", help="Validate configuration and references").add_argument(
        "config"
    )
    explain = commands.add_parser(
        "explain", help="Offline preview only; does not grant execution authority"
    )
    explain.add_argument("config")
    explain.add_argument("--request", required=True)
    args = parser.parse_args(argv)
    if args.command in ("run", "sidecar"):
        from .security_logger import configure_security_logging

        configure_security_logging(stream=sys.stderr)
        if args.command == "run":
            from .instrumentation import run as run_python

            run_python(args.config, args.command_line)
        else:
            from .adapters.sidecar import serve

            serve(args.config)
        return 0
    if args.command == "iam":
        from .iam import IAMConfig
        import subprocess

        try:
            config = IAMConfig.load(args.config)
        except (OSError, ValueError):
            print("Invalid IAM configuration or unreadable file", file=sys.stderr)
            return 2
        requirements = config.requirements()
        if args.operation == "install":
            return subprocess.run(
                [sys.executable, "-m", "pip", "install", *requirements]
            ).returncode
        print(json.dumps({"schema_valid": True, "requirements": requirements}))
        return 0
    if args.command == "policy":
        from .configuration import (
            Configuration,
            ConfiguredPolicy,
            ConfigurationError,
            Model,
            Name,
            Count,
            read_config,
        )
        from .models import SecurityError
        from pydantic import Field, ValidationError

        class Request(Model):
            identity: Name
            project_id: Name
            tool: Name
            resource: Name
            arguments: dict = Field(default_factory=dict)
            units: Count = 0
            capabilities: list[Name] = Field(default_factory=list)

        try:
            if args.operation == "schema":
                result = Configuration.model_json_schema()
            else:
                configured = ConfiguredPolicy.load(args.config)
                result = {"valid": True, "policy_version": configured.version}
                if args.operation == "explain":
                    request = Request.model_validate(read_config(args.request))
                    decision = configured.evaluate(
                        configured.principal(request.identity),
                        request.tool,
                        request.resource,
                        request.units,
                        frozenset(request.capabilities),
                        project_id=request.project_id,
                        arguments=request.arguments,
                    )
                    result = {"preview_only": True, **decision.to_dict()}
            print(json.dumps(result, indent=2))
            return 0
        except (ConfigurationError, SecurityError, ValidationError) as exc:
            message = (
                "Invalid explanation request" if isinstance(exc, ValidationError) else str(exc)
            )
            print(f"Configuration error: {message}", file=sys.stderr)
            return 2
    if args.command == "doctor":
        import importlib.util
        from .runners.microvm import detect_microvm_runtimes

        print(
            json.dumps(
                {
                    "docker_cli": shutil.which("docker"),
                    "microvm_runtimes": detect_microvm_runtimes(),
                    "optional_dependencies": {
                        name: importlib.util.find_spec(name) is not None
                        for name in ("fastapi", "mcp", "langgraph")
                    },
                    "host_subprocess_fallback": False,
                    "note": "Availability is not runtime isolation qualification.",
                },
                indent=2,
            )
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
