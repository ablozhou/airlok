"""Explicit decorators and trusted, startup-time Python function instrumentation."""

from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
from functools import wraps
from importlib import import_module, util
from importlib.machinery import PathFinder, SourceFileLoader
from importlib.metadata import entry_points
import os
import inspect
from pathlib import Path
import runpy
import sys
import tomllib

from pydantic import Field

from .configuration import Name
from .interception import Operation, Settings, load_admission
from .models import SecurityError


class Target(Operation):
    module: Name
    class_name: Name | None = Field(default=None, alias="class")
    method: Name
    exclude: list[Name] = Field(default_factory=list)


class Config(Settings):
    policy: Name
    project: Name
    identity: Name | None = None
    grant_required: bool = False
    actions: dict[Name, Name] = Field(default_factory=dict)
    targets: list[Target] = Field(default_factory=list)
    instrumentors: list[Name] = Field(default_factory=list)


_active = None
_caller = ContextVar("airlok_caller", default=None)


@contextmanager
def caller(identity, *, grant_id=None):
    """Set a trusted host identity for this thread or async task."""
    reset = _caller.set((identity, grant_id))
    try:
        yield
    finally:
        _caller.reset(reset)


def _wrap(fn, action, resource, budget_field, *, receiver=False):
    if (
        not inspect.isfunction(fn)
        or inspect.isgeneratorfunction(fn)
        or inspect.isasyncgenfunction(fn)
    ):
        raise ValueError("Only ordinary Python functions and coroutines are supported")
    if getattr(fn, "__airlok_guard__", False):
        raise ValueError("Duplicate instrumentation target")
    signature = inspect.signature(fn)
    fields = list(signature.parameters)
    if receiver and not fields:
        raise ValueError("Missing method receiver")
    explicit = (
        Operation(action=action, resource=resource, budget_field=budget_field) if resource else None
    )

    def check(args, kwargs):
        runtime = _active
        if runtime is None:
            raise SecurityError("INSTRUMENTATION_NOT_CONFIGURED")
        cfg, admission = runtime
        identity, grant = _caller.get() or (cfg.identity, None)
        if not identity:
            raise SecurityError("IDENTITY_REQUIRED")
        principal = admission.policy.principal(identity)
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        params = dict(bound.arguments)
        if receiver or (fields and fields[0] in ("self", "cls")):
            params.pop(fields[0])
        operation = explicit
        if operation is None:
            if action not in cfg.actions:
                raise SecurityError("ACTION_NOT_CONFIGURED")
            operation = Operation(
                action=action, resource=cfg.actions[action], budget_field=budget_field
            )
        admission.check(principal, operation, params, grant)

    if inspect.iscoroutinefunction(fn):

        @wraps(fn)
        async def guarded(*args, **kwargs):
            check(args, kwargs)
            return await fn(*args, **kwargs)
    else:

        @wraps(fn)
        def guarded(*args, **kwargs):
            check(args, kwargs)
            return fn(*args, **kwargs)

    guarded.__airlok_guard__ = True
    return guarded


def guard(action, *, resource=None, budget_field=None):
    """Put this below @classmethod or @staticmethod when decorating a descriptor."""
    return lambda fn: _wrap(fn, action, resource, budget_field)


def _plan(module, targets):
    planned = {}
    for target in targets:
        cls = target.class_name
        obj = getattr(module, cls) if cls else module
        if cls and not inspect.isclass(obj):
            raise ValueError("Expected a class")
        if target.method == "*":
            names = [
                k
                for k, v in vars(obj).items()
                if not k.startswith("_")
                and (inspect.isfunction(v) or isinstance(v, (classmethod, staticmethod)))
                and k not in target.exclude
            ]
        else:
            if target.exclude:
                raise ValueError("exclude requires a wildcard")
            names = [target.method]
        if not names:
            raise ValueError("Empty instrumentation target")
        for name in names:
            old = vars(obj).get(name)
            if old is None or (obj, name) in planned:
                raise ValueError("Unknown or duplicate instrumentation target")
            descriptor = isinstance(old, (classmethod, staticmethod))
            fn = old.__func__ if descriptor else old
            wrapped = _wrap(
                fn,
                target.action.replace("{method}", name),
                target.resource,
                target.budget_field,
                receiver=bool(cls and not isinstance(old, staticmethod)),
            )
            planned[obj, name] = (old, type(old)(wrapped) if descriptor else wrapped)
    return planned


