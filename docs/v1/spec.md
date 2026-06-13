# HaaS v1 实现规格

> **本文是 v1 唯一的实现入口。Codex 实现 v1 时只读这一份。**
> 跨阶段的架构主线见 `CLAUDE.md` 的"模式光谱";非 v1 的扩展方向在 `docs/roadmap/`，**实现 v1 时不要读**。
> 遇到与本文冲突或本文未覆盖的情况，按 `CLAUDE.md` 第 3 条:**暴露问题、提问，不要想当然**。

**v1 范围**:仅 **OpenAI 兼容协议** + **完全手动模式**(人就是模型)。光谱的另外两种模式、Anthropic 协议只留代码缝，不实现。

---

## 1. 系统总览

```
                 HTTP (OpenAI 兼容)                 WebSocket
   调用方 ───────────────────────────► 网关 ◄───────────────────► Web 面板(操作者)
 (agent/SDK)   POST /v1/chat/completions   │  │                     渲染上下文/打字/填工具
                                           │  │
                                     ┌─────┘  └─────┐
                                  会话注册表      响应序列化器
                                 (内存/asyncio)   (→SSE chunk / JSON)
```

数据流(流式请求为例):
1. 调用方发请求 → 网关鉴权 → 解析为内部 `Job`，入注册表。
2. 网关**立即**回 `200 + text/event-stream`，开始发心跳维持连接；同时通过 WS 把 `job.new` 推给面板。
3. 操作者阅读完整上下文，在草稿区打字。点"发送" → 面板发 `job.append` → 网关把这段伪造成 SSE content delta 推给调用方。可重复。
4. (可选)操作者填工具调用 → `job.tool_call` → 网关发 tool_call delta。
5. 操作者点"结束" → `job.finish` → 网关发带 `finish_reason` 的收尾 chunk + `[DONE]`，关闭连接。

非流式请求:第 2 步不发心跳(响应体无法插心跳，见 §9 已知限制)，网关 **挂起请求处理器** 等待；第 3–5 步操作者的输入只在网关侧缓冲，`job.finish` 时一次性组装 JSON 返回。

---

## 2. 核心数据模型

### 2.1 Job(会话/任务)

一个 Job 对应一个**正在挂起、等待人响应的 HTTP 请求**。生命周期与该 HTTP 连接绑定。

```python
@dataclass
class Job:
    id: str                 # "chatcmpl-" + 随机；既是内部 id 也是响应 id
    mode: str               # "manual"(v1 仅此) | "observe" | "edit"  —— 光谱预留字段
    caller: str             # 命中的 api-key 标签，仅用于面板展示("谁在调")
    stream: bool            # 调用方是否请求 stream=true
    model: str              # 调用方请求的 model 名，原样回填
    messages: list[dict]    # 原始 messages 数组(透传渲染)
    tools: list[dict] | None
    tool_choice: Any        # "auto"|"none"|"required"|{...}|None
    params: dict            # 其余采样参数(temperature/max_tokens/...)，记录但不强制使用
    include_usage: bool     # stream_options.include_usage
    created_at: int         # unix 秒
    state: JobState

    # —— 操作者构造响应的缓冲区(两种模式共用) ——
    content_parts: list[str]        # 已 commit 的文本片段，按序拼接
    tool_calls: list[dict]          # 已 commit 的工具调用(OpenAI 格式)
    finish_reason: str | None       # 收尾时确定

    # —— 异步通道 ——
    events: asyncio.Queue   # 流式:网关 SSE 生成器从这里取事件
    result: asyncio.Future  # 非流式:处理器 await 这个 future 拿最终 JSON
```

### 2.2 JobState 状态机

```
 PENDING ──(首次 append/tool_call)──► RESPONDING ──(finish)──► FINISHING ──(冲刷完成)──► COMPLETED
    │              │                          │                     │
    └──────────────┴── CANCELLED (调用方断连 / 超时 / 出错) ◄────────┘
```

- `PENDING`:已入队，连接已保持打开(流式已在发心跳)。
- `RESPONDING`:操作者已提交至少一段内容(流式下该内容已发送给调用方，无法撤回)。
- `FINISHING`:操作者已点"结束"，收尾正在进行——流式下 `Finish` 事件已入队，但最终 chunk 与
  `[DONE]` 尚未冲刷完成；非流式下 future 已解出，但 JSON 尚未返回。可从 `PENDING` 或 `RESPONDING`
  进入(允许操作者不发任何内容直接结束)。此状态下再来的 `append`/`tool_call`/`finish` 一律丢弃。
