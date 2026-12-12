# Phase 6A · 生产身份通道与隔离交易授权验收

2026-12-13，个人使用。按本阶段补充边界，生产仅开放原有只读运行、交易声明草稿和独立身份检查。生产审批和执行保持关闭。未新增域名、DNS 或 Authelia 客户端，未扩大券商权限，未提交、修改或撤销真实委托。

## 已部署

| 区域 | 应用发布 | NixOS 代 | 核验 |
| --- | --- | --- | --- |
| [上海](https://sha.dsoleaf.top/strategy/) | 4c38048 | 30 | Windows StrategyIdentity 独立虚拟服务账户，自动启动。私网 TLS 1.3 双向认证、证书指纹、主机名及一次性签名挑战 |
| [新加坡](https://sin.dsoleaf.top/strategy/) | 8b6095f | 41 | 独立 strategy-identity.service，Unix Socket 专用组，客户端核对服务 UID，服务端核对动态用户名、UID 和 PID |

从本地分别执行 stage、dry-activate 和 switch。两地运行源码独立固定，基础设施 [038fdee](https://github.com/dsoyet/nix/commit/038fdee947183945dd816c89d4cf1dd0ece8425c)。NixOS 隔离构建器用本地归档核验 NAR，运行 nix flake check --offline 及两地 nix build --no-link --offline 的 config.system.build.toplevel，均通过。tianqin-mcp-src 使用与锁文件 NAR 一致的本地 store 路径。现网基底只叠加本项目模块。

- 两地 strategy-web、strategy-control.path、strategy-catalog.timer、strategy-peer.timer 和 Caddy 均 active，策略相关失败单元为零。公网原入口返回 303，Manager 未挂载审批路由，探测返回 404。目录为 READY，trading=false，执行类型为空。以实际目录在内存校验交易声明和错误账户，未保存生产交易程序。
- Windows 监听器固定 trade 0bea967，Linux 身份模块 46f2dfb。两地每五分钟由专用 systemd 服务进行两次独立连接，核对同一运行签名、Trading Server 实例及进程摘要。终验两地均通过。不是持久 TCP 会话，也没有把常驻检查身份授予任意策略。监听器仅实现 identify，调用在用服务的只读状态接口，未启用 StrategyListener 或修改原交易服务。
- 上海已实测整链轮换，旧信任链握手失败，新证书握手通过。密钥不入仓库或 Nix Store。当前叶证书到期为 2027-03-13 04:12:12（上海时间），须提前由管理员轮换。签发期 90 天，无自动续签。运维见[区域部署说明](https://github.com/dsoyet/nix/blob/038fdee947183945dd816c89d4cf1dd0ece8425c/docs/strategy.md)。紧急情况下可停用身份服务。交易服务原本机 revoke 与独立停止开关保留。
- 上海首版探针误读 CLI 参数，已改为显式配置并增加测试。新加坡首次激活时 Socket 尚未就绪，增加限定本机拒绝连接或文件尚未创建的十秒等待后，重新冷启动服务和探针通过。身份失败不会降级。

## 授权与安全边界

[Trading Server 审批代码](https://github.com/dsoyet/trade/tree/d62a00c07b56734f49c7793f5e465fa67d55ceaa/src/trading_server) 仅在隔离环境装配。独立应用不信任 Manager 的请求头、会话或批准结论。审批服务使用独立授权码、PKCE S256、state、nonce、固定发行者和用户主体、RS256、专用受众及五分钟内的密码和第二因素证据。回调和页面访问没有批准副作用。审批绑定一次性服务端会话、CSRF、Origin、真实源码和版本、依赖摘要、公钥、区域、实例与运行 ID、账户指纹、完整声明及本次用户设置的期限。审批事务重查活动心跳、当前账户、品种、授权范围和状态。未设置统一交易额度或授权期限。单笔和累计数量限制由声明提供。新运行必须再次审核。

隔离 Chrome 发现 no-referrer 会使表单 Origin 为 null。改为 strict-origin，保留同源表单和拒绝空来源。批准后本地响应引导浏览器以 GET 返回固定 Manager 地址，避免表单跨源重定向。仅在独立测试来源验证。相同协议、主机、端口下不同路径共享来源，Manager 页面脚本可能读取审核内容或冒用已认证会话，路径、Cookie Path 和 CSRF 均不能解决同源脚本风险。生产未配置 APPROVAL_ORIGIN，审核服务未公开。后续可单独决定可信来源。

## 自动化与实测

| 验收 | 结果与范围 |
| --- | --- |
| 创建、编辑与启动 | tests/readonly.py 通过。AST、静态声明、目录、网关、版本、账户、规则校验，保存不执行，生产策略启动请求拒绝且不入队。只读操作流程不变 |
| 独立审核 | tests/domestic_channel.py --browser 使用本机回环 HTTPS、独立测试来源、真实 Chrome、模拟 Manager 快照和身份提供方、实际审批 ASGI 处理器及签名令牌。审核、设定 15 分钟、批准、返回详情、剩余期限与主动撤权通过。仅浏览器回环测试信任临时 HTTPS 证书，策略通道独立执行严格 mTLS 校验 |
| 身份错误与重放 | 错误主体、受众、nonce、陈旧认证、缺少第二因素、身份服务不可达、跨来源 POST、重复审批、停机后批准、错误版本及旧运行授权均拒绝。拒绝申请、撤权及将测试授权到期时间置为过去均验证 |
| 交易生命周期 | Windows 和 Linux 均在 QMT 替身验证独立授权、幂等限价单、部分成交与自有撤单。Linux 通过真实 ScriptTrader 和受限 Python 子进程。测试中两次创建并退出 Manager 模块进程，授权仍有效。两套隔离账本独立审批、撤权及一侧断网，另一侧继续核验。MCP 操作记录为零 |
| Trading Server | Ruff 与 115 项离线测试通过。包括越权、归属、账户变化、过期证书、部分成交、终态、UNKNOWN 不重放及恢复核对。普通 RPC、Trading MCP 逐笔确认流程未改变 |
| 状态与行情 | Linux tests/checkpoint.py、tests/wait_quote.py 通过，测试 SQLite 原子恢复、隔离及定时唤醒。tests/multicontract.py、tests/instances.py 通过。交易恢复必须重新授权，并核对持仓、活动委托、成交及未决意图。有活动委托或未决意图时拒绝恢复 |
| UI 与契约 | tests/baseline.py 三种宽度共 21 张基线图完全一致，tests/preview.py、tests/readonly_web.py 通过。Linux tests/strategy_api.py 执行 [9 个完整示例](STRATEGY_API.md)，覆盖隔离交易管道、部分成交、撤单和 UNKNOWN 分支 |

## 未验证及限制

1. 本人真实 Authelia 近期双因素证据与独立审批客户端尚未接入。浏览器测试和 Web 保存测试为分段验收，未用真实账户完成生产授权闭环。生产仍不可通过 Web 运行交易策略。
2. 生产签名挑战使用专用健康检查身份。隔离授权使用受信运行器签名和依赖摘要，未提供远程主机证明。常驻身份服务与实际交易分派器没有连通。恢复对账以隔离网关替身验证，未在真实持仓、活动委托或未决意图上演练。没有主动切断生产网络。
3. Web 声明按真实目录限制于已接入 QMT、Binance Spot 的限价范围。其他网关或市价能力仅见适配器和隔离测试，不推导实盘可用性。国内 QMT、CTP 实时行情待交易时段补验。
4. 策略停止、到期和撤权均不触发平仓或自动撤单。活动委托可能继续成交，必须独立核对。未知结果不得自动重发。生产实盘启用及各网关验收留待 Phase 6B 单独授权。
