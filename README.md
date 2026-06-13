# HaaS

HaaS 把人工操作者暴露为 OpenAI 兼容的聊天补全端点。

## 启动

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/uvicorn haas.app:app --reload
```

打开 <http://localhost:8000/> 进入操作者面板。默认 API key 为
`sk-haas-dev`，默认模型名为 `haas-1`。

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://localhost:8000/v1",
    api_key="sk-haas-dev",
)
response = client.chat.completions.create(
    model="haas-1",
    messages=[{"role": "user", "content": "你好"}],
)
print(response.choices[0].message.content)
```

流式请求会通过 SSE 注释心跳保持连接。非流式请求受调用方超时和服务端
`nonstream_hold_timeout` 共同限制。
