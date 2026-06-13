# Roadmap:思考模式(reasoning)

> 非 v1。记录方向与预留的扩展点。动工时升格为实现规格。

模型有"先想后答"的思考模式，HaaS 让人当模型，自然也该支持。分两件独立的事。

## 消费侧(请求带来的思考意图)

调用方可能带 `reasoning_effort`(low/medium/high)之类参数。对我们仅是**展示信号**:
记入 `Job.params`，面板提示"客户端希望你多想想"。不影响任何逻辑。

## 产出侧(人类的思考作为输出)——关键

线协议里思考是**独立于正文的一条通道**。OpenAI 兼容生态的事实标准是 DeepSeek 那套 `reasoning_content`:

- 流式:`delta.reasoning_content` 先流，正文 `delta.content` 后流。
- 非流式:`message.reasoning_content` + `message.content`。
- 不认识该字段的客户端会直接忽略，**安全**。

面板落地:操作者多一个**独立"思考区"草稿**，与正文草稿分开。`finish` 时思考流先于正文流出。
等于让"人当模型"也能先想后答，对操作者本身也是个好用的打草稿区。

## 待定决策

- **思考发不发给调用方**:有人要它作为 reasoning token 真发出(透明/调试)，有人要它当**纯私有草稿不外发**。
  建议做成开关，默认外发为 `reasoning_content`。

## 预留的扩展点(v1 对称留位即可)

- `Job` 加 `reasoning_parts: list[str]`，与 `content_parts` 对称。
- 序列化器知道"reasoning 在前、content 在后"的顺序。
- WS 加 `job.append_reasoning`。
- Anthropic 那边用原生 `thinking` block(带 signature)，是另一条分支，见 [`protocols.md`](protocols.md)。
