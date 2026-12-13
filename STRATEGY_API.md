# Strategy Server 单文件策略契约

目标环境为 Python 3.13、标准库、vn.py 和 vnpy_scripttrader。生成一份可直接粘贴的 Python 文件，不依赖外部文件、密钥或未安装的包。用户用 Authelia 登录后保存源码，再点击启动。**启动即实际执行可信 Python，可经所选网关操作真实账户，包括撤销已有活动委托。** 没有模拟开关。测试以下代码只能使用替身。

## 先查询环境

在目标区域的 Trading MCP 调用 `get_strategy_capabilities()` 看网关摘要，再调用 `get_strategy_capabilities(gateway=网关名, search=名称或代码)`。分页使用 `limit` 和 `cursor=next_cursor`。从 gateways 和 items 的同一网关取 gateway、account、state、execution_enabled、trading、order_types、time_in_force、post_only、reduce_only、vt_symbol、price_tick、quantity_step、minimum_quantity。null 表示未知。无法确定时查询网关或向用户核实，禁止猜测标识、交易能力、数量、方向或价格。账户由网关实际连接决定。摘要不会保证下单时仍可交易。

## 文件和生命周期

顶层唯一字面量字典 STRATEGY，name 为 1–40 字符，gateway 为区域内实际名称。可选 `kind` 只能填「一次性」「长期」「组合」，省略时显示为「长期」。分类仅用于展示和筛选，退出时机仍由 `run` 决定。初始行情填 symbol 或非空、不重复的 symbols 列表。可选 stale_seconds 为初始合约到正整数秒数的字典，默认 3。保存静态检查语法与目录，不执行代码。参数直接写在源码，停止后编辑保存，下次启动生效。单个进程使用一个路由网关，可操作该网关其他合约。每次启动调用一次同步 run(engine)，返回即结束。停止时 engine.stopping 被置位，长循环应主动退出。停止、退出或重启都不会自动撤单、平仓或重发指令。不要在模块加载时交易。

## ScriptTrader

以下调用均以 engine 为接收者。使用 `from vnpy.trader.constant import Direction, Offset, OrderType` 导入枚举。

- `buy(vt_symbol, price, volume, order_type=OrderType.LIMIT)` 买开，sell 卖平，short 卖开，cover 买平，签名相同。价格和数量使用合约原生单位，满足步长、最小数量和交易所规则。
- `send_order(vt_symbol, price, volume, direction, offset, order_type=OrderType.LIMIT, *, post_only=False, reduce_only=None, time_in_force=None)`。direction 取 Direction.LONG 或 SHORT。offset 使用 Offset 枚举。成功取得 vt_orderid 字符串只代表已取得编号。市价传 price=0。
- 详情页「委托与成交」自动记录当前安装版本各次运行取得的委托编号和报单参数，无需调用 ui。编号本身只显示「未确认」。运行中读取本地 OMS，停止后由现有区域目录任务约每 3 分钟核对一次，展示最近取得的状态及逐笔成交（北京时间）。未取得编号或 OMS 尚无对应记录时，不根据价格、数量推测归属。停止后仍可能成交。
- `cancel_order(vt_orderid)` 按同网关缓存中的真实编号发起撤销，返回 None。等待委托状态及成交回报确认结果。
- `get_tick(vt_symbol)`、`get_contract(vt_symbol)`、`get_order(vt_orderid)`、`get_account(vt_accountid)`、`get_position(vt_positionid)` 返回原生数据对象，未找到为 None。最新 Tick 可能已过期。QMT 本地未缓存的合约按需向服务端解析。
- `get_all_contracts()`、`get_all_accounts()`、`get_all_positions()`、`get_all_active_orders()`、`get_all_orders()`、`get_all_trades()` 返回所选网关数据序列。QMT、IBKR 的活动委托按调用向 Trading Server 查询，以处理当日委托过期和券商活动编号。其他查询使用本地 OMS 快照，空序列不证明远端无记录。委托看 status、volume、traded、is_active()，成交用 vt_orderid 关联、vt_tradeid 去重。部分成交后撤销只影响剩余量。
- 参数或合约不合法可能抛 ValueError，断线或请求失败可抛 OSError、RuntimeError。UNKNOWN、缺少编号、超时均可能已送达。记录异常与请求编号，暂停交易，重新核对账户、仓位、活动委托及成交，无法确认时人工查证。不能自动重试或用本地状态推断已成交。

