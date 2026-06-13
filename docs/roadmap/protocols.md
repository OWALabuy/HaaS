# Roadmap:Anthropic 兼容协议

> 非 v1。记录方向与预留缝。动工时升格为实现规格。

v1 先做 OpenAI 兼容(生态最广、最方便接 agent 调试)。Anthropic 兼容随后，作为第二个适配器接入。

## 与 OpenAI 的主要差异(实现时要处理的点)

- **端点**:`POST /v1/messages`。
- **system**:独立顶层 `system` 字段，不在 `messages` 数组里。
- **消息/内容**:content 为 block 数组(`text` / `image` / `tool_use` / `tool_result`)。
- **工具调用**:`tool_use` content block(`input` 是**对象**，不是像 OpenAI 那样的 JSON 字符串)；
  工具结果是 `tool_result` block。
- **流式事件**:一套独立的 event 类型——`message_start` / `content_block_start` /
  `content_block_delta`(`text_delta` / `input_json_delta`)/ `content_block_stop` /
  `message_delta` / `message_stop`，而非 OpenAI 的 `chat.completion.chunk`。
- **心跳**:Anthropic 协议有**官方 `ping` 事件**，保活合规，无需 OpenAI 那种注释行小技巧。
- **停止原因**:`stop_reason`(`end_turn` / `tool_use` / `max_tokens` ...)。
- **思考**:原生 `thinking` content block(带 signature)，见 [`reasoning.md`](reasoning.md)。

## 预留缝

- `gateway/protocol.py` 的 Adapter 抽象基类(v1 已留)。新增 `AnthropicAdapter`:
  负责"请求 → 内部 Job"解析 与 "内部缓冲 → Anthropic 线协议(流式/非流式)"序列化。
- **内部 Job 模型保持协议无关**:面板、JobRegistry、响应来源都不感知是 OpenAI 还是 Anthropic，
  差异全收敛在 Adapter 里。v1 设计 Job 时就别渗入 OpenAI 专有字段语义。
