"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。

跨模块数据流端点：GET /api/data-flows、POST /api/data-flows/{flow_id}/execute
"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import service_for
from app.services.base import BaseModuleService, DomainError
from app.services.data_flow import data_flow_service

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    try:
        entry, missing = service.create_entry(payload.values)
    except DomainError as exc:
        return ActionResult(ok=False, message=str(exc))
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    # 领域服务可在新建记录上挂 _message 说明业务结果（如档期冲突转待改选）
    message = entry.pop("_message", None) if entry else None
    return ActionResult(ok=True, message=message or f"{service.ENTITY}已登记", entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    entry, message = service.run_action(
        entry_id, payload.action.strip(), remark=payload.remark)

    # 检查并返回触发的跨模块数据流结果
    cross_flow_results: list[dict[str, Any]] = []
    hooks = BaseModuleService.get_cross_hooks(module, payload.action.strip())
    if entry is not None and hooks:
        for hook in hooks:
            try:
                result = hook(entry)
                if isinstance(result, dict):
                    cross_flow_results.append(result)
            except Exception:
                pass

    result = ActionResult(ok=entry is not None, message=message, entry=entry)
    if cross_flow_results:
        result.entry = result.entry or {}
        result.entry["_cross_flows"] = cross_flow_results
    return result


# ── 跨模块数据流专用端点 ────────────────────────────────────────

@router.get("/data-flows")
def list_data_flows() -> list[dict[str, Any]]:
    """列出所有已注册的跨模块数据流。"""
    return data_flow_service.list_flows()


@router.post("/data-flows/{flow_id}/execute")
def execute_data_flow(flow_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    """手动执行一条数据流（用于测试和调试）。"""
    result = data_flow_service.execute_flow(flow_id, entry)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "执行失败"))
    return result