- `COMPLETED`:响应已交付完成。**只能由请求处理器设置**，不是收到 `finish` 就设。判定点按可观测的边界取:
  - 流式:生成器 `yield "data: [DONE]\n\n"` 恢复后(ASGI 已取走该 chunk)置位。
  - 非流式:`job.result` 正常解出、响应对象交还给框架(`return`)前置位。应用层无法观测"交还框架之后、
    实际网络发送完成之前"这段,该极窄窗口的断连不保证识别(见 §9)。
- `CANCELLED`:调用方断连、超时或内部错误，可从 `PENDING`/`RESPONDING`/`FINISHING` 任一状态进入。
  网关须发 `job.cancelled` 通知面板，让操作者停止响应。

> 关键:`finish` 只把状态推进到 `FINISHING`，真正的 `COMPLETED` 由处理器在响应交付边界(流式 `[DONE]` 已 yield /
> 非流式 JSON 即将 return)才置。因此"`finish` 之后、交付之前发生断连"会落到 `FINISHING → CANCELLED`，状态合法，
> 也不会误发完成通知。

### 2.3 JobRegistry

内存 `dict[str, Job]`。提供 `create / get / remove / list_active`。无持久化(v1)。
WS 面板消息按 `job_id` 路由到对应 Job 的 `events`/`result`。

---

## 3. 对外线协议:OpenAI 兼容

### 3.1 端点与鉴权

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/v1/chat/completions` | 主端点。`stream` 真/假都支持 |
| `GET`  | `/v1/models` | 返回 `config.model_names` 的固定列表(很多 agent 框架会先探活/校验) |

**鉴权(v1 必做，但实现极简)**:
- 调用方必须带 `Authorization: Bearer <key>`——因为 api-key 是客户端那边必填的配置项。
- 网关用 `config.api_keys`(key → 标签 的映射)校验:
  - 缺失 / 不匹配 → HTTP `401`，OpenAI 风格错误体(见 §3.7)。
  - 命中 → 把标签写入 `Job.caller`，面板展示"谁在调"。
- v1 的 key 就是 config 里硬编码/mock 的，默认带一个开发用 key。**不做用量、配额、过期等任何额外逻辑。**
- 请求体用**宽松解析**:未知字段忽略，不因为客户端多塞字段而 422。
- `model` 字段原样回填，不校验是否在 `model_names` 内(v1 宽松；按 model 路由是 roadmap 的事)。

### 3.2 请求体(我们消费的字段)

```jsonc
{
  "model": "haas-1",
  "messages": [
    {"role": "system", "content": "You are ..."},
    {"role": "user", "content": "..."},                     // content 可为 string
    {"role": "user", "content": [                            // 也可为多模态数组
        {"type": "text", "text": "看这张图"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}
    ]},
    {"role": "assistant", "content": null,                   // 工具调用轮:content 可为 null
     "tool_calls": [{"id":"call_1","type":"function",
                     "function":{"name":"get_weather","arguments":"{\"city\":\"SH\"}"}}]},
    {"role": "tool", "tool_call_id": "call_1", "content": "晴 25°C"}
  ],
  "tools": [{"type":"function","function":{
      "name":"get_weather","description":"...","parameters":{ /* JSON Schema */ }}}],
  "tool_choice": "auto",                 // "none"|"auto"|"required"|{"type":"function","function":{"name":"x"}}
  "stream": true,
  "stream_options": {"include_usage": true},
  "temperature": 0.7, "max_tokens": 1024 // 其余参数记入 params，仅展示给操作者，不强制
}
```

实现注意:
- `content` 既可能是 string 也可能是 part 数组，渲染层必须两者都处理(见 §6.2)。
- `n>1`、`logprobs`、`response_format` 等:v1 **不支持**，始终返回单 choice；收到 `n>1` 仅记录、按 1 处理。
- 旧版 `functions`/`function_call`:不支持，忽略。

### 3.3 非流式响应

```jsonc
{
  "id": "chatcmpl-abc123",
  "object": "chat.completion",
  "created": 1750000000,
  "model": "haas-1",                       // 原样回填请求的 model
  "choices": [{
    "index": 0,
    "message": {
      "role": "assistant",
      "content": "拼接后的全部文本，或 null(纯工具调用时)",
      "tool_calls": [ /* 可选，见下 */ ]
    },
    "finish_reason": "stop"                 // 见 §3.6
  }],
  "usage": {"prompt_tokens": 123, "completion_tokens": 45, "total_tokens": 168}
}
```

工具调用存在时 `message.tool_calls`:
```jsonc
"tool_calls": [{
  "id": "call_<rand>",
  "type": "function",
  "function": {"name": "get_weather", "arguments": "{\"city\":\"Shanghai\"}"}  // arguments 是 JSON 字符串
}]
```
> `arguments` **必须是字符串化的 JSON**，不是对象。面板里操作者填的是对象/表单，序列化器负责 `json.dumps`。

### 3.4 流式响应(SSE)

`Content-Type: text/event-stream`。每个事件一行 `data: {json}\n\n`，最后以 `data: [DONE]\n\n` 收尾。

每个 chunk 形如:
```jsonc
{"id":"chatcmpl-abc123","object":"chat.completion.chunk","created":1750000000,
 "model":"haas-1","choices":[{"index":0,"delta":{...},"finish_reason":null}]}
