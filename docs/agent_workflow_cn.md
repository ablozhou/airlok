# airlok 多 Agent 运行与安全架构

[English](agent_workflow.md) · [技术架构](technical_architecture_cn.md)

## Airlok 在 Agent 运行的哪些环节介入

沿左侧实线看 Agent 如何从接收任务走到回复。右侧虚线箭头指向 Airlok 的介入点。即使注入的指令绕过了输入检测，Agent 提议的每次调用仍需单独授权。工具结果回到上下文时要再次检查，直接答复也要经过输出检查。

![Agent 推理与执行循环，以及 Airlok 在输入、授权、审批、隔离执行、输出和审计环节的介入点](imgs/enterprise-integration-cn.svg)

[Mermaid 源码](mermaid/enterprise-integration-cn.mmd)

图中星号表示需要额外接入或配置。宿主负责把消息、模型调用和最终答复接入检查流程。Agent 间的授权委托由 Airlok 校验，A2A 消息投递需接入受控连接器。下游 Token 置换需对接企业身份服务，与 Airlok 内部的单次执行许可分开。识别个人信息（PII）需配置正则规则或接入检测模型。详见[安全集成](security_integrations_cn.md)。

## 1. 一笔退款经过哪些 Agent

用户要求为订单 1001 退款。业务框架负责派工、交接查询结果、等待审核和回复用户。宿主以任务所有者 `owner` 的身份向 airlok 申请两个子 Grant。查询 Agent `reader` 取得的订单版本是退款提案的输入；执行 Agent `executor` 的权限来自根 Grant。两个 Agent 可以先后处理同一份订单，各自保留独立的身份和权限范围。

![退款工作流、授权动作与放行条件](imgs/agent-workflow-cn.svg)

图中角色和规则来自企业配置。业务 Demo 在读取订单前就建好两个子 Grant；HTTP Demo 则由 owner 读订单，再委托 executor。两个 Demo 均使用模拟订单和审核人。企业配置还支持按项目和资源属性作决定，例如冻结订单命中拒绝规则。[企业配置](../config/enterprise.toml) · [多 Agent Demo](../demos/business/app.py) · [HTTP 客户端](../demos/http_gateway/client.py)

| 何时经过授权中心 | 传入什么 | 返回什么、在哪儿生效 |
|---|---|---|
| 用户、Agent 或审核人调用 HTTP API | 各自的 Bearer 凭据 | 网关验证静态映射或外部 JWT，解析受信 Principal。有效期内的身份 Token 可用于多次请求。 |
| 用户创建任务，或宿主向下一 Agent 派工 | 当前主体、项目或父 Grant、目标、工具和资源范围 | 服务返回 `grant_id`。Grant 在服务端绑定持有人、父链、预算和到期时间；单凭 ID 无法取得授权。 |
| Agent 调用工具或受控模型 | 子 Grant、工具、资源、参数和宿主生成的幂等键 | 提案返回 `action_id`。审批满足后，`execute` 在服务内部调用 `prepare` 与 `dispatch`，签发并消费动作专属 Permit。 |
| 工作流恢复、重试、呈现结果 | 原 `action_id` 和当前身份 | 恢复执行时复核有效授权；已派发的动作返回已有状态。外部效果不明时保留状态供对账。最终回复如需独立的披露授权，可建模为受控导出动作。 |

## 2. 网关、授权中心和后端服务如何连接

![编排框架、网关、策略决策、属性读取、受控执行与安全监管](imgs/agent-control-plane-cn.svg)

图中框表示职责，现有授权中心可作为一个服务部署。业务微服务通过 Connector 接入，机密凭据由受信的连接器运行环境持有。SDK、LangGraph、ADK 和 MCP 提供工具接入点。需要监管的模型调用应显式注册并走 ModelGateway；框架自身的模型、普通消息和最终答复需要宿主接线。

