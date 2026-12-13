# STRATEGY_API · 单文件策略接口契约

版本 6A · Python 3.13。生成代码前先区分运行环境。

| 环境 | 可用能力 |
| --- | --- |
| 已上线 Web | 静态声明、单网关多合约、行情、可选网关账户快照、声明式 UI、自定义状态、事件、停止 |
| 已实现 | Web 可按区域目录静态保存交易声明，默认停止。保存与运行分离 |
| 已接入生产 | 现有会话内审核、限定本次运行的 Strategy v1 通道、撤权。授权后可按声明查询和核对 |
| 实盘执行已开启 | 两区五个网关。本人按次授权后可真实报撤，无逐笔确认。实际成交和撤单尚待本人验收 |
| 尚未支持 | 跨网关单实例、原子多腿单、修改委托、历史回放、任意依赖、脚本私有文件和任意数据库访问 |

## 给生成代码的 AI

优先调用目标区域现有 Trading MCP 的只读工具 `get_strategy_capabilities`。无参数或只给 `gateway` 时仅返回网关摘要，不列合约。按以下顺序取值。

- 先调用 `get_strategy_capabilities()`，在 `gateways` 中选择实际网关。读取该条的 `gateway`、`kind`、`account`、`state`、`execution_enabled`、`trading`、`permissions`、`order_types` 和 `sides`。把允许的 `order_types` 子集写入规则的 `types`，`sides` 按「方向:开平」完整匹配。权限是可申请范围，调用不授予任何交易权。
- 再调用 `get_strategy_capabilities(gateway=网关名, search=合约名称或代码)`。名称和 vt_symbol 支持不区分大小写的包含匹配，QMT 也可按完整证券代码解析。默认 limit=20，范围 1–200。需要续页时保持筛选条件不变，传入上页 next_cursor 作为 cursor。从 items 中确认唯一目标，原样使用该网关的 vt_symbol，要求 valid_strategy_symbol=true。多条匹配时不得擅自选第一条。
- `price_tick` 为价格步长，`quantity_step` 为数量步长，`minimum_quantity` 为能核实的最小报单量，数值为十进制字符串。null 表示无法核实，不得由最小量猜步长。QMT 和 CTP 的整数单位不保证符合交易所整手或最低数量限制。Binance 的 LOT_SIZE 适用于限价单，不能推断 MARKET_LOT_SIZE。未知规则须另行核实。
- 请求失败、目标网关列入 failures、账户未核实或网关未就绪时不生成实盘程序。要求 execution_enabled 和 trading 均为 true，state 为 READY，且声明只包含返回的权限。MCP 读取交易端快照，刚解析的合约可能要等 Web 目录刷新后才能保存。

没有 MCP 时使用 Web 区域目录。

1. 在目标区域使用本人登录的「新建策略 → 区域能力」或同源 GET /strategy/api/capabilities。返回 JSON。按目标网关读取 gateways[网关名]，顶层兼容字段只代表默认网关。每个实例只选同区域一个网关，所有标识和权限必须取自同一条记录。gateway 是声明值，symbols 为真实 vt_symbol 列表，accounts 为当前可见快照的 accountid 列表，state 是上游状态，at 为 Unix 秒，execution_enabled 是策略执行开关，order_types 是适配器能力，trading 和 permissions 反映本次快照的可用性。仅当 execution_enabled 和 trading 均为 true、state 为 READY、declaration 存在且目标合约在 symbols 内，才生成实盘委托逻辑。401 需登录，503 表示目录不可用。目录约三分钟刷新，超过十分钟拒绝。只代表当前接入范围，不保证实时可交易。两个区域分别查询。
2. 无法访问时请用户提供该区域返回的网关、目标合约和允许权限。无需密码、Cookie、证书或账户余额。不要猜测、拼接或照搬示例标识。找不到目标就说明缺少什么。账户快照 ID 不能推导交易账户。实验环境须另外取得测试服务实际返回的交易账户、网关能力、合约精度和本次批准范围。trading 为 false 或 order_types 为空时默认只生成只读程序。仅用户明确要求交易草稿或隔离测试时按下文处理。
3. 信息齐全时输出一个完整 Python 源文件，替换所有示例标识。无需附加 JSON、安装命令、HTML、JavaScript 或用户手动拼接的片段。优先最小权限。仅当用户明确要求交易时申请报撤权限。提示授权后可能真实成交。不要将 LAB 示例直接用作实盘策略。

## 文件和生命周期

源码 UTF-8，最大 128 KiB。必须在顶层用一次普通赋值声明字面量字典 STRATEGY。使用字符串、列表、字典、整数，不能使用函数调用、变量引用、展开或计算生成元数据。保存时静态解析并编译检查，不执行策略。声明生成内部 manifest.json。不要自行写入 version。