```

典型序列(纯文本回复):
```
data: {... "delta":{"role":"assistant"} ...}            ← 首 chunk，开角色(可同时带首段 content)
data: {... "delta":{"content":"操作者发送的第一段"} ...}   ← 每次 job.append 一个 chunk
data: {... "delta":{"content":"第二段"} ...}
data: {... "delta":{},"finish_reason":"stop" ...}        ← finish 收尾 chunk
data: [DONE]
```

**心跳**:在等待操作者期间，生成器每隔 `heartbeat_interval`(默认 12s)yield 一行 **SSE 注释** `: ping\n\n`。注释行不是 `data:`，客户端解析器会忽略，但字节到达可刷新读超时、维持连接。

**工具调用的流式 delta**(操作者整体填好后，可一两个 chunk 发出，客户端按 `index` 累积):
```
data: {... "delta":{"tool_calls":[{"index":0,"id":"call_x","type":"function",
        "function":{"name":"get_weather","arguments":""}}]} ...}
data: {... "delta":{"tool_calls":[{"index":0,
        "function":{"arguments":"{\"city\":\"SH\"}"}}]} ...}
data: {... "delta":{},"finish_reason":"tool_calls" ...}
data: [DONE]
```

**usage(流式)**:仅当请求带 `stream_options.include_usage=true` 时，在 finish chunk 之后、`[DONE]` 之前，多发一个 `choices:[]` 且带 `usage` 的 chunk:
```
data: {... "choices":[], "usage":{"prompt_tokens":..,"completion_tokens":..,"total_tokens":..}}
```
未带该选项则流式不发 usage。

### 3.5 usage(token 计数)伪造

- 默认 config `usage_mode="heuristic"`:`tokens ≈ ceil(字符数 / 4)`，对中文可用更保守系数。足以满足大多数客户端。
- 可选 `usage_mode="tiktoken"`:装了 `tiktoken` 才启用，更准。**不作为硬依赖**(CLAUDE.md 第 1 条)。
- `prompt_tokens` 由 messages 估算，`completion_tokens` 由操作者输出估算。

### 3.6 finish_reason 规则

- 有 `tool_calls` → `"tool_calls"`。
- 否则 → `"stop"`。
- 面板允许操作者手动覆盖(如模拟 `"length"`)，但默认按上述自动判定。

### 3.7 错误体(对外 HTTP)

所有对外错误统一用 OpenAI 风格的壳(SDK 据此解析):
```jsonc
{"error": {"message": "...", "type": "...", "code": "..."}}
```

v1 会主动产生这几类:

| 触发 | HTTP | type | code |
|---|---|---|---|
| 缺/错 `Authorization` key | `401` | `invalid_request_error` | `invalid_api_key` |
| 请求体非法(非 JSON / 缺或空 `messages` / 缺 `model`) | `400` | `invalid_request_error` | `invalid_request` |
| 非流式挂起超过 `nonstream_hold_timeout`，操作者仍未收尾 | `504` | `timeout` | `operator_timeout` |

- **流式没有挂起超时**:靠心跳可无限期保持连接，是设计行为(见 §9)。504 只发生在非流式。
- 超时/出错时同样要走清理:置 `CANCELLED`、`job.cancelled` 通知面板、从注册表移除(见 §5.1)。
- 其余路径(429 限流、500 等)的统一壳化是 operability roadmap，v1 不展开。

**请求体底线校验**(不通过即 400，只查"能不能进入会话"，不深挖 schema):
- body 是合法 JSON 对象。
- `model` 为非空字符串(不校验是否在 `model_names` 内)。
- `messages` 为非空数组。
- 其余字段一律宽松:类型不对/缺失的可选字段取默认或忽略，不报错。

> 面板侧的异常(重复 finish、完成后 append、未知 job 等)不是 HTTP 错误，见 §4.2。

---

## 4. 网关 ↔ 面板协议(WebSocket)

单一 WS 端点 `/panel/ws`。JSON 消息，统一 `{"type": "...", ...}`。

### 4.1 网关 → 面板

| type | 载荷 | 含义 |
|---|---|---|
| `job.new` | `{job_id, mode, caller, stream, model, messages, tools, tool_choice, params, created_at}` | 新请求到达，渲染它 |
| `job.cancelled` | `{job_id, reason}` | 调用方断连/出错，操作者停止响应 |
| `job.completed` | `{job_id}` | 该 job 已发完关闭(确认用) |
| `sync.active` | `{jobs: [...job.new 载荷...]}` | 面板(重)连接时，重发当前所有活跃 job |
| `panel.notice` | `{job_id?, message}` | 面板指令被忽略时的提示(对已结束/未知 job 发指令、消息格式不对等) |

### 4.2 面板 → 网关

| type | 载荷 | 行为 |
|---|---|---|
| `job.append` | `{job_id, text}` | commit 一段文本。流式:推 content delta；非流式:仅缓冲 |
| `job.tool_call` | `{job_id, name, arguments}` | commit 一个工具调用。`arguments` 为**对象**，网关负责 `json.dumps` 成字符串 |
| `job.finish` | `{job_id, finish_reason?}` | 收尾信号。把状态推进到 `FINISHING`；流式:投递 `Finish` 事件给生成器；非流式:解出 future。实际冲刷、关闭与置 `COMPLETED` 由请求处理器完成(见 §5.1) |

**统一缓冲原则**:无论流式与否，`job.append`/`job.tool_call` 都把内容写进 `Job.content_parts`/`Job.tool_calls`；区别仅在流式会**额外**立即把该片段放入 `events` 队列实时下发。`job.finish` 时:
- 流式:向 `events` 投递 `Finish(finish_reason)` 事件；生成器据累积内容算 usage、发收尾。
- 非流式:用 `content_parts`+`tool_calls` 组装 §3.3 的 JSON，`result.set_result(...)`。

两种模式下，置 `COMPLETED`、广播 `job.completed`、从注册表移除，都由请求处理器在收尾完成后执行，
不在面板消息处理中执行(见 §5.1)。

> 草稿(未发送文本)**只存在于浏览器**，永不发给网关。网关只见已 commit 的片段 →
> 天然保证"发送不可逆"且网关侧逻辑极简。

**面板消息的健壮性(必须实现，网关侧防御兜底，不依赖前端自觉)**:
- **目标 job 不存在 / 已处于 `FINISHING`/`COMPLETED`/`CANCELLED`**:`job.append`/`job.tool_call`/`job.finish`
  一律**丢弃(no-op)**，回一条 `panel.notice` 告知，不报错、不中断。
- **重复 `finish`**:第一条把 job 推进到 `FINISHING` 并生效，其后的 finish 按上条丢弃。
- **`finish` 后再来的 `append`/`tool_call`**:job 已在 `FINISHING` 或终态，按上条丢弃。
- WS 消息字段缺失/类型不对:忽略该条 + `panel.notice`，**不断开整条 WS 连接**。
- 面板 UI 应在 `job.completed`/`job.cancelled` 后禁用该 job 的所有控件——但这只是体验，正确性由网关丢弃保证。

---

## 5. 网关内部:异步与并发

- 单操作者，多并发挂起连接。asyncio 天然支持大量挂起连接，无需线程池。

**请求处理器**(伪码):
```python
@router.post("/v1/chat/completions")
async def chat(req: Request):
    caller = authenticate(req)                       # 失败抛 401(§3.7)
    job = registry.create(parse(await req.json()), caller)
    await panel.broadcast(job_new_msg(job))
    if job.stream:
        return StreamingResponse(stream_job(job), media_type="text/event-stream")
    else:
        try:
            payload = await asyncio.wait_for(job.result, timeout=NONSTREAM_HOLD_TIMEOUT)
        except asyncio.TimeoutError:
            mark_cancelled(job, "timeout")
            await panel.broadcast(job_cancelled_msg(job, "timeout"))
            return error_response(504, "operator_timeout", ...)   # §3.7
        else:
            mark_completed(job)                                   # 交付边界:future 已解出，即将 return
            await panel.broadcast(job_completed_msg(job))
            return json_response(payload)                         # 交还框架(应用层无更晚的钩子)
        finally:
            registry.remove(job.id)                               # 唯一移除点，见 §5.1

