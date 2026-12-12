# Phase 0 · 架构调查

2026-12-12，按上海时间记录。只读查看部署进程、软件包元数据、服务状态及源码。未访问账户、执行 RPC、订阅行情或修改服务。公开版省略主机标识、端点及私有配置。

## 已核实

- 国内 Windows Trading Server 正在运行，海外 NixOS Trading Server active，海外主进程有两个 TCP 监听。两地运行环境均为 Python 3.13 系列、[vn.py 4.5.0](https://pypi.org/project/vnpy/4.5.0/) 和 [vnpy-rpcservice 1.1.0](https://pypi.org/project/vnpy_rpcservice/1.1.0/)。两份部署修订的 src/trading_server/service.py 均 add_app(CentralRpcApp) 并检查 rpc.start。官方服务已扩展启用，未验证端到端收发。
- 本地 Trading Server 207ef88 的 rpc.py 中 CentralRpcApp 继承 RpcServiceApp，CentralRpcEngine 调用官方 init_server，沿用 ZeroMQ REQ/REP 和 PUB/SUB。快照读取经事件队列，广播过滤计时和内部控制事件，复制 Event 并转换时间，附 central_instance、central_sequence。只在可信链路使用 pickle。
- 对照已安装包 rpc_gateway/rpc_gateway.py、rpc_service/engine.py。RpcGateway.connect 订阅空主题并启动客户端，query_all 顺序读取合约、账户、持仓、委托、成交。方法名和对象模型匹配。subscribe 根据 vt_symbol 查原网关，服务端按网关和合约去重并固定订阅。与可释放的 acquire_market_data 租约有区别，退出脚本不能推断上游已退订。推送是全主题，客户端需过滤合约、按行情时间判新鲜度，缓存最新 Tick，按需用 BarGenerator。
- vnpy/trader/object.py 中各对象含 gateway_name 和 vt_symbol。OrderData 含 orderid、type、direction、offset、price、volume、traded、status、datetime、reference。TradeData 含 orderid、tradeid、direction、offset、price、volume、datetime。PositionData 含 direction、volume、frozen、price、pnl、yd_volume。vt_orderid 和 vt_tradeid 为网关加原 ID，vt_positionid 为网关、合约和方向组合。账户持仓不能当作策略敞口，reference 也不保证回传。

## 兼容性判断与下一阶段验证边界

优先使用官方 Gateway。静态兼容范围限于初始化查询和行情接口。以下问题未实测，不能据此开放实盘。

1. Gateway 在 query_all 和回调中替换 gateway_name，对部分对象重新计算 ID。不同网关相同原 ID 会有歧义，send_order 对含多个点的 ID 解包也可能失败。模拟环境核对原网关、实际账户和完整委托 ID，再按成交 ID 去重归属。无法归属则保持未知，禁止按合约批量撤单。
2. 官方顺序查询没有处理本项目 client.py 的探针、快照边界与换代恢复。后续只读验证断线、缺口、重订阅和重复事件。未核对前阻止重复执行。
3. rpc.py 在配置 order_rpc 时会拒绝普通 send_order / cancel_order。官方入口不保证具备写权限。保留现有逐笔确认、账户校验、幂等与审计，自动执行的授权边界需另行决定。不得绕过，也不新建交易 SDK。

## 部署与认证

现有 nix 工作区含本地修改，以下以 hosts、modules/services/trading-server.nix、authelia.nix、tianqin-oidc-client.nix 和部署文档为设计参考。Aliyun 的 Authelia、Caddy 与交易 MCP 服务 active，OVH 的 Caddy active。国内交易服务为独立 Windows 节点。当前主机服务状态不能证明 OIDC 登录或网关就绪。

后续方案，尚未实施：

- 本仓库维护应用及部署模块。笔记本为 Aliyun 和 OVH 独立选择已提交 SHA，使用已有 Linux 构建环境与对应 NixOS flake 输出，复制构建闭包到单台目标，先检查 dry-activate，再按授权切换和回滚。目标无需 GitHub。禁止将可写策略和生产状态打包进 store。
- 两地各自 Caddy、Web Manager、SQLite、日志和配置。各自注册 Authelia OIDC 客户端，沿用授权码和 PKCE S256，登录时验证身份后建立有期限的本地会话。认证端不可达时有效会话继续，到期需重新登录。无跨区数据库、调度或笔记本常驻依赖。
- 每个 ScriptTrader 独立 systemd unit、Python、工作目录、MainEngine 和 EventEngine。固定运行版本并保留其 GC 根，避免绑定 Manager 生命周期或因应用版本切换触发运行单元重启。一次性任务 Restart=no。Manager 重启先核对单元和记录，禁止重放。后续需验证升级前后进程、行情与委托连续性。长期和组合策略分别复用 CtaStrategy 与 PortfolioStrategy。

原型确认前停在 Phase 1。
