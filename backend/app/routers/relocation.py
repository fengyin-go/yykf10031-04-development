"""候补场地安置专用接口：换址看板与候补场地可用情况。

路径使用 venue-relocation（连字符）与模块 key venue_relocation 区分，
须在通用资源路由之前注册，避免被 /api/{module}/{entry_id} 抢占。
"""
from __future__ import annotations

from fastapi import APIRouter

from app.services.venue_relocation import VenueRelocationService

router = APIRouter(prefix="/api/venue-relocation", tags=["候补场地安置"])


@router.get("/board")
def relocation_board() -> dict:
    """换址看板：已撤销基地、受影响课程及各自安置进度。"""
    return VenueRelocationService().relocation_board()


@router.get("/available-venues")
def available_venues() -> dict:
    """仍可用的候补场地：逐场地逐时段标注是否已被占用。"""
    return {"候补场地": VenueRelocationService().available_venues()}
