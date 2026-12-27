"""Shared admission for trusted Python hosts and inbound HTTP sidecars."""

import logging
import re
from pathlib import Path
from string import Formatter

from pydantic import BaseModel, ConfigDict, model_validator

from .configuration import ConfiguredPolicy, Name
from .models import Outcome, SecurityError, identifier, integer
from .security_logger import log_security_event


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)


class Operation(Settings):
    action: Name
    resource: Name
    budget_field: Name | None = None

    @model_validator(mode="after")
    def check_template(self):
        for _, field, spec, conversion in Formatter().parse(self.resource):
            if field is not None and (not field.isidentifier() or spec or conversion):
                raise ValueError("Resource templates require simple field names")
        return self

    def resolve(self, arguments):
        fields = {}
        for _, field, _, _ in Formatter().parse(self.resource):
            if field is not None:
                value = arguments.get(field)
                if type(value) not in (int, str) or not re.fullmatch(
                    r"[A-Za-z0-9_.-]+", str(value)
                ):
                    raise SecurityError("INVALID_RESOURCE_FIELD")
                fields[field] = value
        resource = identifier(self.resource.format_map(fields))
        units = integer(arguments.get(self.budget_field), "units") if self.budget_field else 0
        return resource, units


class Admission:
    def __init__(self, policy, project, *, service=None, grant_required=False):
        if grant_required and service is None:
            raise ValueError("Grant checks require a trusted Airlok service")
        self._policy = policy
        self.project = project
        self.service = service
        self.grant_required = grant_required

    @property
    def policy(self):
        return self.service.policy if self.service else self._policy

    def check(self, principal, operation, arguments, grant_id=None):
        try:
            resource, units = operation.resolve(arguments)
            if self.grant_required or grant_id is not None:
                if not grant_id or not self.service:
                    raise SecurityError("GRANT_REQUIRED")
                self.service.admit_call(
                    principal, grant_id, self.project, operation.action, resource, units, arguments
                )
            else:
                decision = self.policy.require(
                    principal,
                    operation.action,
                    resource,
                    units,
                    frozenset(),
                    project_id=self.project,
                    arguments=arguments,
                )
                if decision.outcome != Outcome.ALLOW:
                    raise SecurityError("APPROVAL_REQUIRED")
        except SecurityError as exc:
            log_security_event(
                "CALL_DENIED",
                level=logging.WARNING,
                action=operation.action,
                principal=principal.key,
                reason=exc.code,
            )
            raise
        log_security_event(
            "CALL_ADMITTED", action=operation.action, principal=principal.key, units=units
        )


def load_admission(root: Path, config, service=None):
    if service is None:
        policy = ConfiguredPolicy.load(root / config.policy)
    else:
        policy = service.policy
        if policy.version != ConfiguredPolicy.load(root / config.policy).version:
            raise ValueError("Host and interceptor policy versions differ")
    return Admission(policy, config.project, service=service, grant_required=config.grant_required)
