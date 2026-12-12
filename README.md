# Strategy Server

[STRATEGY_API.md · AI 单文件策略编写契约](STRATEGY_API.md) · [Phase 6A 常驻身份与隔离审批验收](PHASE6A.md) · [Phase 5B 上线与验收](PHASE5B.md)

纯行情驱动使用 `engine.quotes()`。需要休市唤醒、定期检查或按时退出时，使用 `engine.wait_quote(timeout=1.0)`，参见 [混合驱动示例](STRATEGY_API.md#wait-quote)。

在目标区域点击「新建策略」，通过「区域能力」核对网关与合约，粘贴带 STRATEGY 的 Python 3.13 源码。保存后保持停止，手动启动才运行。停止后可编辑源码。交易声明在详情页按次审核，生产执行已开启，授权后可真实报撤。见[交易声明和授权流程](STRATEGY_API.md#approval)。CLI 方式见下文。

个人策略管理 · 已验收的 [UI 基线](https://github.com/dsoyet/strategy-server/tree/ui-v1) 与 [Phase 2 隔离实验](PHASE2.md)。[架构调查](RESEARCH.md) · [界面规范](AGENTS.md) · [模拟声明](web/scenarios.js)

## [Phase 5A 多合约与策略级授权](PHASE5A.md)

策略级授权与交易执行仅在隔离环境验证。

## Phase 4B 自定义只读策略

[安装、更新、移除及验收记录](PHASE4B.md) · [价格监控](examples/price) · [买卖价差](examples/spread)

## Phase 4A 生产只读

[部署与验收记录](PHASE4A.md) · [独立生产入口](production/server.py) · [NixOS 运行模块](production/module.nix)。生产只运行受信只读策略。以下阶段仍使用本地隔离环境。

## Phase 3B 策略授权演练

[完整实验报告](PHASE3B.md) · [策略脚本](app/paper.py) · [权限声明](app/paper.json)

按下方说明准备依赖，相邻 Trading Server 需要包含 850be05。用以下命令启动本地独立模拟环境，浏览器将打开 8767 授权会话。

```powershell
../trading-server/.venv/Scripts/python.exe -B app/sandbox.py
```

点击「审核并启动」核对本次实例、源码和权限。授权后自动模拟成交、挂单和撤单。每个新运行实例独立审核。停止或撤权不会平仓或撤单。退出前先在页面停止策略，然后在启动器终端按 Ctrl+C。请勿转发启动链接。该实验只支持本机受信示例，不连接真实账户。

## Phase 3A 本地运行

[实验报告和复现方法](PHASE3A.md) · [本地运行界面](http://127.0.0.1:8766/)

在 Windows 的本仓库根目录执行。需要相邻 trading-server 及其 Python 3.13 锁定环境。以下命令只在本项目安装额外依赖，保持 Trading Server 环境不变。

```powershell
uv pip install --python 3.13 --target .venv/script --no-deps vnpy-scripttrader==1.2.0
uv pip install --python 3.13 --target .venv/api -r app/requirements.txt
../trading-server/.venv/Scripts/python.exe -B app/feed.py
```

另开终端，在项目根目录运行 Manager。

```powershell
../trading-server/.venv/Scripts/python.exe -B app/manager.py
```

访问 8766，点击「模拟价格跟踪」进入详情并启动。此时是真实的策略进程，报价来自独立模拟源。另有自然结束与故障演练。重启 Manager 不会停止策略。体验结束时先在页面逐一停止策略，再关闭两个终端。默认数据保存在被 Git 忽略的 runtime 目录。需要切换源码版本时给两个服务设置同一个绝对 STRATEGY_HOME，将数据放到版本目录外，保留旧目录和依赖直至旧策略结束。

## ui-v1 静态原型预览

在仓库根目录运行以下命令，打开 [交易策略](http://127.0.0.1:8765/)。已有 Python 3 时也可以直接用 python 替换 uv run --no-project --python 3.13 python。按 Ctrl+C 停止前台服务。

```powershell
uv run --no-project --python 3.13 python -m http.server 8765 --bind 127.0.0.1 --directory web
```

只提供 web 目录。无构建、CDN、后端、账户连接或真实行情。样例时间和曲线固定，手动操作用浏览器时间。修改只保留在本标签页 sessionStorage，关闭后从新标签页重新打开可重置。源码为只读示例片段，盈亏是模拟快照，未计手续费。没有后台计时、撮合或自动恢复。

## 体验路径

- 打开 ANT，比较当前价、动态退出线和执行阶段。展开参数，回车保存，停止后再次启动，检查新值和等待首个快照状态。模拟重启不生成新行情。
- 筛选组合，查看金银两腿。进入沪铜，停止后检查账户持仓、策略记录和未成交委托。归档后通过历史归档恢复，只回到停止状态。异常未消除时不提供启动。
- 在历史归档查看 NVDA 成交记录。系统状态将进程心跳和行情健康分开，点击异常可返回策略。

## 界面与数据约定

白底、浅灰画布、蓝色交互和价格线。正负数带符号，状态色配文字，退出线用虚线。桌面并排比较，720px 及以下改为单列，表格可横滑。首页只展示交易摘要，技术记录按需展开。

web/scenarios.js 是模拟传输层，web/app.js 按字段渲染。新增场景只增加数据，不写专属页面。第一版每条记录使用唯一的小写英文 id、name、kind、state、age，停止前必须有 risk 三元组（策略记录、账户持仓、活动委托），未知值应明确标为未知。归档保留 start/end、result，仅已结算场景声明 settled。支持以下声明：

| 字段 | 结构 |
| --- | --- |
| metrics | 最多三项 [标签, 已格式化值, 可选单位] |
| stage、message | 阶段和等待条件 |
| steps、completed | 阶段名数组、已完成数量。没有确定进度时省略 steps |
| series、window | [名称, 等间隔数值数组] 列表、起止文本。null 表示断点 |
| table | [表头数组, 行数组] |
| events | [时间, 行为] 列表，最近在前 |
| param | 单个 [名称, 正数]，待生效值另存 next |
| orders、fills | 委托（编号、方向、数量、价格、状态）与成交（时间、编号、数量、价格）行 |
| source、log | 示例源码与日志纯文本 |

## 验收

预览运行时使用本机 Chrome 和 Playwright。脚本在系统临时目录写入不同视口的截图，检查页面宽度、导航、参数、启停、持仓与委托、刷新、归档恢复和外部请求。

```powershell
uv run --no-project --python 3.13 --with playwright python tests/preview.py
```

Phase 1 与 Phase 2 已验收。8765 仅用于原型回归。8766 是 Phase 3A 独立运行入口，使用相同的界面组件。

使用 [自定义状态与追踪止损示例](STRATEGY_API.md#checkpoint) 保存实例快照。显式选择恢复运行，默认启动不继承旧值。运行 `python tests/checkpoint.py` 验证 SQLite 和恢复保护，Linux 同时验证隔离子进程。
