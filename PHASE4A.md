# Phase 4A · 生产只读验收

2026-12-13，北京时间。用户已验收 Phase 3B 模拟结果。此次授权限于部署、真实行情和只读 RPC。无真实报单、改单、撤单，无实盘授权。Trading MCP 与 Trading Server 的交易策略均未修改。

## 运行版本

笔记本从本仓库 Git 归档生成两个版本，分别向 Aliyun 和 OVH 传输。首次 6a46eac，第二次 9893442ea1fc976c9f0cc7cd62f6e724cab0f207。两区分别固定版本。基础设施仓库 dsoyet/nix 使用 e7a6f78 记录声明、迁移脚本、版本及部署步骤。实际激活使用各机精确复现旧系统路径的基础配置加本项目模块，避免同时升级其他交易服务。上海保留 Caddy 和 Authelia 已存在的局部覆盖。未创建域名或修改 DNS。

| 验收项 | 上海 | 新加坡 |
| --- | --- | --- |
| NixOS 系统代际 | 20 → 21 → 22 | 29 → 30 → 31 |
| 用户双因素登录 | 成功 | 首次回调超时，重新登录成功 |
| 真实 RPC | QMT 就绪，CTP 探测时断开 | Binance 现货就绪 |
| 实时报价 | 周末未取得新报价，按过期处理 | 两个进程均取得有效报价，滚动缓存最多 60 个采样点 |
| 并发进程 | 2 | 2 |
| 释放后只读复查 | not_subscribed | not_subscribed |

## 证据与边界

1. 两地原域名下 /strategy 重定向 308，/strategy/ 未登录 303，状态 API 未登录 401，WebSocket 未登录 403。用户在真实浏览器完成两地认证。服务端分别记录 login、home、api、ws，登录后页面加载同路径资源，建立 WSS。首次跨区回调出现 ReadTimeout，独立连通检查恢复后重试登录通过。第二版延长换码等待并仅重试公钥 GET，网络故障提示重新登录。未重放一次性授权码。未再次人为制造认证服务故障。
2. 每区两个不同系统身份运行同标的只读采样。使用 vn.py ScriptTrader、RoutedRpcGateway、独立 OMS、行情租约、半周期续期。只消费有时区、网关一致、价格有效且时间戳递增的三秒内报价。每 250 ms 检查最新值，计数为采样数。过期清除界面报价。上海 510300.SSE 完成订阅与续期，开市后还需验证有效新报价。新加坡 BTCUSDT 现货缓存达 60，独立检查时旧进程累计 404 笔，新进程累计 53 笔。
3. 仅临时移除每地 strategy-a 的网络白名单，默认拒绝所有 IP。RPC 超时后恢复原白名单，两者均重新同步快照、恢复租约。strategy-b 持续运行。未停止或重启共享 Trading Server，未中断其他客户端。
4. 两地分别限制 Manager 只能访问回环地址并重启。原用户会话在约四秒后重新建立 WS，未重新登录。策略始终只允许各自 RPC 主机。主机定时任务在部署 SSH 退出后自行核验，两地共四进程心跳年龄均小于一秒，RPC 和续期正常。验证范围为服务级网络隔离和无部署连接运行，未关机、物理断网或切断整机跨区网络。浏览器可继续连接。新登录仍需要认证服务。
5. 第二次实际 switch-to-configuration switch 只重启 Manager，两个变动的 worker 单元均显示 NOT restarting。四个 PID 和 InvocationID 前后不变，原进程继续使用 6a46eac。通过与 Web 相同的本地控制队列主动停止 B 后再启动，B 加载 9893442，A 保持旧版本。最后依次停止 A、B，释放回执为 shared 和 release_requested。随后查询两个 Trading Server 均无该标的订阅请求。临时脚本与记录移入各机仅 root 可访问的验收目录。当前无策略，Web 和启停监听正常。未执行整机重启。
6. 两地对不存在的 submit、modify、cancel、grant Web 操作发送无参数负例，全部 403。未构造交易参数或向交易 RPC 发送写操作。本地隔离 tests/readonly.py 覆盖登录状态单次消费、静态资源、空列表、已登录越权、跨域拒绝、WS 过期关闭。tests/preview.py 和 tests/readonly_web.py 在 Chrome 1440、390、320 宽度通过，tests/baseline.py 的 21 个 ui-v1 模拟画面逐像素一致。正式环境不提供 scenarios.js，模拟与只读沿用同一布局。
7. Windows 打包保留了过宽的 Unix 写权限。发现后移除了全部发布目录和依赖的组及其他用户写权限，以本地包为准逐文件比较路径与 SHA256。两地各三份完全一致，无额外文件。三个服务身份分别验证关键文件不可写。重新启动 Web 后已有浏览器会话恢复。后续发布加入权限与内容校验。
8. 本地隔离 Nix builder 执行 nix flake check 和两个 config.system.build.toplevel 的 nix build。锁定的私有输入使用已核对 NAR 的同内容本地路径。首次离线缺少构建依赖，补充官方二进制缓存后复核。实际部署采用本机已有基础配置，未激活主分支其他服务的差异。

