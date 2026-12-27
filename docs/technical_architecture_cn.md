<p align="center">
  <img src="imgs/airlok.png" alt="Airlok" width="96">
</p>

# Airlok 技术架构与安全规范

[English](technical_architecture.md) | [简体中文](technical_architecture_cn.md)

[多 Agent 运行流程、授权中心组件与待完善的接入点](agent_workflow_cn.md)

适用于当前仓库实现，说明已实现架构行为、安全数学契约与部署方责任。

---

## 1. 架构总览与核心设计哲学

![Airlok 总体架构](imgs/system-architecture.svg)

沿实线可以看到一次调用的路径。网关识别调用方，Airlok 核对授权链和预算，连接器再访问工具或微服务。虚线表示身份、策略和令牌服务在哪些环节参与。 图中按职责划分控制面与数据面，两者可以运行在同一进程。

### 企业工作流如何推进

企业工作流由员工、Agent 和微服务共同完成。业务系统负责派工、传递消息和推进流程。Airlok 只对接入的操作实施控制，例如读取资料、向另一主体委托权限、修改业务数据和对外发送结果。各阶段可重复或跳过，纯微服务流程也可以直接接入。

![企业参与者、工作阶段、Airlok 控制措施与交互系统](imgs/architecture-overview.svg)

[Mermaid 源码](mermaid/architecture-overview.mmd)

**接入边界由宿主决定**。可信宿主通过 SDK、HTTP 网关或 MCP 绑定调用身份和任务授权。普通消息、模型调用和最终答复需要宿主显式接入。星号标出的 A2A 消息投递、下游 Token 置换和个人信息检测需要额外的连接器、身份服务或检测规则。详见[安全集成](security_integrations_cn.md)。

### Agent 运行循环与 Airlok 介入点

实线表示 Agent 的执行路径，虚线箭头指向 Airlok 的介入点。模型直接答复时可以跳过工具调用，仍需经过输出检查。模型提议调用工具时，Airlok 会在派发前复核授权链、资源策略、预算和审批状态。工具结果回到上下文前，还要检查其中是否夹带了恶意指令。

![Agent 推理与执行循环中的身份、输入、授权、审批、隔离执行、输出检查和审计](imgs/enterprise-integration.svg)

[Mermaid 源码](mermaid/enterprise-integration.mmd)

