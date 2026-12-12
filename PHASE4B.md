# Phase 4B · 自定义只读策略

2026-12-13，生产入口 7164405。沿用 ui-v1。Web 只发现已安装的策略、查看、启停和归档。安装不会自动启动。

## 在笔记本上部署

在仓库根目录用 Python 3.13 运行，无第三方 CLI 依赖。已配置 uv 时可把 python 换成 uv run --no-project --python 3.13 python。

```sh
python strategy.py install ovh my_price examples/price
python strategy.py update ovh my_price examples/price
python strategy.py remove ovh my_price
```

目标可选 ovh 或 aliyun。使用笔记本现有 SSH 主机配置和管理员权限。实例名用小写字母开头，可含数字和下划线，最多 20 字符，避开 home、system 和 history。安装后打开目标区域的 /strategy/，从详情启动。更新与移除需要先停止本实例，不会连带停止其他实例。更新时替换同名策略的本地文件再运行 update。移除只撤下活动目录项，保留受控历史和日志。旧版回退可用原始两份文件重新 update。

## 编写策略

从 [价格监控](examples/price/program.py) 或 [买卖价差](examples/spread/program.py) 复制到本地忽略目录 strategies/ 下。只传输 program.py 和 manifest.json，合计序列化后不超过 128 KiB。示例不含个人交易数据，实际私人源码、账户数据和凭据不得进 Git。不要在脚本里嵌入凭据或打印账户详情。

- manifest.json 声明 name、gateway、symbol、permissions。网关必须匹配所选区域，标的使用完整 vt_symbol。示例为新加坡现货。上海按国内网关及其合约填写。权限只接受 market.read 或另加 account.read。源码与声明共同决定版本摘要。
- program.py 定义同步入口 run(engine)。由官方 ScriptTrader 线程调用适配器，向自定义程序传递受限的只读对象。engine.quotes() 迭代本实例声明标的的最新有效 Tick，engine.get_all_accounts() 读取已获许可的同网关本地 OMS 账户快照。engine.ui 使用 metrics、stage、message、series、window、steps、completed、table 等声明式字段。engine.event 写入实例事件。自定义循环应响应 engine.stopping。只用现有运行环境，未实现任意依赖安装。
- 当前是管理员审核并部署的可信 Python 模式。接口限制无法隔离恶意 Python 的全部行为。不得安装不可信程序。没有提供交易 API、授予实盘权限或修改现有 Trading Server 和 Trading MCP。

## 运行与验收

- 一次性平台迁移后，两地都使用 strategy-run@ 实例模板、独立动态用户、状态目录和日志。Web 经受限队列传递操作、实例名和安装标识。root 侧仅接受匹配当前版本的 start / stop。管理员命令与控制队列共用锁，源码安装不执行脚本。通过替换符号链接发布新版本，无需 NixOS 重建或 Manager 重启。
- 每次运行记录 systemd InvocationID、程序摘要、开始和结束时间及结果。原子快照绑定安装标识与运行标识，避免更新后显示旧数据。同名策略仅在重名时附加实例名。进程状态和日志可通过 systemctl status strategy-run@实例名 和 journalctl -u strategy-run@实例名 查询。
- 在新加坡实测价格监控与买一卖一价差，均获得真实 BTCUSDT 行情并续租。价格监控读取同网关真实账户快照，校验余额和可用字段为有限数，页面只显示读取状态。价差策略只声明行情权限。第三实例与前两个同时运行，运行中更新被拒绝。停机更新后由价格监控变为价差监控，两个版本均有独立运行记录。WebSocket 观察到列表 2→3→2，运行数最高 3。更新和移除期间系统代际、Manager 和其他运行进程未变。
- 初次运行发现 DynamicUser 的所有权映射阻止 Manager 读取展示快照。修复后在 Manager 挂载命名空间内，以其实际身份检查，两策略均显示运行中、有效指标和图表，数据库不可读、快照不可写。宿主私有父目录仍为 0700。另一个策略的状态在进程命名空间内不可见。
- 最终保留两个已停止示例，移除临时实例。释放回执为 shared 和 release_requested，随后只读查询确认 not_subscribed。上海只完成平台迁移，不安装境外示例。国内行情仍待交易时段补测。
- tests/instances.py、tests/readonly.py、tests/readonly_web.py、tests/preview.py、tests/baseline.py 通过。21 个 ui-v1 画面一致。无真实下单、改单、撤单或实盘授权。