| 职责 | 代码中的落点 | 部署或扩展边界 |
|---|---|---|
| 用户中心与认证网关 | [HTTP](../src/airlok/adapters/http.py)、[JWTAuthenticator](../src/airlok/plugins/identity.py) | 企业 IdP 签发身份 Token；网关按固定信任配置验签，将外部主体、客户端映射到本地主体。远程调用走 HTTP，进程内 SDK 的 Principal 由可信宿主注入。 |
| 规则管理与存储（PAP） | [PolicyRegistry](../src/airlok/policy_registry.py) | 发布时比较预期修订号，按租户写入快照、当前版本和变更记录。管理 API 的管理员认证及权限需由部署方接入。 |
| 属性存储、管理与读取（PIP） | [ConfiguredPolicy](../src/airlok/configuration.py) | 用户、组、工作负载、资源及环境属性随快照管理。求值时合并主体属性，读取资源属性，补充时间等上下文；动态 CMDB 或风险源需要新增同步或读取适配器。 |
| 规则执行与决策（PDP） | [ConfiguredPolicy.evaluate](../src/airlok/configuration.py)、[规则引擎](../src/airlok/rule_engines.py) | 检查角色、项目、资源、参数、能力与限额；可装配 CEL、Cedar 或 Rego 条件求值。命中拒绝规则优先，审批要求交由内核执行。 |
| 强制执行（PEP）与业务微服务 | [授权内核](../src/airlok/service.py)、[签名与验证](../src/airlok/permits.py)、[订单 Connector](../demos/business/connectors.py) | `dispatch` 复核身份、动作摘要、Permit、策略版本、审批与委托链。在同一事务扣减全链额度并置为 `DISPATCHED`，提交后才访问下游。 |
| 内容检测与安全监管 | [GuardPipeline](../src/airlok/content.py)、[ModelGateway](../src/airlok/model_gateway.py)、[异常探针](../src/airlok/observability.py)、[审计导出](../src/airlok/audit_export.py) | 工具输入输出和模型内容在配置的入口检查；拒绝与异常可触发观测事件。任务审计与状态变更共同提交，外部 SIEM 可消费导出的信号。 |

## 3. 风险在哪一步被发现或阻断

| 风险 | 检查位置 | 结果 |
|---|---|---|
| 用户输入或订单文本诱导 Agent 改变指令 | 已接线的工具或模型 Guard；原始用户消息与 Agent 消息需在宿主入口接线 | 按 Guard 配置观察、阻断或脱敏。即使文本检测漏报，退款仍须符合资源授权、预算和审批要求。 |
| 查询 Agent 试图退款，或持有另一 Agent 的 Grant ID | 委托时及动作执行前检查持有人、父链、项目和权限交集 | 拒绝提案或执行。撤销祖先 Grant 后，未派发的后续动作无法沿该链继续。 |
| 并行 Agent 分拆金额或重复调用 | 派发事务核算同一根 Grant 下的累计调用数与额度 | 超限停止；重放已核销 Permit 被拒；同一动作的正常重试返回已有执行。 |
| Agent 伪造批准，或审批后改参数 | 审批端验证真实审核人、审核组、动作摘要和版本；恢复时再核对 | 缺少有效审批时停止。LangGraph 的恢复值无法替代审核决定。 |
| 敏感结果外发或业务操作结果未知 | 输出 Guard、结果脱敏、披露规则、Connector 对账 | 输出被拦可保留业务成功状态并扣留内容；效果不确定时按 operation_id 对账，避免重复退款。 |

## 4. 补齐端到端监管的实施顺序

1. **先补 Agent 交接和消息投递。** 现有 `delegate` 记录授予谁哪些权限，框架仍自己传消息。建议实现一个受控交接 Connector，由宿主在跨 Agent 边上调用。请求绑定任务、源与目标 Agent、消息摘要、分级与接收范围。校验接收方和披露规则、通过内容检查后才投递。接收端按稳定交接 ID 去重，取消或撤销后阻止尚未放行的交接。框架可以在任务开始时预建子 Grant，每次实际投递单独取动作许可。
2. **将外部动作收敛到同一执行边界。** 在框架的工具、模型客户端、队列和最终输出适配处绑定身份与上下文；将订单等服务的访问凭据交给 Connector，并用服务身份和网络策略限制直连。验收时分别检查框架原生工具、后台任务及恢复分支是否都经过 PEP。普通节点间的本地计算可继续由宿主调度。
3. **再引入动态属性。** 为账户停用、订单冻结或风险等级定义权威来源、版本、更新时间与最大有效期。建议异步同步至按租户版本化的本地投影，决策时记录读取版本，派发前复核关键属性，缺失或过期时阻止敏感操作。若下游业务状态仍可能变化，Connector 同时提交预期资源版本，由业务服务在写入时校验。
4. **让跨实例告警能触发受控处置。** 当前可疑活动探针在单进程窗口内计数。可由 SIEM 关联多个实例的拒绝、重放和输出拦截，再由有权限的运维身份调用撤销 Grant 或取消任务接口。保留告警与处置间的关联；对已派发的动作按执行记录跟踪和对账。

第一阶段可独立部署身份源、编排器、airlok 网关与内核、业务微服务及审计接收端。PDP 和 PIP 先保留为内核模块，可共享同一次事务的策略快照。后续拆服务时，应保留额度扣减、Permit 核销和派发标记的一致性。