async def stream_job(job):
    yield sse(first_chunk(job))                      # delta:{role:"assistant"}
    while True:
        try:
            ev = await asyncio.wait_for(job.events.get(), timeout=HEARTBEAT)
        except asyncio.TimeoutError:
            yield ": ping\n\n"; continue             # 心跳
        if isinstance(ev, Finish):
            yield sse(finish_chunk(job, ev.reason))
            if job.include_usage: yield sse(usage_chunk(job))
            yield "data: [DONE]\n\n"; break
        else:
            yield sse(delta_chunk(ev))               # content / tool_call delta
    mark_completed(job)                              # 终态在此设，不在 finish 消息处设
    await panel.broadcast(job_completed_msg(job))
    registry.remove(job.id)                          # 唯一移除点，见 §5.1
```

**断连检测**:`StreamingResponse` 生成器被取消(客户端断开)时，捕获 `asyncio.CancelledError` →
置 `CANCELLED` → `panel.broadcast(job.cancelled)`。非流式用 `request.is_disconnected()` 或
future 超时同样处理。

**心跳间隔** `HEARTBEAT` 默认 12s(远小于常见 30–60s 读超时)，可配置。

### 5.1 生命周期所有权与竞态规则(必须遵守)

asyncio 单线程协作式调度，竞态只发生在 await 点的交错。据此定死:

- **注册表移除只有一个 owner**:请求处理器(流式生成器的收尾 / 非流式的 `finally`)是**唯一**
  从 `JobRegistry` 删除 Job 的地方。面板的 `job.finish` 只负责"投递收尾事件 / 解 future"，**绝不删除**。
- **`COMPLETED` 也只由请求处理器设**:在响应交付边界(流式 `[DONE]` 已 yield / 非流式 JSON 即将 return)
  才置 `COMPLETED` 并广播 `job.completed`。面板的 `job.finish` 只把状态推进到 `FINISHING`。
  这样 `finish` 之后、交付之前的断连会走 `FINISHING → CANCELLED`，不会误判为完成。
  注:非流式的"交付边界"取应用层能观测到的最晚点(`return` 之前);框架真正把字节发上网络是在 `return` 之后，
  应用层无钩子可挂，那段极窄窗口的断连不识别(§9),不为它增加自定义 ASGI Response 的复杂度。
- **终态幂等**:任何状态转移前先检查是否已是终态(`COMPLETED`/`CANCELLED`)，是则直接 no-op。
  "检查 + 置状态"之间**不得插入 await**，以此保证原子。
- **断连竞态**:客户端断开 → 生成器/处理器置 `CANCELLED`、通知面板、移除。若此刻有面板消息并发
  到达同一 job，按 §4.2 它会发现 job 处于 `FINISHING`/终态/已移除 → 丢弃。两条路径都安全。
- **强制测试点**(写进 `tests/`):发送途中客户端断连、`finish` 之后 `[DONE]` 之前断连
  (应判 `CANCELLED` 而非 `COMPLETED`)、重复 finish、finish 后再 append、非流式超时与正常收尾抢跑。

### 5.2 多面板连接

v1 目标是单操作者，但允许多个面板(多标签)同时连 `/panel/ws`:
- 网关把 `job.new`/`job.cancelled`/`job.completed` **广播给所有面板**，新连接补发 `sync.active`，
  使各标签状态同步。
- **不做 job 所有权/锁**:任一面板都能发指令，按到达顺序处理，后到生效(last-write-wins)。
- 多操作者的归属/抢占(`job.claim`、锁)是 operability roadmap。v1 明确假设:实际由一个人操作。

---

## 6. Web 面板 UX

### 6.1 布局

```
┌──────────────┬──────────────────────────────────────────────┐
│ 队列(左)      │ 上下文渲染(中上)                                │
│ ─ job A 🔴流  │  system / user / assistant / tool 各消息卡片     │
│   caller:xx   │  tools schema 折叠区  ·  tool_choice 提示        │
│ ─ job B  非流 │ ─────────────────────────────────────────────  │
│   (等待 12s..) │ 响应构造区(中下)                                 │
│              │  [已发送(锁定/灰)] [草稿(可编辑)]                  │
│              │  [发送] [+工具调用] [结束▼(选 finish_reason)]      │
└──────────────┴──────────────────────────────────────────────┘
```

### 6.2 上下文渲染要点

- 这是项目"可观测"价值的核心——**忠实、完整**地展示模型看到的一切:
  - 每条 message 按 role 显示；`content` 为 string 直接显示，为 part 数组则文本部分渲染文本、`image_url` 部分渲染 `<img>`。
  - `assistant.tool_calls` 渲染为"模型上一轮发起的调用"；`role:"tool"` 消息按 `tool_call_id` 关联展示为工具返回。
  - `tools` 区:把每个 function 的 name/description/parameters(JSON Schema)折叠展示。
  - `tool_choice` 显著提示:`required` → "客户端要求必须调用工具"；指定函数 → "客户端强制调用 X"。(仅提示，不强制，操作者自行决定。)
  - 超长内容可折叠；system prompt 默认折叠但一键展开。
  - 顶部显示 `caller`(谁在调)。

### 6.3 响应构造区

- **已发送区**:每次"发送"后，该段文本移入此区，**锁定变灰不可改**(体现不可逆)。流式下该段此时已发送给调用方，无法撤回。
- **草稿区**:自由编辑。点"发送" → `job.append{text}`，文本转入已发送区，草稿清空。
- **+工具调用**:选定 `tools` 里某个 function 后填参，提交为 `job.tool_call{name, arguments(对象)}`。
  **v1 表单范围(刻意收窄，控制前端工作量)**:
  - **必有**:一个 `arguments` 原始 JSON 编辑框，按所选 function 的 schema 预填**骨架**(required 键给空值)；
    提交前做 JSON 合法性校验(可选再按 schema 校验)。
  - **可选增强**:为顶层**标量**属性(string/number/boolean/enum)渲染扁平输入框。
  - **不做**:嵌套对象、数组、oneOf/anyOf 的递归表单生成——这类一律走原始 JSON 框。
  - 填参越痛苦(尤其被迫手敲嵌套 JSON)，越说明"该工具对模型不友好"——这正是预留的信号方向，v1 不量化。
- **结束**:下拉可选 `finish_reason`(默认按 §3.6 自动)；点击 → `job.finish` → 该 job 关闭。
- 非流式 job 视觉上标注"非流式·客户端在等待，尽快回"，提醒操作者抢超时窗口。

### 6.4 面板技术栈

- 极简:单页 + 原生 JS(或轻量如 Alpine)，一个 WS 连接。**不上重型前端框架**(CLAUDE.md 第 1 条)。
- 静态文件由 FastAPI `StaticFiles` 托管。

---

## 7. 模块与文件结构

```
haas/
  __init__.py
  app.py                 # FastAPI 实例、路由挂载、StaticFiles、启动装配
  config.py              # Settings(见 §8)
  gateway/
    openai_routes.py     # POST /v1/chat/completions, GET /v1/models
    auth.py              # api-key 校验 → caller 标签
    schemas.py           # 宽松 pydantic 请求模型
    serializer.py        # first/delta/finish/usage chunk 构造, 非流式 JSON 组装, id/usage 伪造
    protocol.py          # 【缝】Adapter 抽象基类，v1 只有 OpenAIAdapter；Anthropic 后续
  core/
    jobs.py              # Job, JobState, JobRegistry, 事件类型(ContentDelta/ToolCallDelta/Finish)
    tokens.py            # usage 估算(heuristic / 可选 tiktoken)
  panel/
    ws.py                # WS 端点 /panel/ws，面板消息路由到 Job，断连/重连 sync.active
    messages.py          # WS 消息 schema(双向)
  web/
    index.html
    app.js
    style.css