| 字段 | 约定 |
| --- | --- |
| name | 必填，去除两端空白后 1–40 字符 |
| gateway | 必填，精确匹配当前网关 |
| symbol 或 symbols | 二选一。单个字符串或非空、不重复的字符串列表。从该网关 symbols 原样选择，须匹配 `[A-Za-z0-9_-]+\.[A-Z0-9]+`。目录可能包含当前校验器不支持的标识，不得自行转写或改名 |
| permissions | 非重复字符串列表，必含 market.read。普通只读可再选 account.read 读取网关账户快照。交易声明另见下文 |
| stale_seconds | 可选，合约到正整数秒的映射，只能包含已声明合约，缺省为 3 |

入口为同步 def run(engine)，不需要 main 或主动连接。顶层仅放声明、导入、常量和函数。用 PARAMS 字典或常量定义参数，在 run 开头做业务范围检查。它们属于源码，不属于 STRATEGY，无自动参数面板。保存后默认停止，手动启动才生效。运行时版本不可变。停止后保存产生新的安装记录，源码和声明决定版本摘要。旧 CLI 安装方式保留。

Web 子进程运行 CPython 3.13 隔离模式。支持本文件使用的标准库子集，包括 collections.deque、math、statistics、datetime、decimal、time。不直接导入 vnpy、numpy、pandas 或第三方包。不访问网络、外部文件、环境凭据、子进程或线程。不要使用 print 记录事件。未显式保存的变量随运行结束消失。受信进程负责行情、状态和日志。结束时释放租约，正常 return 是自然退出，未捕获异常结束本次运行，停止不自动撤单或平仓。不得假设强制停止一定能执行 finally。

## 已上线接口

以下均为 engine 的同步方法。默认要求基础 market.read。只读运行调用 read、submit、cancel、operation 会得到 PermissionError。进程关闭或数据通道出错可能中断调用，不能靠捕获所有异常不断重试。

| 调用 | 返回值与边界 | 异常与权限 |
| --- | --- | --- |
| quotes() | 阻塞迭代器，首次迭代按声明订阅，每次给一个新鲜 tick，按 vt_symbol 分派。复用同一流，停止时结束。没有新报价不会执行循环体 | market.read。行情中断由运行时清缓存、重连和重取租约，等待期间无占位 tick |
| wait_quote(timeout=1.0) | 接受秒数 int 或 float，必须非负、有限且不超过 Python 平台等待上限，0 仅消费已就绪的报价。首次调用启动共享订阅，返回任一声明合约的新鲜 tick，超时或停止返回 None。默认 1 秒，停止用 stopping.is_set() 区分 | market.read。负值、布尔值、None、非数值、非有限或超出上限抛 ValueError。隔离进程传输和调度可能产生少量延迟 |
| get_tick(vt_symbol: str) | 最新有效 tick，未订阅成功、缺失、断线或过期返回 None。不触发新订阅 | market.read，未声明合约抛 PermissionError |
| market_state() | dict[str,str]。初始可为空，每腿 live、stale、offline 或 unavailable。按当前连接、租约及缓存时效判断，用前仍检查 get_tick | market.read，无额外业务异常 |
| get_all_accounts() | Web 返回对象元组，每项有 gateway_name、accountid、balance、available。首次行情同步前可为空，空不代表余额为零。无逐账户筛选或新鲜度保证 | 另需 account.read，否则 PermissionError。实验模式改用 read |
| stopping.is_set() | bool，是否正在停止。长计算应分段检查，及时 return | 基础权限，无额外业务异常 |
| ui(**fields) | None，局部合并显示字段，格式见下。旧值保留，显式传空列表清除 | 基础权限。非法字段、形状、非有限数、不可序列化内容或过长消息可能使本次运行失败 |
| event(text: str) | None，记录带时间事件并更新最近动态和运行日志，最多 512 字符。仅记录关键变化 | 基础权限，Web 非字符串或过长抛 PermissionError |

Web tick 为属性对象，含 vt_symbol、带时区 datetime、last_price、volume、open_interest、bid_price_1、ask_price_1、bid_volume_1、ask_volume_1。价格数量单位由上游合约决定。volume 不保证为单笔量。盘口用前检查正数及买一不高于卖一。有效性要求网关和合约匹配、最新价大于零、行情年龄大于等于零且小于该腿阈值。按时间戳去重和采样，不能假设收到每笔成交。组合必须同时检查每腿有效性和时间差。长时间无行情时，用 wait_quote 做定时检查。

