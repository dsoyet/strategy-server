# Strategy Server

个人策略管理 · 已验收的 [UI 基线](https://github.com/dsoyet/strategy-server/tree/ui-v1) 与 [Phase 2 隔离实验](PHASE2.md)。[架构调查](RESEARCH.md) · [界面规范](AGENTS.md) · [模拟声明](web/scenarios.js)

## 本地预览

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

Phase 1 已验收。Phase 2 使用 lab 目录验证 Python 快照、官方组件和策略进程。Web 预览仍只读模拟场景，实验通过测试注入数据，未接入生产后端。
