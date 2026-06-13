from __future__ import annotations

from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from haas.core.jobs import INACTIVE_STATES, JobRegistry
from haas.gateway.serializer import OpenAIAdapter
from haas.panel.messages import panel_notice, sync_active


class PanelHub:
    def __init__(self) -> None:
        self.connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self.connections.discard(websocket)

    async def broadcast(self, message: dict[str, Any]) -> None:
        stale: list[WebSocket] = []
        for connection in tuple(self.connections):
            try:
                await connection.send_json(message)
            except (RuntimeError, WebSocketDisconnect):
                stale.append(connection)
        for connection in stale:
            self.disconnect(connection)


def create_panel_router(
    registry: JobRegistry, hub: PanelHub, adapter: OpenAIAdapter
) -> APIRouter:
    router = APIRouter()

    async def notice(
        websocket: WebSocket, message: str, job_id: str | None = None
    ) -> None:
        await websocket.send_json(panel_notice(message, job_id))

    @router.websocket("/panel/ws")
    async def panel_websocket(websocket: WebSocket) -> None:
        await hub.connect(websocket)
        await websocket.send_json(sync_active(registry.list_active()))
        try:
            while True:
                try:
                    message = await websocket.receive_json()
                except ValueError:
                    await notice(websocket, "消息必须是合法的 JSON 对象。")
                    continue
                if not isinstance(message, dict):
                    await notice(websocket, "消息必须是 JSON 对象。")
                    continue

                message_type = message.get("type")
                job_id = message.get("job_id")
                if not isinstance(message_type, str) or not isinstance(job_id, str):
                    await notice(websocket, "消息缺少有效的 type 或 job_id。")
                    continue
                job = registry.get(job_id)
                if job is None:
                    await notice(websocket, "任务不存在或已结束。", job_id)
                    continue
                if job.state in INACTIVE_STATES:
                    await notice(
                        websocket,
                        f"任务当前状态为 {job.state.value}，指令已忽略。",
                        job_id,
                    )
                    continue

                if message_type == "job.append":
                    text = message.get("text")
                    if not isinstance(text, str) or not text:
                        await notice(
                            websocket, "append 的 text 必须是非空字符串。", job_id
                        )
                        continue
                    job.append_content(text)
                elif message_type == "job.tool_call":
                    name = message.get("name")
                    arguments = message.get("arguments")
                    if not isinstance(name, str) or not name:
                        await notice(websocket, "工具名称必须是非空字符串。", job_id)
                        continue
                    if not isinstance(arguments, dict):
                        await notice(websocket, "工具参数必须是 JSON 对象。", job_id)
                        continue
                    job.append_tool_call(name, arguments)
                elif message_type == "job.finish":
                    reason = message.get("finish_reason")
                    if reason is not None and (
                        not isinstance(reason, str) or not reason
                    ):
                        await notice(
                            websocket, "finish_reason 必须是非空字符串。", job_id
                        )
                        continue
                    if job.start_finishing(reason) and not job.stream:
                        assert job.result is not None
                        job.result.set_result(adapter.response(job))
                else:
                    await notice(websocket, f"未知消息类型：{message_type}", job_id)
        except WebSocketDisconnect:
            pass
        finally:
            hub.disconnect(websocket)

    return router