quotes() 与 wait_quote() 共用一个消费位置、每合约一份租约和缓存。切换接口不会再次消费同一报价。首次调用 wait_quote 或首次迭代 quotes 会启动后台连接，建立连接、续租或重连的耗时不会延长等待期限。通过本地推送事件唤醒，超时不发起额外行情 RPC。每个合约最多保留一条待消费的最新有效报价。get_tick 读取缓存不消费事件。超时按单调时钟计算，行情时效仍按行情时间戳判断。

<a id="checkpoint"></a>

## 自定义状态

Web 只读及受信脚本均可用，只作用于当前实例，不增加交易权限。受信运行器在实例持久目录的 SQLite 中保存一份快照，记录实例、安装标识、源码版本、运行 ID 和保存时间。脚本不指定路径或目标实例。

| 调用 | 结果和错误 |
| --- | --- |
| `engine.save_state(state)` | 原子替换整份字典，SQLite 同步提交完成后返回 None。键均为字符串，值可递归使用字典、列表、字符串、有限数字、布尔值及 None。紧凑 JSON 按 UTF-8 计至多 32768 字节，非法值、元组、循环引用或超限抛 ValueError |
| `engine.load_state()` | 返回独立字典副本，无可见状态时返回 None。空字典是有效状态。读取或解码失败抛 RuntimeError |
| `engine.clear_state()` | 显式删除当前安装的快照，包括全新启动时隐藏的旧快照。已清除时可重复调用，成功返回 None |

写入或清除遇到数据库错误抛 RuntimeError，失败的事务保留上次提交。若提交后回执丢失，以下次实际读取为准。只在关键变化时保存，样本设上限。禁止保存凭据、授权或敏感账户信息。快照和事件、委托之间没有联合事务。

- 默认启动或「全新启动」从 None 开始，首次成功保存前仍保留原快照。显式「恢复运行」仅加载同一实例、同一次安装、同一源码版本的快照。更新、重新安装即使同名也需全新启动。应用升级或主机重启保留持久目录时可手动恢复。异常退出不自动重启。
- 建议保存 schema 并校验结构。状态不明时停止并核查，勿把读取失败当作首次运行。追踪价仅覆盖实际观测到的行情，停机期间可能遗漏高点。
- 恢复交易脚本时，每次重新授权，旧授权需失效。运行器先向交易服务核对持仓、活动委托、成交及历史未决意图。缺少读权限、服务不支持、无法核验、有活动委托或未决意图均阻止恢复。脚本须再次 read("positions")、read("orders")、read("trades")，按实际数量、归属和成交核实阶段，存在差异即停止。历史请求 ID 只作核对线索，禁止重放或据此认定成交。

## 声明式 UI

一次 ui 调用只传以下关键字。Web 单次 JSON 管道消息不超过 65536 字节，中文按转义后大小计算。用有界窗口，避免频繁写日志。

| 字段 | 结构及用途 |
| --- | --- |
| metrics | 列表，每行 [标签,值] 或 [标签,值,单位]。数值或短文本，缺失值明确写“待确认” |
| series | 每行 [曲线名,数值列表]。None 表示断点。多线共用纵轴，建议相同单位、长度和时间格。首页仅第一条 |
| window | 横轴文字列表，如起止时间。由程序维护采样窗口 |
| stage、message | 两个短字符串，分别显示当前阶段和下一次触发条件。写清阈值和等待原因 |
| steps、completed | 有序字符串列表及已完成步数，0 表示正在执行第一步。仅在已确认的事实发生时推进 |
| table | [列名列表,等宽行列表]，用于组合明细。None 清除 |
| 最近动态、运行日志 | 用 event 记录信号、委托状态变更和异常，界面保留最近十条。不得输出密钥或原始账户资料 |

## 完整示例 1 · 单品种价格监控与通用模板

所有代码块均为独立文件。LAB、A.LOCAL、B.LOCAL 和 FIXTURE 只存在于自动化测试替身。生成可粘贴代码时按区域能力替换只读示例中的标识。

```python
from collections import deque

STRATEGY = {"name": "价格监控", "gateway": "LAB", "symbol": "A.LOCAL",
            "permissions": ["market.read"], "stale_seconds": {"A.LOCAL": 4}}
PARAMS = {"samples": 60}

def run(engine):
    size = PARAMS["samples"]
    if not 2 <= size <= 120:
        raise ValueError("采样窗口无效")
    prices = deque(maxlen=size)
    times = deque(maxlen=size)
    for t in engine.quotes():
        prices.append(t.last_price)
        times.append(t.datetime.strftime("%H:%M:%S"))
        if len(prices) == 1:
            engine.event("收到首笔有效报价")
        engine.ui(stage="价格监控", message="等待下一笔有效行情",
                  metrics=[["最新价", t.last_price], ["窗口最高", max(prices)]],
                  series=[["价格", list(prices)]], window=[times[0], times[-1]])
```

