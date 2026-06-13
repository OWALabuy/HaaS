const state = {
  socket: null,
  jobs: new Map(),
  selectedId: null,
  reconnectTimer: null,
};

const $ = (selector) => document.querySelector(selector);
const elements = {
  connection: $("#connection"),
  count: $("#job-count"),
  list: $("#job-list"),
  empty: $("#empty-state"),
  workspace: $("#workspace"),
  meta: $("#job-meta"),
  messages: $("#messages"),
  toolChoice: $("#tool-choice"),
  toolsPanel: $("#tools-panel"),
  tools: $("#tools"),
  params: $("#params"),
  responseState: $("#response-state"),
  committed: $("#committed"),
  draft: $("#draft"),
  send: $("#send"),
  addTool: $("#add-tool"),
  toolForm: $("#tool-form"),
  closeTool: $("#close-tool"),
  toolSelect: $("#tool-select"),
  toolArguments: $("#tool-arguments"),
  toolError: $("#tool-error"),
  submitTool: $("#submit-tool"),
  finishReason: $("#finish-reason"),
  finish: $("#finish"),
  notices: $("#notices"),
};

function connect() {
  clearTimeout(state.reconnectTimer);
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/panel/ws`);
  state.socket = socket;
  elements.connection.textContent = "正在连接";
  elements.connection.className = "status offline";

  socket.addEventListener("open", () => {
    elements.connection.textContent = "已连接";
    elements.connection.className = "status online";
  });
  socket.addEventListener("message", (event) => handleMessage(JSON.parse(event.data)));
  socket.addEventListener("close", () => {
    elements.connection.textContent = "连接已断开，正在重连";
    elements.connection.className = "status offline";
    state.reconnectTimer = setTimeout(connect, 1200);
  });
}

function newLocalJob(payload) {
  return {
    ...payload,
    committed: [],
    toolCalls: [],
    status: "pending",
  };
}

function handleMessage(message) {
  if (message.type === "sync.active") {
    const previous = state.jobs;
    state.jobs = new Map(message.jobs.map((job) => {
      const existing = previous.get(job.job_id);
      return [job.job_id, existing ? {...existing, ...job} : newLocalJob(job)];
    }));
    if (!state.jobs.has(state.selectedId)) {
      state.selectedId = state.jobs.keys().next().value || null;
    }
  } else if (message.type === "job.new") {
    state.jobs.set(message.job_id, newLocalJob(message));
    state.selectedId ||= message.job_id;
  } else if (message.type === "job.completed" || message.type === "job.cancelled") {
    const job = state.jobs.get(message.job_id);
    if (job) {
      job.status = message.type === "job.completed" ? "completed" : "cancelled";
      job.reason = message.reason;
      setTimeout(() => {
        state.jobs.delete(message.job_id);
        if (state.selectedId === message.job_id) {
          state.selectedId = state.jobs.keys().next().value || null;
        }
        render();
      }, 1800);
    }
  } else if (message.type === "panel.notice") {
    notice(message.message);
  }
  render();
}

function send(message) {
  if (state.socket?.readyState !== WebSocket.OPEN) {
    notice("面板连接不可用。");
    return false;
  }
  state.socket.send(JSON.stringify(message));
  return true;
}

function selectedJob() {
  return state.jobs.get(state.selectedId);
}

function render() {
  elements.count.textContent = state.jobs.size;
  elements.list.replaceChildren(...Array.from(state.jobs.values(), renderJobListItem));
  const job = selectedJob();
  elements.empty.classList.toggle("hidden", Boolean(job));
  elements.workspace.classList.toggle("hidden", !job);
  if (!job) return;

  const disabled = ["finishing", "completed", "cancelled"].includes(job.status);
  elements.meta.innerHTML = `
    <span class="pill">${escapeHtml(job.stream ? "流式" : "非流式")}</span>
    <strong>${escapeHtml(job.model)}</strong>
    <span>调用方：${escapeHtml(job.caller)}</span>
    <span>${new Date(job.created_at * 1000).toLocaleTimeString()}</span>
    ${job.stream ? "" : '<span class="warning">客户端正在等待，请尽快回复</span>'}
  `;
  elements.messages.replaceChildren(...job.messages.map(renderMessage));
  renderTools(job);
  elements.params.textContent = JSON.stringify(job.params || {}, null, 2);
  elements.responseState.textContent = statusText(job);
  elements.committed.replaceChildren(
    ...(job.committed.length
      ? job.committed.map((text) => {
          const block = document.createElement("div");
          block.className = "committed-part";
          block.textContent = text;
          return block;
        })
      : [placeholder("尚未发送内容")]),
    ...job.toolCalls.map((call) => {
      const block = document.createElement("div");
      block.className = "committed-part tool";
      block.textContent = `${call.name}(${JSON.stringify(call.arguments)})`;
      return block;
    }),
  );
  [elements.draft, elements.send, elements.addTool, elements.finishReason, elements.finish]
    .forEach((control) => { control.disabled = disabled; });
}

function renderJobListItem(job) {
  const button = document.createElement("button");
  button.className = `job-item ${job.job_id === state.selectedId ? "selected" : ""}`;
  button.type = "button";
  button.innerHTML = `
    <span><i class="${job.stream ? "stream-dot" : "plain-dot"}"></i>${escapeHtml(job.model)}</span>
    <small>${escapeHtml(job.caller)} · ${statusText(job)}</small>
  `;
  button.addEventListener("click", () => {
    state.selectedId = job.job_id;
    render();
  });
  return button;
}

function renderMessage(message, index) {
  if (!message || typeof message !== "object" || Array.isArray(message)) {
    const article = document.createElement("article");
    article.className = "message role-unknown";
    const heading = document.createElement("div");
    heading.className = "message-heading";
    heading.textContent = `unknown · ${index + 1}`;
    article.append(heading, jsonBlock(message));
    return article;
  }
  const article = document.createElement("article");
  article.className = `message role-${message.role || "unknown"}`;
  const heading = document.createElement("div");
  heading.className = "message-heading";
  heading.textContent = `${message.role || "unknown"} · ${index + 1}`;
  article.append(heading);

  if (typeof message.content === "string") {
    article.append(textBlock(message.content));
  } else if (Array.isArray(message.content)) {
    for (const part of message.content) {
      if (part?.type === "text") article.append(textBlock(part.text || ""));
      else if (part?.type === "image_url" && part.image_url?.url) {
        const image = document.createElement("img");
        image.src = part.image_url.url;
        image.alt = "请求中的图片";
        image.loading = "lazy";
        article.append(image);
      } else article.append(jsonBlock(part));
    }
  } else if (message.content !== null && message.content !== undefined) {
    article.append(jsonBlock(message.content));
  }
  if (Array.isArray(message.tool_calls)) {
    for (const call of message.tool_calls) {
      const block = document.createElement("div");
      block.className = "prior-tool";
      block.textContent = `调用 ${call.function?.name || "unknown"}: ${call.function?.arguments || ""}`;
      article.append(block);
    }
  }
  if (message.role === "tool" && message.tool_call_id) {
    const badge = document.createElement("small");
    badge.textContent = `tool_call_id: ${message.tool_call_id}`;
    article.append(badge);
  }
  return article;
}

function renderTools(job) {
  const tools = Array.isArray(job.tools) ? job.tools.filter((tool) => tool?.function) : [];
  elements.toolsPanel.classList.toggle("hidden", tools.length === 0);
  elements.tools.replaceChildren(...tools.map((tool) => {
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = tool.function.name || "未命名函数";
    details.append(summary);
    if (tool.function.description) details.append(textBlock(tool.function.description));
    details.append(jsonBlock(tool.function.parameters || {}));
    return details;
  }));
  elements.addTool.classList.toggle("hidden", tools.length === 0);
  elements.toolChoice.textContent = toolChoiceText(job.tool_choice);
  elements.toolSelect.replaceChildren(...tools.map((tool) => {
    const option = document.createElement("option");
    option.value = tool.function.name;
    option.textContent = tool.function.name;
    return option;
  }));
}

function toolChoiceText(choice) {
  if (choice === "required") return "客户端要求必须调用工具";
  const name = choice?.function?.name;
  return name ? `客户端强制调用 ${name}` : "";
}

function toolSkeleton(tool) {
  const properties = tool?.function?.parameters?.properties || {};
  const required = tool?.function?.parameters?.required || [];
  return Object.fromEntries(required.map((key) => {
    const type = properties[key]?.type;
    if (type === "number" || type === "integer") return [key, 0];
    if (type === "boolean") return [key, false];
    if (type === "array") return [key, []];
    if (type === "object") return [key, {}];
    return [key, ""];
  }));
}

function resetToolArguments() {
  const job = selectedJob();
  const tool = job?.tools?.find((item) => item.function?.name === elements.toolSelect.value);
  elements.toolArguments.value = JSON.stringify(toolSkeleton(tool), null, 2);
  elements.toolError.textContent = "";
}

elements.send.addEventListener("click", () => {
  const job = selectedJob();
  const text = elements.draft.value;
  if (!job || !text) return;
  if (send({type: "job.append", job_id: job.job_id, text})) {
    job.committed.push(text);
    job.status = "responding";
    elements.draft.value = "";
    render();
  }
});

elements.addTool.addEventListener("click", () => {
  elements.toolForm.classList.remove("hidden");
  resetToolArguments();
});
elements.closeTool.addEventListener("click", () => elements.toolForm.classList.add("hidden"));
elements.toolSelect.addEventListener("change", resetToolArguments);
elements.submitTool.addEventListener("click", () => {
  const job = selectedJob();
  if (!job) return;
  try {
    const argumentsValue = JSON.parse(elements.toolArguments.value);
    if (!argumentsValue || Array.isArray(argumentsValue) || typeof argumentsValue !== "object") {
      throw new Error("参数必须是 JSON 对象。");
    }
    const name = elements.toolSelect.value;
    if (send({type: "job.tool_call", job_id: job.job_id, name, arguments: argumentsValue})) {
      job.toolCalls.push({name, arguments: argumentsValue});
      job.status = "responding";
      elements.toolForm.classList.add("hidden");
      render();
    }
  } catch (error) {
    elements.toolError.textContent = error.message;
  }
});
elements.finish.addEventListener("click", () => {
  const job = selectedJob();
  if (!job) return;
  const message = {type: "job.finish", job_id: job.job_id};
  if (elements.finishReason.value) message.finish_reason = elements.finishReason.value;
  if (send(message)) {
    job.status = "finishing";
    render();
  }
});

function statusText(job) {
  return {
    pending: "等待响应",
    responding: "响应中",
    finishing: "正在结束",
    completed: "已完成",
    cancelled: `已取消${job.reason ? `：${job.reason}` : ""}`,
  }[job.status] || job.status;
}

function textBlock(text) {
  const block = document.createElement("div");
  block.className = "message-content";
  block.textContent = text;
  return block;
}
function jsonBlock(value) {
  const pre = document.createElement("pre");
  pre.textContent = JSON.stringify(value, null, 2);
  return pre;
}
function placeholder(text) {
  const span = document.createElement("span");
  span.className = "placeholder";
  span.textContent = text;
  return span;
}
function escapeHtml(value) {
  const node = document.createElement("span");
  node.textContent = String(value ?? "");
  return node.innerHTML;
}
function notice(message) {
  const item = document.createElement("div");
  item.className = "notice";
  item.textContent = message;
  elements.notices.append(item);
  setTimeout(() => item.remove(), 4000);
}

connect();
render();