[多 Agent 工作流示例](agent_workflow_cn.md#1-一笔退款经过哪些-agent)展示了查询、委托、独立审批和执行如何衔接。

<details>
<summary>查看 Airlok 内部组件与数据流</summary>

![Airlok 接入、治理、存储与执行组件](imgs/kernel-components.svg)

[Mermaid 源码](mermaid/kernel-components.mmd)

</details>

### 1.1 多 Agent 业务生命周期与三面物理隔离架构

在企业真实场景中，多个 Agent 分工协作（主管规划、子任务派发、工具调用、结果汇报）。传统架构与 Airlok 架构的核心差异在于**是否存在独立的、不可逾越的零信任控制面**：

#### 架构形态 1：传统多 Agent 协同（业务面与数据面混同，控制面缺失）

在这种架构中，规划 Agent 分派任务，执行 Agent 持有生产凭据。工具调用缺少独立的授权检查，恶意指令可能诱导执行 Agent 使用超出当前任务所需的权限。

![传统多 Agent 工作流与凭据暴露风险](imgs/traditional-workflow.svg)

[Mermaid 源码](mermaid/traditional-workflow.mmd)

---

#### 架构形态 2：Airlok 赋能后的企业级架构：三大体系与各环节切面干涉图

引入 Airlok 后，系统形成三个清晰的边界：**企业现有的多 Agent 业务体系**、**新部署的 Airlok 零信任控制面**，以及包含**受控连接器与执行沙盒（MicroVM / Docker 硬件隔离）的受控执行面**。通过不同框形（圆角框代表 Agent、矩形框代表安全模块、双边框代表连接器与执行沙盒、圆柱形代表生产系统）与不同箭头样式，直观呈现 Airlok 在各环节的切面干涉：

![Airlok 在规划、授权与执行中的介入点](imgs/action-interception.svg)

[Mermaid 源码](mermaid/action-interception.mmd)

> **图框样式与箭头语义说明**：
> - **框体形状区分**：
>   - **三大虚框**：蓝色大虚线框为企业已有业务体系，绿色大虚线框为新部署的 Airlok 零信任控制面，橙色大虚线框为受控执行与隔离沙盒面。
>   - **倒角圆角框 `( ... )`**：业务 Agent 智能体（仅负责思考推理，零生产凭据）。
>   - **直角矩形框 `[ ... ]`**：Airlok 内核确定性治理模块与审计引擎。
>   - **双边框 `[[ ... ]]`**：受控业务连接器（真实私钥受控驻留点）与**受控隔离沙盒（MicroVM / Docker 硬件级物理隔离环境）**。
>   - **菱形框 `{ ... }`**：策略规则判定点（免审放行 vs 人机审批）与调用类型路由。
>   - **圆柱形 `[( ... )]`**：企业核心底层生产数据库，以及**不可篡改审计链存证库（SHA-256 Merkle / WORM 存储）**。
>   - **药丸框 `([ ... ])`**：外部系统与参与者（业务用户、人类合规主管、MCP 协议网关、企业外部 SIEM / SOC 监控平台）。
> - **箭头样式区分**：
>   - **细实线 (`──>`)**：业务面原生数据流（User、LLM 与各类 Agent 之间的推理派发与响应交付）。
>   - **虚线 (`┈┈>`)**：Airlok 非侵入切面代理（MCP 拦截提议、注册 Principal、回填脱敏安全结果，以及 SIEM 异步日志流）。
>   - **粗实线 (`══>`)**：控制面强约束与生产/沙盒执行（状态机跃迁、人类审批签名、携带单次许可调用生产系统、在沙箱内隔离运行，以及事务内写入不可篡改审计链）。

#### 关键安全干涉点说明：
1. **规划与准入（G1）**：主管 Agent 启动时强绑定至认证的四元组 `Principal`，明确项目归属与角色集合，从根源切断未授权跨项目横向穿透。
2. **委托衰减（G2）**：子任务派生时，权限集与配额严格遵循单调收敛公理 $\text{Scope}(Child) \subseteq \text{Scope}(Parent)$，子 Agent 绝无提权可能。
3. **提议模式锁（G3）**：拦截 Agent 意图，校验 JSON Schema 与乐观并发控制版本号（`expected_version`），防止并发竞争修改。
4. **全祖先配额锁（G4）**：在排他行级数据库事务中原子核验并扣减委托链所有祖先节点的累计预算（`max_units` 与 `max_calls`），彻底封杀化整为零的蚂蚁搬家攻击（Smurfing）与 TOCTOU 竞态。
5. **内核反自我审批（G5/G6）**：针对涉及资金、转账或基础设施变更的高危动作，内核硬编码物理拒绝非人类主体的审批请求（`REVIEWER_REQUIRED`），强制由经独立认证的人类合规主管签署。
6. **单次 Ed25519 许可锁（G7）**：准入通过后签发秒级一次性消费签名 Permit，并在外部执行前将状态机原子推进至 `DISPATCHED`，彻底杜绝网络重试引发的重复执行与资金双花。
7. **受控连接器隔离与脱敏（G8）**：真实数据库连接串、支付密钥驻留于受控连接器内部，执行结果经字段级递归脱敏后安全回填给 Agent 上下文。
8. **不可篡改存证（G9）**：全生命周期事件以 SHA-256 链接入 Merkle 哈希链，提供满足金融与监管合规的法证级证据链。

---

### 身份认证与令牌签发

![身份认证与令牌签发](imgs/iam-architecture.svg)

### Agent 之间如何逐跳委托

![逐跳委托](imgs/agent-delegation.svg)

宿主传递授权 ID，每个 Agent 使用自己的身份凭证。详见[连接器执行与 STS 选择](iam_cn.md)。

### 企业令牌交换

Agent 提交动作时携带自己的身份令牌和 Grant ID。执行时，Airlok 先核销内部执行许可，再用身份令牌向企业 STS 换取权限受限的访问令牌。下游令牌只交给连接器。

![Agent、网关、策略引擎、企业 STS、连接器与微服务的调用时序](imgs/enterprise-token-exchange.svg)

## 2. Agent 权威身份绑定与指纹体系

### 2.1 权威四元组身份凭证（Principal）

在 Airlok 中，Agent 既不是模糊的字符串会话标识，也不是共享运行环境凭据的黑盒机器人，而是在配置快照与密码学级别强绑定的第一公民（First-Class Entity）。

每一次任务发起、权限委托、动作提议和执行消费，必须出示不可变的权威主体对象 `Principal`：

```python
@dataclass(frozen=True)
class Principal:
    tenant_id: str                          # 租户物理隔离域 (Tenant)
    subject_id: str                         # 归属的人类法定责任主体 (User/Human)
    workload_id: str                        # 运行负载模板与物理类型 (Workload Profile)
    agent_id: str | None = None             # 具体的 Agent 实例唯一标识 (Agent Instance)
    project_ids: tuple[str, ...] = ("default",) # 允许操作的项目隔离域
    roles: tuple[str, ...] = ("operator",)      # 被授予的 RBAC 角色集合
```

每个 Principal 拥有一个由不可变属性派生的全局唯一确定性哈希指纹：

$$\text{Principal.key} = \text{SHA-256}(\text{tenant\_id} \parallel \text{subject\_id} \parallel \text{workload\_id} \parallel (\text{agent\_id} \lor \text{""}))$$

### 2.2 启动期配置锁定的身份完整性验证

系统在启动时加载不可变策略快照并执行严格校验，请求中调用方自称的身份字段一律被忽略：
- **Agent 与人类互斥性约束**：`workload.kind == "agent"` 与 `identity.agent_id is not None` 在逻辑上强制充要等价。Agent 工作负载必须且只能绑定唯一的 `agent_id`；人类工作负载严禁携带 `agent_id`。
- **法定责任主体绑定**：任何 Agent 的 `subject_id` 必须显式绑定已注册的人类主管用户（如 Alice），确保 Agent 的任何链上操作都能穿透回溯到法定自然人。
- **全局指纹排重**：策略中严禁存在碰撞的 `(user_id, workload_id, agent_id)` 组合，彻底杜绝混淆代理（Confused Deputy）冒名顶替。

---

## 3. 五层纵深防御权限梯度（5-Tier Privilege Hierarchy）

Airlok 对 Agent 的工具调用实施从物理形态到单次调用的 5 层收敛控制，权限在每一层只能单调收窄，绝对不可向外突破：

![五层权限与委托限制](imgs/privilege-hierarchy.svg)

[Mermaid 源码](mermaid/privilege-hierarchy.mmd)

### 3.1 权限计算的数学契约

对于任意主体 $P$ 尝试对资源 $R$ 执行工具操作 $T$，其实际最终有效权限集合 $\text{EffectivePermissions}(P, T, R)$ 严格定义为 5 层的交集：

$$\text{EffectivePermissions} = \text{RoleBindings}(P) \cap \text{WorkloadCeiling}(P) \cap \text{ResourcePolicy}(T, R) \cap \bigcap_{G \in \text{Ancestors}} \text{GrantPermissions}(G)$$

- **显式拒绝优先（Explicit Deny Overrides All）**：任何匹配到 `effect = "deny"` 的规则拥有最高裁决权，立即阻断。
- **精确命名无通配符**：工具与资源标识符执行强一致字符比对，策略中 `*` 不充当任意正则通配符，防止路径穿越模糊匹配。

---

## 4. 针对高级攻击链的五重封杀机制

在热钱包、大额转账与高权限生产环境中，攻击者会利用各种漏洞试图绕过安全策略。Airlok 内置了专门针对高危攻击链的硬核防线：

![五类攻击手法与对应防御措施](imgs/attack-defenses.svg)

[Mermaid 源码](mermaid/attack-defenses.mmd)

### 4.1 防线详解

1. **防线 1：全祖先累计预算原子锁（`max_units` 与 `max_calls`）**
   - 传统风控往往只检查“单笔金额是否大于阈值”，黑客通过高频小额转账（蚂蚁搬家攻击）可在数分钟内排空资金池。
   - Airlok 的 Grant 机制约束的是**整棵委托子树生命周期内的累计总配额**。根任务限定总额度后，所有派生子 Agent 的消耗均实时累加到父级，一旦累计额度超限立即抛出 `BUDGET_EXCEEDED` 阻断。
2. **防线 2：数据库强一致性事务锁（Anti-TOCTOU）**
   - 传统系统采用“先查询当前累计总额、再比对限额、最后执行插入”，在瞬时并发下存在读写时差漏洞。
   - Airlok 的 `service.dispatch()` 运行在严格排他的数据库行级事务中，在同一事务内完成整条委托链的配额校验与扣减，彻底阻断并发穿透。
3. **防线 3：密码学项目隔离与递归数据脱敏**
   - 开发者工作站绑定的主体仅拥有 `office-dev` 项目作用域，对属于 `core-settlement` 的热钱包签名机无权提议任何动作。
   - 即使连接器或工具调用返回了包含密钥或诊断日志的报文，`safe_result` 在报文离开沙箱前递归扫描并将全部私钥清洗为 `[REDACTED]`。
4. **防线 4：严格反自我审批与审批人资格强核验**
   - 策略引擎强制 `human_required = true` 与独立审批组绑定。
   - 即使 Agent 获得了带有审批权限角色的凭据，内核在物理逻辑上硬编码拦截任何 Agent 主体调用 `decide()`，必须由独立合规审核员在专用控制台完成决策。
5. **防线 5：单次消费 Ed25519 签名许可锁**
   - 任何高危动作在执行前必须申请带有毫秒级短时有效期的 Ed25519 Permit。
   - 内核在调度时先将执行状态机推进到 `DISPATCHED`，再调用底层工具。任何已被消费或过期的 Permit 二次提交立即被判定为 `PERMIT_REPLAY` 拦截并记入高危安全告警。

---

## 5. 核心动作状态机与执行生命周期

一个受 Airlok 管控的工具调用遵循严格单向流转的状态机：

![动作从提议到执行与对账的状态转换](imgs/action-lifecycle.svg)

[Mermaid 源码](mermaid/action-lifecycle.mmd)

### 5.1 执行状态定义与幂等保障

| 执行状态 | 状态语义与安全约束 |
| :--- | :--- |
| `PREPARED` | 动作草案已生成，参数与策略版本已哈希固化，尚未产生任何物理副作用。 |
| `APPROVAL_REQUIRED` | 命中高危阈值，挂起等待独立人工在控制台审核。 |
| `DISPATCHED` | Permit 已被单次消费核销，祖先预算已扣减，执行进入外部连接器阶段。 |
| `SUCCEEDED` | 连接器报告成功，响应结果经由 `safe_result` 脱敏后落库。 |
| `FAILED` | 连接器抛出 `NoEffectError`，明确证明下游未产生实质改变，已扣减预算安全回滚。 |
| `UNKNOWN` | 发生网络断连或服务崩溃，无法确定外部效果，**坚决禁止盲目重试，防止双花**。 |

- **防重放机制**：数据库中不依赖软标记字段，而是通过执行记录主键和不可逆的状态跃迁保证唯一性。重复提交相同的 `idempotency_key` 直接返回已准入的执行结果，避免重复执行。
- **业务对账与租约保护（Reconciliation）**：针对 `UNKNOWN` 状态，任务所有者调用 `reconcile_execution` 获取排他租约，由连接器执行只读反查证据，未取得确凿结果前保持不确定状态。

### 5.2 受控代码执行沙盒与硬件级隔离（Execution Sandboxes）

在许多复杂的 Agent 工作流中，智能体需要执行动态生成的 Python、Bash 或不可信分析脚本（例如数据分析、代码补丁验证、文本抓取解析）。如果直接在业务 Agent 宿主进程或共享 Pod 容器内运行，恶意提示词注入可诱导 Agent 读取环境变量（泄露云控制台凭据、K8s SA Token）甚至利用 Linux 内核 0day 实施容器逃逸。

Airlok 针对不可信代码执行建立了专门的**双轨受控执行边界**：
- **结构化业务 API 与资产转账**：统一走**可信连接器（Connectors）**，Agent 内存零私钥驻留。
- **动态代码与命令行执行（`sandbox.exec` / `sandbox.microvm`）**：强制重定向至**受控隔离沙盒**中运行。

#### 1. 容器级网络断连沙箱（Docker Runner: `sandbox.exec`）
- **物理断网隔离（Network Isolation）**：容器启动时强制附加 `--network none`，杜绝任何外联通信、反弹 Shell 或跨主机网络横向渗透。
- **零宿主目录挂载（No Host Mounts）**：严格禁止挂载宿主机文件系统或共享工作区，从根源阻断符号链接跨租户穿越攻击。
- **不可变镜像强哈希绑定（Immutable Pinned Image）**：镜像名称必须强制携带 SHA-256 摘要（如 `python:3.11-slim@sha256:...`），防御镜像投毒与中间人篡改。
- **物理配额硬限制与看门狗熔断**：严格约束容器 CPU、内存与执行超时（`timeout_seconds`），防止死循环消耗集群资源发起拒绝服务攻击。

#### 2. 硬件级微虚拟机沙箱（MicroVM Runner: `sandbox.microvm`）
针对多租户公有云或极高危金融环境，Airlok 支持对接 Kata Containers（QEMU / Cloud-Hypervisor / Firecracker）与 gVisor（runsc）：
- **硬件虚拟化硬件级硬隔离**：利用 CPU 硬件辅助虚拟化（Intel VT-x / AMD-V），为每个沙箱实例分配专属独立的微内核 Guest OS（Guest Kernel）。
- **彻底杜绝内核级容器逃逸**：即使执行的恶意代码攻破了沙盒内的 Linux 内核，也无法逃逸触碰宿主机物理内核。
- **运营者资质防伪证明（`RuntimeQualification`）**：要求对宿主机安全守护进程与 MicroVM 运行时配置生成 SHA-256 摘要并绑定有效期，防止沙箱在运行时被静默替换或恶意降级。

无论代码在 Docker 还是 MicroVM 沙箱中运行，其标准输出和错误流必须经过**递归脱敏引擎（Recursive Redactor）**，在报文离开沙箱前强制将敏感私钥、API Key 和密码清洗为 `[REDACTED]` 后方可安全回填给 Agent 上下文。

---

## 6. 不可篡改审计链与外部状态锚定

### 6.1 事务内哈希链（Hash-Chained Audit Events）

所有的动作提议、审批决定和调度事件均在同一数据库本地事务内写入 `audit_events` 表。每条审计事件包含前向哈希指针，形成严格的密码学单向不可篡改链条：

$$\text{record\_hash} = \text{SHA-256}(\text{prev\_hash} \parallel \text{event\_id} \parallel \text{timestamp} \parallel \text{task\_id} \parallel \text{principal} \parallel \text{kind} \parallel \text{metadata})$$

任何对历史行记录的篡改、乱序或插入操作，均会在整链校验时触发哈希不匹配阻断。

### 6.2 外部签名检查点（Cryptographic Checkpoint Anchoring）

为了防范具有数据库最高写权限的特权管理员恶意截断尾部审计日志：
- `create_checkpoint()` 提取当前链头哈希 `head_hash` 与事件序列总数 `sequence_count`，使用独立的离线审计私钥生成 Ed25519 签名凭证。
- 签名凭证异步推送到外部 WORM（Write Once Read Many）只读审计日志存储或公共时间戳服务。
- `verify_checkpoint()` 可在毫秒内验证整条链的完整性，任何尾部截断攻击均会被即刻捕获。

---

## 7. 云原生 Kubernetes 部署拓扑深度剖析

在生产环境中，Airlok 控制面组件与业务 Agent 的物理部署拓扑直接决定隔离强度与资源效率：

![Kubernetes 边车、集中网关和安全节点池部署方式](imgs/kubernetes-deployment.svg)

[Mermaid 源码](mermaid/kubernetes-deployment.mmd)

### 7.1 三种部署形态全方位对比矩阵

| 评估维度 | 模式 A：同 Pod Sidecar | 模式 B：独立集群服务网关（推荐） | 模式 C：专有隔离安全节点池 |
| :--- | :--- | :--- | :--- |
| **隔离级别** | 中等（共享 Pod 网络与 IPC 命名空间） | **高**（Pod 级进程、网络与命名空间强隔离） | **最高**（硬件虚拟化与物理机内核完全物理隔离） |
| **签名私钥暴露面** | 随业务 Pod 副本分散扩散到每个节点 | **集中收敛**（私钥仅保存在 Restricted 安全 Pod 中） | **硬件受护**（私钥锁定在 TEE / HSM 硬件模块中） |
| **网络调用延迟** | 极低（< 0.5ms，走本地回环环回网络或 UDS） | 低（2ms ~ 5ms，走集群内服务网络与 mTLS） | 中等（5ms ~ 15ms，含微虚拟机启动开销） |
| **资源开销** | 较高（Sidecar 数量随业务 Pod 副本线性倍增） | **最低**（共享弹性 Deployment，支持 HPA 按需扩缩） | 较高（需配置专属物理节点池与硬件虚拟化支持） |
| **生命周期解耦** | 耦合（安全规则或边车升级易引发业务 Pod 重启） | **完全解耦**（安全控制面平滑热升级，业务零感知） | **完全解耦**（计算与调度生命周期独立运维） |
| **多语言生态支持** | 良好（通过 localhost REST 端口接入） | **极佳**（支持 HTTP REST API、gRPC 与标准 MCP） | **极佳**（通过标准控制面调度接口交互） |

### 7.2 生产落地推荐准则

1. **企业多应用微服务与分布式多 Agent 协作**：
   - 强烈推荐 **模式 B（独立集群服务网关）**。
   - 业务 Agent 无需感知底层安全存储细节，统一通过 mTLS 访问安全网关。签名私钥完全与业务容器物理隔离，安全团队可独立发布新的策略快照，对业务运行零干扰。
2. **高危任意代码执行（Devin / AutoDev 类代码解释器）**：
   - 结合 **模式 C（专有隔离节点池）**。
   - 将 Python/Bash 代码执行路由至配置了 Kata Containers 或 gVisor（runsc）的专有节点，阻断任何可能的容器逃逸与内网侧向扫描。

---

## 8. 安全边界与非目标（Security Boundaries & Non-Goals）

为了确保工程落地与威胁模型的客观性，明确以下安全边界与非目标声明：

1. **同进程可信边界**：
   - 当在纯 Python 单进程环境中使用 SDK 时，宿主环境被视为完全可信。若攻击者已经取得宿主进程的任意内存读写特权，可绕过进程内 SDK。需要强安全隔离的场景，必须通过独立安全网关或沙箱容器部署。
2. **连接器凭据防绕过**：
   - 业务后端系统（如数据库、第三方支付网关）必须在网络与认证层面强制要求“仅接收来自 Airlok 网关的合法请求”，严禁 Agent 持有能直连后端的持久凭据。
3. **内容检测的防御纵深**：
   - 本地规则引擎与外部检测服务（如 Google Model Armor）提供高效的风险过滤，但不能保证捕获所有未知零日注入攻击。系统的绝对安全由底层的强权限隔离、预算锁与人工审批共同构成闭环防御。
4. **特权管理员审计约束**：
   - 框架哈希链保证日志在应用层不可篡改；针对具有全盘擦除权限的云服务商超级管理员，必须结合外部只读检查点与 WORM 日志管道实现合规保留。