## 完整示例 2 · 双品种价差和组合明细

```python
from collections import deque

STRATEGY = {"name": "配对价差", "gateway": "LAB", "symbols": ["A.LOCAL", "B.LOCAL"],
            "permissions": ["market.read"]}
PARAMS = {"skew": 1, "level": 2}

def run(engine):
    a, b = STRATEGY["symbols"]
    left, right = deque(maxlen=60), deque(maxlen=60)
    active = False
    for t in engine.quotes():
        x, y = engine.get_tick(a), engine.get_tick(b)
        if not x or not y or abs((x.datetime-y.datetime).total_seconds()) > PARAMS["skew"]:
            engine.ui(stage="等待同步", message="两腿报价需在一秒内", metrics=[], series=[], table=None)
            continue
        left.append(x.last_price)
        right.append(y.last_price)
        spread = left[-1] - right[-1]
        hit = spread >= PARAMS["level"]
        if hit and not active:
            engine.event("价差触发观察条件")
        active = hit
        engine.ui(stage="已触发" if hit else "等待价差",
                  message=f"观察 {a} − {b} ≥ {PARAMS['level']}",
                  metrics=[["价差", round(spread, 6)]],
                  series=[[a, list(left)], [b, list(right)]],
                  table=[["合约", "价格", "时间"], [
                      [q.vt_symbol, q.last_price, q.datetime.strftime("%H:%M:%S")]
                      for q in (x, y)]])
```

<a id="approval"></a>

## 交易声明和授权流程

1. 先查询区域能力。使用 MCP 网关摘要的 account、order_types、sides，或使用 Web 目录的 declaration。Web 的 declaration.account 是当时可核验的交易账户标识，区别于 accounts 快照列表。declaration.kind、types、sides 是声明可选范围。缺失、过期或网关未就绪时不生成交易声明。trading=false 时不要生成实盘程序。普通只读程序不填 account 和 rules。
2. 单文件 STRATEGY 增加 account、permissions 和按合约定义的 rules。仅申请使用的读取权限。允许撤销自身委托时须同时声明 cancel 和 submit。每笔数量和累计上限按合约声明，无统一额度。示例 9 展示完整结构。
3. 保存后在详情点「审核并运行」。运行器注册源码及本次公钥，最多等待 10 分钟。复用当前登录会话，核对源码、实例、依赖、账户、合约与风险范围，填写正整数分钟，点「授权并运行」。Trading Server 核验后脚本才执行。在详情可撤销授权。拒绝、过期、主动撤权、失联均停止相关操作，不自动撤单或平仓。
4. 每次全新启动、修改源码、恢复运行都需新授权。恢复时另需 position.read、order.read、trade.read，按自定义状态章节重新核实真实持仓、活动委托、成交和历史未决意图。未确认结果不得自动重发。
5. 生产执行开关独立于本次授权。关闭时 submit、cancel 将被服务端拒绝，禁止自动重试。新加坡覆盖 Binance Spot、Binance Portfolio 和 IBKR，上海覆盖 QMT 和 CTP。实际可用范围见该区域网关记录和下表。不得借用普通 RPC、MCP 或其他实例的权限。

## Strategy v1 API · 授权后实盘执行

Web 运行器提供隔离的 engine。声明额外包含 account 和可选 rules，保存时自动生成 manifest.json。仅当 Web 区域目录提供 declaration 时可按其 account、types、sides 和已有 symbols 静态保存交易脚本。声明不产生授权。受信服务另行审核运行 ID、公钥、实例、源码与依赖摘要、区域、账户、合约、权限、风险和失效时间。新运行须重新审核。

