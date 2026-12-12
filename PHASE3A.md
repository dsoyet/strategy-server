# Phase 3A · 本地只读运行实验

2026-12-12，Windows 及本机 smolvm Debian 13 隔离来宾，Python 3.13。运行版本 3A.1。使用相邻 Trading Server 207ef88、vn.py 4.5.0、vnpy-rpcservice 1.1.0、vnpy-scripttrader 1.2.0。仅连接回环模拟源。没有访问真实账户、生产环境或交易入口。

## 结论

FastAPI 和 WebSocket 驱动已验收的 ui-v1 页面。三个内置场景共用一个只读 ScriptTrader 脚本，分别持续观察、按笔数自然结束、按笔数注入异常。没有添加页面、弹窗或用户配置步骤。当前只接受内置模拟程序，不提供代码上传、任意命令、远程连接配置或报撤单接口。

| 验收项 | 实验与结果 |
| --- | --- |
| 浏览器与 Manager | Windows Chrome 连接 8766，点击启动后收到图表、日志和续期记录。强杀 Manager，页面显示连接中断，操作暂不可用。重新启动后 WebSocket 自动恢复，原运行 ID 保持不变，计数增加。 |
| UI 基线 | 同一 Chrome 下对照 ui-v1 的固定场景，1440、390、320 像素各 7 对全页截图全部相同。静态原型交互回归通过。独立运行页另测真实模拟数据、归档、恢复、参数生效及 390 像素系统页宽度。截图比对不包含变化的实时报价。 |
| 进程隔离 | Debian 来宾通过 systemd-run 创建独立单元，实际执行 systemctl restart Manager。末轮策略 MainPID 474，ExecMainStartTimestampMonotonic 557576901，重启、升级及行情重连前后两项均一致。每次实验的 PID 和时间戳会变化。 |
| 升级 | 在两个独立目录复制代码并分别标记 lab-v1、lab-v2。完全停止旧 Manager 4 秒，直接读取 SQLite，采样从 7 增至 11。启动新 Manager 后旧策略保留 lab-v1，新策略使用 lab-v2。实测为相同数据库结构的版本目录切换，未验证破坏性数据库迁移或 NixOS 系统切换。 |
| 行情与断线 | 模拟源每秒推送，暂停超过 3 秒后进入行情过期。恢复后继续计数。实际停止模拟 Trading Server 并重新启动，客户端显示断连，重新探测、加载快照并取得租约，计数继续增长至 13。 |
| 资源与生命周期 | 持续观察、采样和故障演练并行。自然结束、抛错留痕、协作停止、SIGKILL 后核对为中断均通过。再次重启 Manager 未重放。末轮新模拟源计数为剩余租约 0、累计上游订阅 2、报单 0、撤单 0。另复跑 Phase 2 的共享、去重、租约过期与多网关回归。 |
| 状态与历史 | 脚本从独立运行目录加载唯一模块名，源码与留存内容一致，运行事件与日志可回读。采样笔数改为 3 后准确采集 3 笔并结束。归档可恢复到停止状态，后续运行不覆盖先前运行。 |
| 负向检查 | 已运行时重复启动、运行中归档、未定义操作均返回 409，未知实例 404，缺少同源请求标记的停止请求 403。数据库对同一策略的未结束记录另有唯一约束。 |

## 实现与边界

- app/feed.py 使用独立的 Trading Server Runtime，固定 MockGateway、allow_trading=false 和动态回环端口。只在存在上游订阅时推送模拟行情。模拟网关的退订回调用于验证服务端租约逻辑，不代表真实交易所行为。
- app/manager.py 只监听本机，HTTP 操作校验 Host、Origin 和自定义请求头。WebSocket 观察 SQLite，每 0.5 秒比较一次视图，变更时推送。行情不通过 HTTP 轮询。浏览器断开不结束策略。未实现生产身份认证，禁止公开代理或开放端口。
- app/processes.py 在 Linux 使用独立 transient service，Restart=no，无 Manager 生命周期依赖。普通用户使用 user manager，隔离来宾实测为系统级单元。Windows 使用独立子进程。核对运行 ID、PID、进程创建时间、命令行、单元主 PID 及状态。停止先写入协作请求，超时后限于该实例终止。未验证 Windows 注销、系统重启、长期无人值守或用户级 systemd 登录生命周期。
- app/worker.py 在导入 vn.py 前准备独立目录。每次运行使用单独的 MainEngine、EventEngine 和 ScriptTraderApp。复用 trading_server.client.add_remote。租约 TTL 在模拟源设为 8 秒，按返回有效期的一半先取得新租约再释放旧租约，退出时释放，结果不确定时由服务端过期回收。队列接收 Tick 通知并从本地 OMS 取最新值。仅接受指定来源、时间可判定、未过期且时间递增的正价。数据为最新价采样，不保证高频逐笔无损。断网检测和停止延迟受官方 RPC 超时影响。
- app/observer.py 使用 ui.metric、step、chart、message、event 和 publish 声明内容，另支持 table 和 log。每次发布完整视图，曲线保留最近 60 次采样。页面按需显示最近 12 条事件和 50 条日志。SQLite 持久化运行参数、版本、源码、最新快照、进程证据、事件、日志与归档状态，不逐笔保存历史行情。仅管理观察脚本，账户仓位显示未查询，不推算策略盈亏。
- 应用版本切换需使用独立版本目录、相同外部数据路径并保留旧依赖。当前假设同一受信本机用户管理程序和 SQLite。进程隔离用于生命周期管理，不是执行不受信 Python 的安全沙箱。

## 复现

按 [README](README.md) 安装依赖。Windows 浏览器实验需要本机 Chrome 和空闲的 8766，脚本会自行创建并清理临时环境。原型回归需要 8765 静态预览。如使用新工作区，需获取 ui-v1 标签。

```powershell
uv run --no-project --python 3.13 --with playwright python tests/integration/browser_lab.py
uv run --no-project --python 3.13 --with playwright python tests/baseline.py
uv run --no-project --python 3.13 --with playwright python tests/preview.py
uv run --no-project --python 3.13 --with playwright python tests/phase2.py
```

Linux 测试仅在专用的一次性来宾中运行，需要 systemd 作为当前 PID 命名空间的 PID 1、dbus、Python 3.13 与上述依赖。只读挂载 app、web、tests/integration 和 Trading Server 的 src 到 /src/app、/src/web、/src/tests、/trade。使用安装了运行依赖的解释器，或将依赖放在 /opt/lib。本次为无 GUI 环境，安装三项 vn.py 包时使用 --no-deps，单独装入 numpy、pandas、pyzmq、ta-lib、tzlocal、loguru、requests、filelock、httpx、cryptography 及 app/requirements.txt。smolvm 默认使用自带 init，本次在来宾内部通过 unshare 启动独立 systemd，再用 nsenter 进入。来宾的内核模块加载和 sysctl 单元失败，实验所用服务均能正常运行。

```sh
PYTHONPATH=/opt/lib:/trade timeout 210 python3 -B /src/tests/systemd_lab.py
```

## 授权决策

本阶段不授予任何实盘权限。按用户新决定，Phase 2 报告中的逐笔确认约束继续适用于 Trading MCP。Strategy Server 未来使用独立的策略级授权，在用户明确许可的范围内支持无人值守运行。Phase 3B 再设计实例、代码版本、账户、权限范围和撤销条件的绑定及执行核验。不能借用 MCP 身份、修改 MCP 的逐笔机制或全局放开普通 RPC。当前的启动、参数保存和归档恢复均没有交易授权含义。
