# Python 自动插桩和 HTTP Sidecar

[English](interception.md) · [IAM 与 STS](iam_cn.md) · [完整授权流程](agent_workflow_cn.md)

## 1. 运行对照示例

在仓库根目录安装依赖。已有的业务示例继续展示任务、委托、审批和执行。以下示例专门演示接入位置。

```shell
python -m pip install -e ".[sidecar]"
python -m demos.instrumentation 1002
airlok -m demos.instrumentation 1001
airlok -m demos.instrumentation 1002
python -m demos.instrumentation.decorated
python -m demos.sidecar
```

第一条业务命令直接返回模拟订单 1002。插桩后同一个 [OrderService](../demos/instrumentation/orders.py) 可以读订单 1001，读 1002 会以 POLICY_DENIED 非零退出。装饰器示例自行捕获预期的拒绝。Sidecar 示例在回环地址启动两个 HTTP 服务，凭证和密钥仅供本次测试使用。

| 请求 | HTTP | 业务服务调用次数 |
| --- | --- | --- |
| 只有原始身份令牌 | 401 | 0 |
| 签名有效但订单不匹配 | 403 | 0 |
| 获批的订单读取 | 200 | 1 |
| 重复提交同一令牌 | 403 | 0 |

## 2. Python 接入方式

直接使用 `airlok app.py`、`airlok python app.py` 或 `airlok -m package`。默认读取 `config/instrumentation.toml`。可用 `airlok --config custom.toml app.py` 指定配置，也可通过 AIRLOK_INSTRUMENTATION_CONFIG 指定。启动器在当前解释器中执行脚本或模块，保持原有业务函数签名。子进程需单独启动插桩。接入方式借鉴 [OpenTelemetry Python 自动插桩](https://opentelemetry.io/docs/zero-code/python/) 的启动器、插件发现和生命周期，无需安装遥测组件。

[插桩配置](../config/instrumentation.toml) 中的 targets 指定可导入的普通 Python 模块、可选的 class、method、action 和 resource。支持模块函数、实例方法、静态方法、类方法和协程。用 method = "*" 选择此模块或类直接声明的公开函数，可配合 exclude 和 action = "orders.{method}"。不支持生成器、继承方法自动遍历、热重载或直接改写入口脚本中的定义。需要保护的入口函数请用装饰器或移到单独的业务模块。

```python
import airlok

@airlok.guard("orders.refund", resource="order:{order_id}", budget_field="amount")
def refund(order_id, amount):
    return issue_refund(order_id, amount)
```

资源模板只读取简单参数。金额使用非负整数最小单位，未指定 budget_field 时按零计。只写 action 时，resource 从 instrumentation.actions 映射读取。同一个目标只注册一次。类方法和静态方法的 guard 应放在描述符装饰器下方。

进程启动时预加载目标模块并校验配置，失败时停止启动。模块导入期间不应执行业务。已在其他位置缓存的旧引用和任意同进程代码仍可能绕过包装。可信宿主可通过 `with airlok.instrument(path, service=service)` 安装，退出后恢复原方法。配置中的 instrumentors 只加载已安装且明确列出的 airlok.instrumentors 入口点。每个入口点提供无参工厂，返回实现 instrument(admission=...) 和 uninstrument() 的可信对象。

默认以配置身份做逐次 RBAC、ABAC 和单次金额检查。多用户程序应省略固定身份，通过认证后的宿主在 `with airlok.caller(alias, grant_id=grant_id)` 中绑定上下文。需要累计预算时，传入共享的 Airlok 服务并开启 grant_required。此时检查整条授权链并在调用之前事务扣减。调用失败不会退回，重复调用会重新计费。需要人工审批的动作直接拒绝，使用正式的提案和审批接口继续处理。独立 CLI 没有授权账本，不能开启 grant_required。

## 3. HTTP 入站拦截

[部署示例](../deploy/sidecar/orders.yaml) 通过 Kubernetes Service 把原来的 8080 端口指向 Sidecar 的 15080，应用只监听 127.0.0.1:8080。同 Pod 内的其他容器必须可信。调用方仍使用原来的服务地址和业务路径。部署前需构建并提供 airlok:sidecar 镜像，创建 orders-identity Secret，分别提供 reader、executor 两个随机凭证。示例为开发环境的身份模式。生产入口应通过 TLS 或服务网格保护流量。

- [身份模式](../config/sidecar.toml) 使用 [IAM 配置](../config/sidecar-iam.toml) 验证 Bearer 凭证。它允许策略授权的调用，不能证明上游完成了任务审批。默认剥离 Authorization，不转发 Cookie 或调用方自称的身份。只有后端确实需要原令牌时才显式启用 forward_authorization。通过 Python 工厂传入 service 后，可用 X-Airlok-Grant 绑定授权。
- [签名模式](../config/sidecar-signed.toml) 只接受本地 STS 已签发的执行令牌。按实际部署设置 issuer、audience、jwks_url 或 jwks_file、持久化 state_file。核对策略版本、调用主体、租户、资源、动作和 JSON 请求体摘要。一种动作只能映射一条路由。路径参数必须绑定到资源，请求体应与连接器校验后的参数完全一致。签名模式不会再次扣减上游预算。原始用户凭证不能作为备用入口。

```shell
airlok sidecar --config config/sidecar.toml
```

当前只代理指定路径的入站 HTTP 请求，目标固定为回环服务。支持无请求体或 JSON 对象，禁止查询串、编码路径、压缩请求体、重定向和升级连接。请求最大 1 MiB，响应最大 8 MiB。业务返回内容不会自动脱敏。没有全机流量捕获、出站转发、TLS 解密或 MCP 协议转换。

签名令牌在转发前写入本地 SQLite 防重放表。状态文件需持久化，多副本各用自己的库时不能跨副本去重。下游仍应使用传入的幂等键做业务去重。离线验签无法立即感知已签发令牌的撤销。若微服务只接受企业签发的令牌，可在边界使用企业 STS 并限定授权客户端，或让 Sidecar 验证 Airlok 的独立授权凭证。两种模式都需要关闭未受保护的直连路径。