- read(table: str) → dict。每次只查询一张表，返回 items 列表和 state。accounts 要 account.read，positions 要 position.read，要求 live，可含 data_at。账户行可含 accountid、balance、available，持仓行可含 vt_symbol、direction、volume、frozen。orders 要 order.read，trades 要 trade.read，要求 initialized。委托行可含 vt_orderid、vt_symbol、type、status、direction、offset、price、volume、traded、datetime。成交行可含 vt_tradeid、vt_orderid、vt_symbol、direction、offset、price、volume、datetime。时间为 ISO 字符串或 None。不可假设成交记录覆盖全部历史。仅对已确认的网关、账户、品种解释数据。空列表、未初始化与查询失败分别处理。快照不可用抛 PermissionError，例如 SNAPSHOT_NOT_LIVE 或 TABLE_NOT_READY。
- submit(request_id, *, vt_symbol, direction, offset, order_type, volume, price=None, time_in_force=None, post_only=False, reduce_only=False) → 意图结果字典。需要 submit 和该合约的 rules。direction 为 LONG 或 SHORT，offset 与 order_type 见下表。volume 为原生单位，price 为每单位价格。数量、价格和风险边界用正十进制字符串，整数部分最多 16 位，小数最多 12 位，禁止指数，仍须满足合约步长。两个标志用布尔值。越权或参数拒绝通常抛 PermissionError，不能按已提交处理。
- cancel(request_id, vt_orderid) → 意图结果字典。需要 cancel，声明时也需 submit。新请求 ID 对应一次撤销意图，vt_orderid 必须直接取自本次运行已核实的活动委托。账户中可见不等于本策略所有。无法证明归属、已完成或重复冲突时抛 PermissionError。撤销返回不保证最终撤成。
- operation(request_id) → 本次运行原始请求的结果字典。需有效授权和该运行可核验的原意图，找不到时 PermissionError(NO_INTENT)。仅传最初的业务 ID，不传响应中的内部摘要 ID。查询不能创建新意图。

规则以 vt_symbol 为键。每个可提交合约必须给 types 列表、sides 列表（方向:开平）、max_volume（单笔）、max_total_volume（本次运行该合约累计提交量）和 limit_range（含两端的价格字符串对，仅市价填 None）。累计按提交量保守占用，不按净成交量计算，撤单不退回。方向与合约原生语义同时约束。只申请用到的权限。

| 网关适配器 | 订单和有效期 | 开平与标志 |
| --- | --- | --- |
| 国内 QMT | LIMIT，DAY | 买入 LONG:OPEN，卖出 SHORT:CLOSE，双标志 False，遵守可卖量、整手和价格规则 |
| 国内 CTP | LIMIT，DAY | OPEN、CLOSE、CLOSETODAY、CLOSEYESTERDAY，按交易所及持仓区分，双标志 False |
| Binance Spot | LIMIT，GTC | NONE，双标志 False |
| IBKR | LIMIT，DAY 或 GTC | NONE，双标志 False |
| Binance Portfolio | LIMIT，GTC 或 GTX。MARKET 时 price 和 time_in_force 均为 None | OPEN 或 CLOSE，reduce_only 仅 CLOSE 为 True，post_only 仅 GTX 为 True。市价无成交价保证 |

表为现有策略适配器上限，不能充当区域授权。所有授权调用在授权失效、账户变化或拒绝时可能抛 PermissionError，通信可能抛 OSError、TimeoutError 或 ValueError，不能把异常等同于未执行。

意图 ID 为运行内唯一、1–96 位字母数字、下划线或短横线。同 ID 同内容只查历史，冲突拒绝。结果含 state 和内部 request_id，可带 vt_orderid 等原生证据。PENDING、ACCEPTED 不表示成交。PARTIALLY_FILLED 通过 orders 的 traded 和 trades 的成交 ID 去重核对，未成交部分仍可能活动。FILLED、CANCELLED、REJECTED 为终态，撤单后也要核对已成交量。UNKNOWN、超时、断线和未知状态立即冻结相关动作，只允许查询原 ID 并对照原生记录。绝不换 ID 重发。行情连接自动恢复不代表交易状态恢复。重启后不自动重放，必须独立对账。

## 完整示例 3 · 分批建仓（隔离）

下列三个交易脚本显式要求测试宿主标记 fixture，正式引擎没有该标记。测试价格和数量仅为合成路径，不能作为真实交易参数。测试宿主提供模拟回报，不提交真实订单。

```python
STRATEGY = {"name": "分批建仓实验", "gateway": "LAB", "account": "FIXTURE", "symbol": "A.LOCAL",
            "permissions": ["market.read", "submit"],
            "rules": {"A.LOCAL": {"types": ["LIMIT"], "sides": ["LONG:OPEN"],
                      "max_volume": "100", "max_total_volume": "200", "limit_range": ["8", "10"]}}}

def run(engine):
    if getattr(engine, "fixture", False) is not True:
        raise RuntimeError("仅限测试替身")
    levels = [10, 9]
    done = 0
    pending = None
    for t in engine.quotes():
        if pending:
            state = engine.operation(pending)["state"]
            if state == "FILLED":
                done += 1
                pending = None
            elif state not in ("PENDING", "ACCEPTED", "PARTIALLY_FILLED"):
                engine.event("停止并核对 " + state)
                return
        engine.ui(stage="分批建仓实验", steps=["第一批", "第二批"], completed=done,
                  message="全部成交" if done == 2 else "等待成交" if pending else f"等待价格 ≤ {levels[done]}")
        if done == 2:
            return
        if not pending and t.last_price <= levels[done]:
            pending = f"entry-{done}"
            result = engine.submit(pending, vt_symbol=t.vt_symbol, direction="LONG", offset="OPEN",
                                   order_type="LIMIT", volume="100", price=str(levels[done]), time_in_force="DAY")
            engine.event(pending + " " + result["state"])
            if result["state"] in ("UNKNOWN", "REJECTED", "CANCELLED"):
                return
```

