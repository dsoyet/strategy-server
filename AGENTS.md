# Strategy Server

个人使用。先查共享知识库 INDEX.md、standards/agent-efficiency.md、trading-development.md、git.md。遵守项目 Git 规范。公开仓库禁止提交凭据、个人策略、生产配置、数据库、日志和交易状态。

Authelia 登录后由本人主动运行可信策略。保留普通 RPC 与 Trading MCP 逐笔确认边界。测试仅用替身或只读检查，禁止真实测试委托。分区升级前后核对账户、持仓、委托与活动实例，留存回滚版本，保护 ui-v1。

[STRATEGY_API.md](STRATEGY_API.md) 是 AI 编写策略的接口契约。接口、元数据、依赖或 UI 数据变化须同步更新文档及 tests/strategy_api.py。示例只用合成数据，实际生成前先查询目标区域。