tests/
  test_serializer.py     # chunk 格式/finish_reason/usage 正确性
  test_jobs.py           # 状态机、缓冲、组装
  test_auth.py           # 缺/错 key → 401 OpenAI 错误体
  test_e2e_openai.py     # 用 openai SDK 打本地端点跑通(可标记为集成测试)
pyproject.toml           # 依赖: fastapi, uvicorn[standard]; 可选: tiktoken
README.md
```

**为光谱预留的扩展点(只预留，不实现)**:
- `Job.mode` 字段已在；`core` 中"响应来源"逻辑集中在生成器/future 这一处，保持**单点可替换**，
  不把"操作者驱动"固定写入路由。将来 observe/edit 模式只替换响应来源，不改动骨架。
- `gateway/protocol.py` 是 Anthropic 协议的适配接口。
- **v1 直接存 OpenAI 形态的 `messages`/`tool_calls` 即可**，不预先抽象成"协议无关模型"
  (CLAUDE.md 第 1 条)。Anthropic 落地时由其 Adapter 负责归一化，那次重构限定在该阶段、不在 v1 提前承担。
- 这些扩展点的具体设计在 `docs/roadmap/`，**实现 v1 时不需要读**。

---

## 8. 配置项(config.py)

| 键 | 默认 | 说明 |
|---|---|---|
| `host` / `port` | `0.0.0.0` / `8000` | 监听 |
| `heartbeat_interval` | `12` (秒) | 流式心跳间隔 |
| `nonstream_hold_timeout` | `300` (秒) | 非流式挂起上限(真天花板是客户端自己的超时) |
| `usage_mode` | `"heuristic"` | `heuristic` \| `tiktoken` |
| `api_keys` | `{"sk-haas-dev": "dev"}` | key → 标签 映射(v1 硬编码/mock)；命中标签写入 `Job.caller` |
| `model_names` | `["haas-1"]` | `/v1/models` 返回的列表 |

---

## 9. 已知限制(明确写清，不粉饰)

- **非流式无法靠心跳保活**:`stream=false` 的响应体一次性返回，中途无处插心跳。`nonstream_hold_timeout`
  只是我方上限，真正的天花板是**调用方自己的总超时**。策略是"尽量接住":收下、渲染、让操作者抢答；
  人比超时慢就是会失败，这是协议层的根本矛盾，非 bug。主动权在客户端。
- **吞吐量极低**:单人串行响应，多请求排队。这是 HaaS 的本质属性。
- v1 无持久化，不支持 `n>1`/`logprobs`/`response_format`/旧版 functions。
- v1 鉴权只校验 key 是否命中，无配额/过期/用量。
- **非流式完成判定有一个不可观测的极窄窗口**:普通 FastAPI 路由 `return` 后才由框架把字节发上网络，
  应用层拿不到"已发完"的回调。因此 `COMPLETED` 在 `return` 之前置位;若客户端恰在"已 return、字节尚未
  发完"这段极短时间内断连，会被记为 `COMPLETED` 而非 `CANCELLED`。要消除它需自定义 ASGI Response 跟踪
  最后一次 `send`，复杂度与 v1 收益不匹配,故接受此窗口。(流式无此问题:生成器在 `[DONE]` yield 恢复后置位。)

---

## 10. 构建顺序(里程碑，每步都能用"一个简单 agent"验证)

> 验证统一用官方 `openai` Python SDK，`base_url=http://localhost:8000/v1`、`api_key="sk-haas-dev"`，作为权威客户端。

1. **骨架打通线协议**:FastAPI + 鉴权 + `/v1/models` + 非流式 `/v1/chat/completions` 返回**硬编码的**
   助手回复(无人参与)。用 SDK 跑通，证明请求/响应 schema 与鉴权被客户端接受。
2. **非流式手动闭环**:接入 JobRegistry + WS + 极简面板。请求 → 面板渲染 → 操作者提交 → JSON 返回。
   用 `stream=false` 的简单 agent 验证。
3. **流式 + 心跳 + 增量 flush**:SSE 生成器、心跳、`append`/`finish`。用 `stream=true` agent 验证；
   重点测心跳能否扛住客户端读超时、断连能否通知面板。
4. **工具调用**:渲染 `tools`、工具调用表单、发 tool_call delta/JSON。用带一个工具的 agent 验证
   **完整往返**(模型发起调用 → 客户端执行 → 把 tool 结果回灌 → 下一轮)。
5. **打磨**:断连处理、面板重连 `sync.active`、多模态渲染、usage 模式、finish_reason 覆盖。

每个里程碑独立可测、可演示。先做 1–2 拿到"人当模型"的最小可用闭环，再上流式与工具。