## 身份与凭据

- 每区独立 OIDC public client，Authorization Code、PKCE S256、单次 state、nonce、固定回调、RS256、issuer 与 audience 核验。沿用认证中心仅本人双因素策略。只申请 openid 和 profile。无客户端密钥，浏览器不保存 ID Token。随机不透明 Cookie 限定当前主机和 /strategy/，Secure、HttpOnly、SameSite=Lax。本地 SQLite 保存会话值摘要，八小时过期。认证站点不可达时已有会话可用，中心撤销不会立即清除本地会话，紧急情况需两地分别作废。
- Manager 使用独立用户和私有状态目录，无策略上传、动态执行、通用命令或交易路由。仅可对明确配置的两个固定槽位发出启停信号。root 服务只识别四个固定文件名，不解析文件内容。策略脚本由管理员独立安装，不能由 Web 写入。两进程用户互异，systemd 限制文件系统和网络，屏蔽另一实例状态目录。行情状态用原子快照，事件用本地 SQLite，日志由 journald 管理。账户与委托未做界面统计，明确显示未查询。
- 仅允许经过审核的可信 Python 脚本。系统用户及 IP 过滤无法约束恶意 Python 自行构造 RPC，IP 限制也不等于方法授权。保留服务端原有交易限制，禁用本入口的发单及撤单，禁止加载 PaperDesk、MCP 凭据或任何交易签名材料。未授权不可信代码执行。将来开放实盘前，独立交易入口须在服务端核验进程身份、实例、源码与依赖摘要、账户、范围和撤销状态。短期凭证应由受信启动方经独立系统身份及 systemd credentials 交付，不进入 Web、源码、环境变量或日志。
- 升级保留两个版本的系统 GC root、对应发布目录及依赖。正在运行的进程完成后才能考虑回收。长期任务也不在崩溃或主机重启后自动重放。

## 复现

从仓库根目录运行 production/bundle.ps1，指定完整 Git 提交。相邻 trade 仓库需位于 trading-server，客户端固定 850be05。Linux x86_64 CPython 3.13 依赖用 uv pip install --target 空目录 --python 3.13 --python-platform x86_64-manylinux_2_36 --link-mode copy --no-deps -r production/linux.lock 准备。依赖变更时重新校验并使用新目录。主机参数和发布操作见基础设施仓库 docs/strategy.md。只读槽位需要单独安装 root 管理的 watch.py 和 symbol，使用运行地区网关对应的 vt_symbol，未配置时显示空列表。验收脚本位于 production/watch.py，不会自动安装到策略目录。

本地仍可使用 web 根路径预览。测试使用 Python 3.13，浏览器测试需 Playwright 与 Chrome。策略文件、个人配置、会话、状态库、日志及账户快照均不提交。
