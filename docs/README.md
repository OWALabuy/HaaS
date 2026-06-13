# HaaS 设计文档地图

分阶段管理，**按需各取一份，不要一次性全读**。跨阶段的架构主线在仓库根 `CLAUDE.md`。

## 给实现者(Codex)

- **实现 v1 只读 [`v1/spec.md`](v1/spec.md)。** 它是自包含的实现规格。
- `roadmap/` 下的文档是**非 v1** 的已定方向，实现 v1 时**不要读**——避免被未来范围误导。

## 文档清单

| 文档 | 阶段 | 内容 |
|---|---|---|
| [`v1/spec.md`](v1/spec.md) | **v1(开工)** | OpenAI 兼容 + 完全手动模式的完整实现规格 |
| [`roadmap/reasoning.md`](roadmap/reasoning.md) | 未来 | 思考模式(human reasoning 通道) |
| [`roadmap/spectrum-and-routing.md`](roadmap/spectrum-and-routing.md) | 未来 | 观测/编辑模式 + 按模型名路由到不同渠道 |
| [`roadmap/protocols.md`](roadmap/protocols.md) | 未来 | Anthropic 兼容协议 |
| [`roadmap/operability.md`](roadmap/operability.md) | 未来 | 可运营性:通知/错误体/反代/审计日志/面板鉴权/限流/多操作者 |

## 约定

- 每篇文档只描述"现在(或将来)是什么"，**不留修订史**(见 `CLAUDE.md` 第 4 条)。
- roadmap 文档粒度一致:记录**方向 + 该预留的扩展点 + 待定决策**，不写成完整规格——
  真正动工某阶段时，再把对应 roadmap 文档升格成一份和 `v1/spec.md` 同级的实现规格。