## 完整示例 4 · 分批止盈与追踪退出（隔离）

仅测试替身预置的单一多头。第一批确认成交后更新高点，回撤达到条件才提交第二批。实验用限价不保证成交。

```python
STRATEGY = {"name": "追踪退出实验", "gateway": "LAB", "account": "FIXTURE", "symbol": "A.LOCAL",
            "permissions": ["market.read", "position.read", "submit"],
            "rules": {"A.LOCAL": {"types": ["LIMIT"], "sides": ["SHORT:CLOSE"],
                      "max_volume": "100", "max_total_volume": "200", "limit_range": ["8", "20"]}}}

def run(engine):
    if getattr(engine, "fixture", False) is not True:
        raise RuntimeError("仅限测试替身")
    done, high, pending = 0, 0, None
    for t in engine.quotes():
        if pending:
            state = engine.operation(pending)["state"]
            if state in ("PARTIALLY_FILLED", "ACCEPTED", "PENDING"):
                continue
            if state != "FILLED":
                engine.event("核对退出结果 " + state)
                return
            done += 1
            pending = None
            if done == 2:
                engine.event("两批已成交")
                return
        high = max(high, t.last_price)
        trigger = 12 if not done else high * 0.95
        engine.ui(stage="退出实验", metrics=[["高点", high], ["触发价", round(trigger, 3)]],
                  message="等待达到目标" if not done else "等待高点回撤 5%")
        if (not done and t.last_price < trigger) or (done and t.last_price > trigger):
            continue
        rows = engine.read("positions")["items"]
        if len(rows) != 1 or rows[0]["vt_symbol"] != t.vt_symbol or rows[0]["direction"] != "LONG":
            return
        if rows[0]["volume"] - rows[0]["frozen"] < 100 or not 8 <= t.bid_price_1 <= 20:
            return
        pending = f"exit-{done}"
        res = engine.submit(pending, vt_symbol=t.vt_symbol, direction="SHORT", offset="CLOSE",
                            order_type="LIMIT", volume="100", price=f"{t.bid_price_1:.2f}", time_in_force="DAY")
        engine.event(pending + " " + res["state"])
        if res["state"] in ("UNKNOWN", "CANCELLED", "REJECTED"):
            return
```

## 完整示例 5 · 两腿组合交易（隔离）

模拟买入两个品种。先确认首腿成交，再检查第二腿。任何结果不确定或第二腿不满足条件即停止，保留并报告单腿敞口，不自动补单。

```python
STRATEGY = {"name": "两腿实验", "gateway": "LAB", "account": "FIXTURE", "symbols": ["A.LOCAL", "B.LOCAL"],
            "permissions": ["market.read", "submit"],
            "rules": {"A.LOCAL": {"types": ["LIMIT"], "sides": ["LONG:OPEN"],
                       "max_volume": "100", "max_total_volume": "100", "limit_range": ["8", "12"]},
                      "B.LOCAL": {"types": ["LIMIT"], "sides": ["LONG:OPEN"],
                       "max_volume": "100", "max_total_volume": "100", "limit_range": ["8", "12"]}}}

def run(engine):
    if getattr(engine, "fixture", False) is not True:
        raise RuntimeError("仅限测试替身")
    symbols = STRATEGY["symbols"]
    leg, pending = 0, None
    for t in engine.quotes():
        if pending:
            state = engine.operation(pending)["state"]
            if state in ("PENDING", "ACCEPTED", "PARTIALLY_FILLED"):
                engine.ui(stage="核对成交", message=pending + " " + state)
                continue
            if state != "FILLED":
                engine.event("停止并核对两腿敞口 " + state)
                return
            leg += 1
            pending = None
            if leg == 2:
                engine.event("组合两腿已成交")
                return
        a, b = [engine.get_tick(s) for s in symbols]
        if not a or not b or abs((a.datetime-b.datetime).total_seconds()) > 1 or not all(
                8 <= q.ask_price_1 <= 12 for q in (a, b)):
            if leg:
                engine.event("首腿已成交，第二腿条件失效")
                return
            continue
        pending = f"leg-{leg}"
        result = engine.submit(pending, vt_symbol=symbols[leg], direction="LONG", offset="OPEN",
                               order_type="LIMIT", volume="100", price=f"{(a,b)[leg].ask_price_1:.2f}",
                               time_in_force="DAY")
        engine.event(pending + " " + result["state"])
        if result["state"] in ("UNKNOWN", "CANCELLED", "REJECTED"):
            engine.event("停止并核对两腿敞口")
            return
```

