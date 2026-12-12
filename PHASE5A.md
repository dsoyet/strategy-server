# Phase 5A 多合约与策略级授权验收报告

2026-12-13 · 正式接口，隔离验证。未修改生产开关、证书、网络、NixOS 或区域部署，未向真实账户报单或撤单。两地已部署版本仍以 [Phase 4B](PHASE4B.md) 为准。

## 编写与安装

沿用 program.py、manifest.json 及 strategy.py 的 install、update、remove。Web 只负责原有管理与展示。单合约 symbol 保持兼容，多合约使用同一网关下的 symbols。以下为隔离测试的合约名示例。

```json
{
  "name": "双合约观察",
  "gateway": "TEST",
  "symbols": ["ONE.LOCAL", "TWO.LOCAL"],
  "stale_seconds": {"ONE.LOCAL": 1, "TWO.LOCAL": 4},
  "permissions": ["market.read"]
}
```

在 run(engine) 中消费 engine.quotes()。每条行情按 vt_symbol 区分，使用 engine.get_tick(symbol) 获取另一腿，返回 None 时跳过本次计算。默认有效期 3 秒，以带时区的行情时间计算。engine.market_state() 给出各合约状态。继续通过 engine.ui 输出。每个合约独立维护租约、续期时间和缓存。一个合约失效不将另一合约标为过期。

## 策略授权边界

- 旧只读脚本无需申请交易权限。指定 account 时走独立通道。worker 从 STRATEGY_CHANNEL 指向的文件或系统凭据目录下的 strategy.json 获取配置。未配置则拒绝。禁止在策略包内存储凭据。
- 管理员应核对已安装源码、声明、应用版本、Python、依赖锁文件与协议摘要。每次运行产生临时 Ed25519 密钥。通过独立可信渠道比对 review.json 与 Trading Server 记录，在交易服务本机审核有效期、身份与权限摘要。审核、批准、撤销和协议见 [Strategy v1](https://github.com/dsoyet/trade/blob/9eb64892b18e4f105645118fb246b393581402b2/docs/strategy-v1.md)。Web 无批准入口。更换运行实例或版本均需重新批准。只允许受信管理员审查过的 Python 代码，身份摘要不提供主机远程证明，也不将 Python 解释器变成沙箱。
- engine.read(table) 支持 accounts、positions、orders、trades，分别要求 account.read、position.read、order.read、trade.read。账户视图可以包含授权范围内的其他委托。能读取不代表能撤销。普通行情 RPC 原有只读边界不变。
- engine.submit(request_id, **order) 需要 submit 权限及 rules 中对应合约的 types、sides、max_volume、max_total_volume、limit_range。数量及价格用十进制字符串。累计按提交量保守占用，撤销不返还。市价需要显式声明且没有成交价保证。交易服务原有保护继续生效。
- engine.cancel(request_id, vt_orderid) 需要 cancel 权限及本次运行可证明归属的活动委托。每个意图使用独立且稳定的请求 ID。结果不明时只用 engine.operation(request_id) 及原生委托、成交核对，禁止换 ID 重放。正常结束请求回收授权。失联应在交易服务端主动核验与撤权。停止与撤权均不自动撤单或平仓。
- 两地各自维护身份、审核记录和有效期。Aliyun 到 Windows 设计为双向 TLS，绑定服务名称与客户端证书指纹。OVH 使用受保护的 Unix Socket 和内核提供的进程身份。独立监听器默认关闭。Trading MCP 继续逐笔授权。普通 RPC 无新增交易方法。应用包仅引入协议客户端，不包含 PaperDesk。

## 隔离验收结果

| 项目 | 证据与范围 |
| --- | --- |
| 多合约 | tests/multicontract.py 通过。官方 ScriptTrader 与 RoutedRpcGateway 使用模拟租约服务。两份租约均续期、释放，第一腿单独过期并恢复。 |
| 国内链路 | tests/domestic_channel.py 通过。Windows 回环双向 TLS、ScriptTrader、TradingGuard 和 QMT 适配器，券商 SDK 替身。重复提交、部分成交、读取、自有撤单、撤权通过。 |
| 交易服务 | pytest 全量 110 项通过，Ruff 通过。Portfolio 原生适配器使用 REST 替身，覆盖限价、市价、授权范围、身份变化、归属、重启、UNKNOWN 不重发及 MCP 边界。CTP 会话丢失用替身验证。 |
| 身份 | Windows 与隔离 Linux 双向 TLS 通过。Linux 另验证 SO_PEERCRED。未验证实际跨主机网络、生产证书和服务用户。 |
| 兼容性 | tests/instances.py、readonly.py、readonly_web.py、preview.py 通过。baseline.py 在 1440、390、320 三种宽度共 21 个画面一致。原 Phase 3B paper_lab.py 浏览器流程通过，其结果仅代表模拟入口。 |

## 未验收范围

本期市价仅接入 Binance Portfolio。Spot、IB、QMT、CTP 沿用限价能力，未支持的组合拒绝。IB 与 Spot 未单独走完新授权全链路。没有真实撮合或生产验收。国内 QMT、CTP 实时行情仍待正常交易时段补测。任何生产启用均需另行授权和部署前身份、账户及异常对账核验。
