"""开课通知领域服务：承载旧地点通知与正式开课通知的登记、查询和失效流转。

业务背景：
- 课程排定后会先发出「旧地点通知」；基地被撤销后，旧通知保留可查但状态置为「已失效」，
  不能再凭它确认开课。
- 讲师在传习活动确认开课地点成功后，系统补发「正式开课通知」。
"""
from __future__ import annotations

import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class CourseNoticeService(BaseModuleService):
    MODULE = "course_notice"
    ENTITY = "通知"
    OPERATION_TERM = "发出通知"
    LIST_FIELDS = ["关联课程", "通知类型", "上课地点", "使用时段", "发出时间", "备注说明"]
    REQUIRED_FIELDS = ["关联课程", "通知类型", "上课地点"]
    STATUS_ORDER = ["待发送", "已发出", "已失效"]
    ACTION_RULES = {"发出通知": "已发出", "作废通知": "已失效"}
    NEGATIVE_ACTIONS = ["作废通知"]

    def notices_for_course(self, course: str) -> list[dict[str, Any]]:
        """按课程名查询全部通知（含已失效的旧通知，仍然可查）。"""
        return [
            row for row in store.rows(self.MODULE)
            if row.get("关联课程") == course
        ]

    def valid_notice_for_course(self, course: str) -> dict[str, Any] | None:
        """查询课程当前仍可凭以确认开课的已发出通知。"""
        for row in self.notices_for_course(course):
            if row.get("status") == "已发出":
                return row
        return None

    def invalidate_old_notices(self, course: str) -> int:
        """基地撤销后把课程的旧地点通知置为已失效（记录保留可查），返回处理条数。"""
        count = 0
        for row in self.notices_for_course(course):
            if row.get("通知类型") == "旧地点通知" and row.get("status") == "已发出":
                row["status"] = "已失效"
                row["pending"] = False
                row["abnormal"] = True
                row["备注说明"] = f"{row.get('备注说明', '')}（基地已撤销，旧通知失效，仅留存备查）".strip()
                count += 1
        return count

    def issue_formal_notice(self, course: str, venue: str, slot: str) -> dict[str, Any]:
        """确认开课后补发正式开课通知。"""
        rows = store.rows(self.MODULE)
        new_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        notice = {
            "id": new_id,
            "status": "已发出",
            "pending": False,
            "abnormal": False,
            "关联课程": course,
            "通知类型": "正式开课通知",
            "上课地点": venue,
            "使用时段": slot,
            "发出时间": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "备注说明": "讲师在传习活动确认开课地点后补发",
        }
        rows.append(notice)
        return notice