## 完整示例 6 · 长期趋势跟踪（Web 只读）

按 UTC 日聚合已观察到的最后一笔有效价格。进入新的一天才纳入前一日样本。按有报价的日期计数，不代表交易所日线，不补历史。重启需要重新预热。

```python
from collections import deque
from datetime import timezone
from statistics import fmean

STRATEGY = {"name": "长期趋势观察", "gateway": "LAB", "symbol": "A.LOCAL",
            "permissions": ["market.read"]}
PARAMS = {"fast": 20, "slow": 60}

def run(engine):
    fast, slow = PARAMS["fast"], PARAMS["slow"]
    if not 1 <= fast < slow <= 250:
        raise ValueError("均线窗口无效")
    closes = deque(maxlen=slow)
    short_line, long_line = deque(maxlen=60), deque(maxlen=60)
    day = last = trend = None
    for t in engine.quotes():
        today = t.datetime.astimezone(timezone.utc).date()
        if day == today:
            last = t.last_price
            continue
        if day is not None:
            closes.append(last)
        day, last = today, t.last_price
        if len(closes) < slow:
            engine.ui(stage="预热", message=f"还需 {slow-len(closes)} 个完整观察日",
                      metrics=[["样本日", len(closes)]])
            continue
        short_line.append(round(fmean(list(closes)[-fast:]), 6))
        long_line.append(round(fmean(closes), 6))
        signal = "短均线上方" if short_line[-1] > long_line[-1] else "短均线未高于长均线"
        if signal != trend:
            engine.event(signal)
            trend = signal
        engine.ui(stage="只读趋势", message=signal + "，等待下一观察日",
                  series=[["短均线", list(short_line)], ["长均线", list(long_line)]],
                  metrics=[["短均线", short_line[-1]], ["长均线", long_line[-1]]])
```

<a id="wait-quote"></a>

## 完整示例 7 · 行情与时间混合驱动（Web 只读）

报价到达时更新窗口，按单调时钟每秒刷新面板，运行 3 秒后自然退出。无行情也会刷新，持续有行情也不会把截止时间向后推。只需要观察价格时可删除账户查询和 account.read 声明。

```python
from collections import deque
from time import monotonic

STRATEGY = {"name": "限时行情观察", "gateway": "LAB", "symbol": "A.LOCAL",
            "permissions": ["market.read", "account.read"]}
PARAMS = {"period": 1.0, "duration": 3.0}

def run(engine):
    period, duration = PARAMS["period"], PARAMS["duration"]
    if not (0 < period <= duration):
        raise ValueError("请检查刷新间隔与运行期限")
    symbol = STRATEGY["symbol"]
    values = deque(maxlen=60)
    start = monotonic()
    finish, due = start + duration, start + period
    while not engine.stopping.is_set():
        timeout = max(0.0, min(due, finish) - monotonic())
        tick = engine.wait_quote(timeout=timeout)
        if engine.stopping.is_set():
            return
        now = monotonic()
        if tick is not None:
            values.append(tick.last_price)
        if now >= due or now >= finish:
            current = engine.get_tick(symbol)
            state = engine.market_state().get(symbol, "offline")
            accounts = engine.get_all_accounts()
            engine.ui(stage="到期" if now >= finish else "定时检查",
                      message=f"{symbol} · {state} · 剩余 {max(0, finish-now):.1f} 秒",
                      metrics=[["最新价", current.last_price if current else "暂无有效报价"],
                               ["账户快照", "可见" if accounts else "待确认"]],
                      series=[["已采样价格", list(values)]] if values else [])
            due += (int((now - due) // period) + 1) * period
        if now >= finish:
            engine.event("观察期结束")
            return
```

### 时间与交易状态