| 网关 | 当前原生路由 |
|---|---|
| Binance Spot | LIMIT，GTC，买卖按现货处理，开平映射 NONE |
| Binance Portfolio | LIMIT 默认 GTC，可指定 post_only=True 或 time_in_force="GTX"。MARKET 不带有效期，FAK 对应 IOC，FOK 对应 FOK。双向持仓用 OPEN / CLOSE 区分持仓侧，单向 CLOSE 自动只减仓。仅单向可显式 reduce_only=True，配 CLOSE 或 NONE |
| IBKR | LIMIT，默认 DAY，可指定 GTC，开平映射 NONE |
| QMT | LIMIT，DAY，整数股，buy 买入、sell 卖出 |
| CTP | LIMIT，DAY，用 OPEN、CLOSE、CLOSETODAY、CLOSEYESTERDAY，按交易所区分平今昨 |

以目标区域实时结果及券商、交易所实际规则为准。普通 RPC 和 Trading MCP 的交易流程独立。

## 行情、界面和状态

- 初始订阅自动取得共享租约。`subscribe([vt_symbol, ...])` 同网关追加订阅，重复项忽略，未知合约报 ValueError。退出释放。`market_state()` 返回各订阅合约的 live、stale、offline 或 unavailable。
- `quotes()` 持续迭代新鲜 Tick，停止时结束。`wait_quote(timeout=1.0)` 等任一新鲜 Tick，超时或停止返回 None，秒数非负，非法值抛 ValueError。定时逻辑使用 time.monotonic() 和截止时间，即使一直收到报价也应检查时钟。
- `ui(**fields)` 增量更新。stage、message 为阶段与触发条件，metrics 为 [[名称,值]]，series 为 [[名称,数值列表]]，window 为横轴标签列表，steps 为步骤名列表，completed 为已完成步数，table 为 [表头列表,二维行列表]。用有限 JSON 数值，未知字段报 ValueError。`event(text)` 写事件和运行日志。两者返回 None。
- `save_state(dict)` 原子提交，JSON 字符串键、有限数值、最多 32 KiB。`load_state()` 返回字典或 None，`clear_state()` 显式清空。写和清空返回 None，格式错误抛 ValueError，存储失败抛 RuntimeError。同一安装版本选择恢复运行才读取上次状态，全新启动不继承。交易策略恢复时先核对实际交易记录及未决意图。

## 完整示例

TEST、ONE.LOCAL 和价格数量均为离线测试数据。生成正式策略前按以上步骤替换。每段独立保存。

### 一次性限价买入

```python
STRATEGY = {"name": "一次挂单", "kind": "一次性", "gateway": "TEST", "symbol": "ONE.LOCAL"}

def run(engine):
    engine.event(engine.buy(STRATEGY["symbol"], 10, 1))
```

### 两个合约的行情和定时状态

```python
from time import monotonic

STRATEGY = {"name": "行情观察", "kind": "组合", "gateway": "TEST", "symbols": ["ONE.LOCAL", "TWO.LOCAL"]}

def run(engine):
    lines = {s: [] for s in STRATEGY["symbols"]}
    due = monotonic()
    while not engine.stopping.is_set():
        tick = engine.wait_quote(1)
        if tick:
            values = lines[tick.vt_symbol]
            values.append(tick.last_price)
            del values[:-60]
        if monotonic() >= due:
            rows = [[s, status] for s, status in engine.market_state().items()]
            engine.ui(stage="观察", message="每秒刷新", table=[["合约", "行情"], rows],
                      series=[[s, v] for s, v in lines.items() if v])
            due = monotonic() + 1
```

### 达到条件后只尝试一次

```python
STRATEGY = {"name": "条件买入", "gateway": "TEST", "symbol": "ONE.LOCAL"}

def run(engine):
    if engine.load_state():
        engine.event("上次已触发，核对交易记录后再决定是否全新启动")
        return
    engine.ui(stage="等待", message="最新价不高于 10 时限价买入")
    for tick in engine.quotes():
        if tick.last_price <= 10:
            engine.save_state({"trigger": tick.last_price})
            oid = engine.buy(tick.vt_symbol, 10, 1)
            engine.save_state({"vt_orderid": oid})
            engine.event(oid)
            return
```
