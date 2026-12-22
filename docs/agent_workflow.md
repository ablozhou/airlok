# Multi-agent workflow and security architecture

[中文图解](agent_workflow_cn.md) · [Technical architecture](technical_architecture.md)

## Where Airlok intervenes in the agent lifecycle

Follow the solid arrows through the agent loop. Dashed arrows show where Airlok intervenes. Even if a malicious instruction slips past input checks, each proposed call still needs authorization. Tool results are checked before they reenter context, and direct replies also pass through output checks.

![Agent reasoning and execution loop with Airlok input checks, authorization, human review, isolation, output checks and auditing](imgs/enterprise-integration.svg)

[Mermaid source](mermaid/enterprise-integration.mmd)

An asterisk marks additional integration or configuration. The host routes messages, model calls and final replies through the checks. Airlok verifies delegated authority, while A2A message delivery requires a governed connector. Downstream token exchange uses an enterprise identity service and is separate from Airlok’s single-use execution permit. Detecting personally identifiable information (PII) requires configured patterns or a detector model. See [security integrations](security_integrations.md).

## 1. Follow a refund through two agents

The host schedules the work. The task owner delegates separate grants for reading order 1001 and refunding it. The reader's result supplies the expected order version for the refund. Each agent acts under its own identity. [Workflow diagram in Chinese](imgs/agent-workflow-cn.svg) · [Enterprise policy](../config/enterprise.toml) · [Business demo](../demos/business/app.py)

| Step | Caller | Authorization and outcome |
|---|---|---|
| 1. Open the task | Owner | Create a task and root grant restricted to the project, tools, resource, lifetime and budget. |
| 2. Assign work | Owner | Create sibling grants for reader and executor. In the business demo both are created before the first read. |
| 3. Read the order | Reader | Propose and execute the read. The kernel checks the reader's grant and consumes a read permit before calling the connector. |
| 4. Hand over the order version | Host | Pass the result to the executor. The executor uses the refund grant assigned by the owner. |
| 5. Propose a refund | Executor | Submit amount and expected version. The enterprise policy rejects refunds against frozen orders and requires review of eligible refunds. |
| 6. Decide | Reviewer | An independently authenticated member of the designated group approves or rejects the pending action. |
| 7. Dispatch and return | Executor and host | Recheck current policy and approval, consume a fresh action permit, charge the grant chain and dispatch. Return the governed result. Reconcile uncertain effects. |

Each HTTP request presents the caller's Bearer credential. A grant ID refers to a server-side delegation bound to its holder. An Ed25519 permit authorizes a specific action for a short lifetime. The normal HTTP execute endpoint prepares and dispatches internally. The [HTTP demo](../demos/http_gateway/client.py) simplifies the read by having the owner perform it directly.

## 2. Connect the host, control plane and services

[Logical component diagram in Chinese](imgs/agent-control-plane-cn.svg)

| Responsibility | Implementation and boundary |
|---|---|
| Ingress and user directory | The [HTTP gateway](../src/airlok/adapters/http.py) accepts a configured static mapping or a trusted authenticator. The optional [JWT verifier](../src/airlok/plugins/identity.py) maps an external issuer's subject and client to a locally registered principal. In-process adapters rely on the host to bind identity. |
| Policy administration and storage | [PolicyRegistry](../src/airlok/policy_registry.py) publishes versioned tenant snapshots with revision checks and a change record. An external administration endpoint must authenticate and authorize publishers. |
| Attribute management and lookup | [ConfiguredPolicy](../src/airlok/configuration.py) reads user, workload, identity and resource attributes from configuration, then builds evaluation context with project and environmental data. A dynamic attribute source requires integration. |
| Policy decision | ConfiguredPolicy evaluates roles, scopes, conditions, amounts and capabilities. Optional [rule engines](../src/airlok/rule_engines.py) evaluate CEL, Cedar or Rego conditions. A matching deny takes precedence. |
| Enforcement and execution | The [kernel](../src/airlok/service.py) signs [permits](../src/airlok/permits.py) during preparation. Dispatch verifies the permit, charges the grant chain and records the dispatch state. The transaction commits before the business connector runs. |
| Content and monitoring | [Content guards](../src/airlok/content.py) inspect configured boundaries. [ModelGateway](../src/airlok/model_gateway.py) covers explicitly routed model calls. [Observers](../src/airlok/observability.py) emit security signals and [audit export](../src/airlok/audit_export.py) delivers durable audit records. |

## 3. Enforcement and failure handling

An input guard can flag suspicious instructions. A missed detection still leaves the tool, resource, approval and budget checks in force. A worker presenting a sibling grant fails the holder check. Replaying a consumed permit is rejected. Retrying the same action retrieves its existing execution. An output guard can withhold content after a successful effect. An uncertain downstream effect requires reconciliation against the operation ID.

## 4. Complete coverage across the workflow

1. Add a governed handoff connector at the host's cross-agent edges. Bind source, recipient, task, classification and message digest; check disclosure before delivery and deduplicate at the receiver. Delegating a grant currently leaves message delivery to the host.
2. Route native tools, model clients, queues and final disclosures through the appropriate adapters. Restrict downstream credentials and network access to trusted connectors. Verify this on background jobs and workflow resume paths.
3. Synchronize dynamic directory, inventory and risk attributes into tenant-versioned local snapshots. Record provenance, revision and freshness. Recheck sensitive attributes before dispatch and enforce the resource version when the business service writes.
4. Correlate security signals across instances in the SIEM. Use an authorized operations identity to revoke grants or cancel tasks. Track already dispatched operations separately for reconciliation.

The gateway and kernel may share a deployment. Keeping policy decisions and attribute lookup local initially preserves the transaction's policy snapshot. Future service extraction must preserve atomic budget charging, permit consumption and dispatch state.