- 超时表示本次没有取得新报价，不代表断线、撤单、成交或行情一定过期。检查 market_state 与 get_tick。不要将缓存重复计作新报价。
- 定时逻辑放在每次返回后，不能仅写在 tick 为 None 的分支。按最早任务截止时间计算等待上限。每次只执行一次已到期任务，跳过错过的刷新周期。耗时调用本身不会被 wait_quote 抢占。停止时先退出，避免触发新的业务动作。
- 运行时长、订单等待、组合腿等待使用 monotonic。指定时刻和临近收盘限制需使用用户核实的交易日历及带时区时刻，定期重新比较当前时间，每次建仓前再次检查。不能通过无行情推断休市。
- 在已授权且有相应读权限时，可在到期分支调用 read 查询持仓和委托，按各腿的原请求 ID 调用 operation。超时不自动补单、撤单或反向交易。部分成交或未知结果先冻结关联动作并核对敞口。Web 无上述交易权限。

## 完整示例 8 · 追踪止损状态持久化（Web 只读）

将 LAB 与 A.LOCAL 换成区域能力中查询到的网关和合约。示例按观察高点回撤 5% 提示一次，触发后锁定阶段，绝不下单。恢复后沿用高点及触发记录，全新启动重新观察。

```python
import math

STRATEGY = {"name": "追踪止损观察", "gateway": "LAB", "symbol": "A.LOCAL",
            "permissions": ["market.read"]}

def run(engine):
    state = engine.load_state()
    if state is None:
        state = {"schema": 1, "peak": 0, "phase": "追踪"}
    elif (state.get("schema") != 1 or state.get("phase") not in ("追踪", "已触发")
          or type(state.get("peak")) not in (float, int) or state["peak"] <= 0):
        raise RuntimeError("请核查快照")
    prices = []
    for tick in engine.quotes():
        price = tick.last_price
        if not math.isfinite(price) or price <= 0:
            continue
        prices = (prices + [price])[-60:]
        if state["phase"] == "追踪":
            if price > state["peak"]:
                state["peak"] = price
                engine.save_state(state)
            elif price <= state["peak"] * 0.95:
                state["phase"] = "已触发"
                engine.save_state(state)
                engine.event("触及追踪止损线，仅提示")
        engine.ui(stage=state["phase"], message="只读观察，不执行委托",
                  metrics=[["高点", state["peak"]], ["止损线", round(state["peak"] * 0.95, 4)]],
                  series=[["最新价", prices]])
```

## 完整示例 9 · 隔离限价委托和自有撤单

仅配套 LAB 模拟账户，使用合成行情和测试回报。一次性示例在收到部分成交回报后申请撤销剩余量，再次核对状态。异常时停止并保留核对线索。禁止改成实盘配置。

```python
STRATEGY = {"name": "隔离限价实验", "gateway": "LAB", "account": "FIXTURE",
            "symbol": "A.LOCAL",
            "permissions": ["market.read", "position.read", "order.read", "trade.read", "submit", "cancel"],
            "rules": {"A.LOCAL": {"types": ["LIMIT"], "sides": ["LONG:OPEN"],
                      "max_volume": "100", "max_total_volume": "100", "limit_range": ["9", "10"]}}}

def run(engine):
    if STRATEGY["gateway"] != "LAB" or STRATEGY["account"] != "FIXTURE":
        raise RuntimeError("仅供隔离验证")
    for table in ("positions", "orders", "trades"):
        if engine.read(table)["items"]:
            engine.event("存在历史记录，请人工核实")
            return
    if engine.load_state() is not None:
        engine.event("已记录请求，不重放")
        return
    tick = engine.wait_quote(1)
    if not tick or tick.last_price != 10 or engine.stopping.is_set():
        return
    engine.save_state({"pending": "entry"})
    result = engine.submit("entry", vt_symbol="A.LOCAL", direction="LONG", offset="OPEN",
                           order_type="LIMIT", volume="100", price="10", time_in_force="DAY")
    if result["state"] != "ACCEPTED":
        engine.event("停止并核对 " + result["state"])
        return
    report = engine.operation("entry")
    if report["state"] == "PARTIALLY_FILLED" and not engine.stopping.is_set():
        engine.save_state({"pending": "exit", "original": "entry"})
        reply = engine.cancel("exit", result["vt_orderid"])
        engine.event("撤销回报 " + reply["state"])
        if reply["state"] != "CANCELLED":
            return
        report = engine.operation("entry")
    engine.event("原委托状态 " + report["state"])
    engine.ui(stage="核对成交", message="按成交记录核对剩余持仓",
              metrics=[["成交记录数", len(engine.read("trades")["items"])]])
```

## 维护约定

本文件是面向 AI 和策略作者的正式契约。变更声明、权限、可见字段、订阅时效、运行依赖或交易语义时，同一提交更新本文及 tests/strategy_api.py。每个 Python 围栏必须是完整程序，加入可执行断言。测试仅使用合成输入，不读取生产配置。