class PythonInstrumentor:
    """Install configured targets as soon as their module finishes loading."""

    def __init__(self):
        self.modules = {}
        self.installed = []

    def instrument(self, targets):
        for target in targets:
            self.modules.setdefault(target.module, []).append(target)
        sys.meta_path.insert(sys.meta_path.index(PathFinder), self)
        for name in self.modules:
            mod = import_module(name)
            if not any(item[0] is mod for item in self.installed):
                self.patch(mod)

    def find_spec(self, fullname, path=None, target=None):
        if fullname not in self.modules:
            return None
        if target is not None:
            raise ImportError("Reloading a guarded module is not supported")
        spec = PathFinder.find_spec(fullname, path)
        if spec is None or not isinstance(spec.loader, SourceFileLoader):
            return None
        original = spec.loader.exec_module

        def load(module):
            original(module)
            self.patch(module)

        spec.loader.exec_module = load
        return spec

    def patch(self, module):
        for (obj, name), (old, new) in _plan(module, self.modules[module.__name__]).items():
            setattr(obj, name, new)
            self.installed.append((module, obj, name, old))

    def uninstrument(self):
        if self in sys.meta_path:
            sys.meta_path.remove(self)
        for _, obj, name, old in reversed(self.installed):
            setattr(obj, name, old)
        self.installed.clear()
        self.modules.clear()


def _extensions(names):
    if not names:
        return
    if len(names) != len(set(names)):
        raise ValueError("Duplicate instrumentor")
    available = entry_points(group="airlok.instrumentors")
    for name in names:
        matches = [ep for ep in available if ep.name == name]
        if len(matches) != 1:
            raise ValueError("Unknown or ambiguous instrumentor: " + name)
        yield matches[0].load()()


@contextmanager
def instrument(path, *, service=None, _entry=None):
    """Install once at process startup and restore on shutdown."""
    global _active
    if _active is not None:
        raise RuntimeError("Instrumentation is already active")
    path = Path(path)
    with path.open("rb") as stream:
        cfg = Config.model_validate(tomllib.load(stream)["instrumentation"])
    if _entry is not None:
        module, entry = _entry
        for target in cfg.targets:
            if target.module == "__main__" or (
                module and target.module in (entry, entry + ".__main__")
            ):
                raise ValueError("Use an importable business module, not the entry point")
            if not module:
                spec = util.find_spec(target.module)
                if spec and spec.origin and Path(spec.origin).resolve() == Path(entry).resolve():
                    raise ValueError("Cannot instrument an entry script as a separate module")
    admission = load_admission(path.parent, cfg, service)
    if cfg.identity:
        admission.policy.principal(cfg.identity)
    with ExitStack() as stack:
        python = PythonInstrumentor()
        stack.callback(python.uninstrument)
        python.instrument(cfg.targets)
        for extension in _extensions(cfg.instrumentors):
            stack.callback(extension.uninstrument)
            extension.instrument(admission=admission)
        _active = (cfg, admission)
        try:
            yield
        finally:
            _active = None


def run(config, command):
    args = list(command)
    if args[:1] == ["--"]:
        args.pop(0)
    if args and args[0] in ("python", "python3", sys.executable):
        args.pop(0)
    module = args[:1] == ["-m"]
    if module:
        args.pop(0)
    if not args or args[0].startswith("-") or (not module and not args[0].endswith(".py")):
        raise ValueError("Expected Python script or -m module")
    old_argv, old_path = sys.argv, sys.path[:]
    try:
        sys.argv = args
        sys.path.insert(0, str(Path.cwd() if module else Path(args[0]).resolve().parent))
        with instrument(
            config
            or os.environ.get("AIRLOK_INSTRUMENTATION_CONFIG", "config/instrumentation.toml"),
            _entry=(module, args[0]),
        ):
            if module:
                runpy.run_module(args[0], run_name="__main__", alter_sys=True)
            else:
                runpy.run_path(args[0], run_name="__main__")
    finally:
        sys.argv = old_argv
        sys.path[:] = old_path
