"""传习活动领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

扩展动作「确认开课地点」：
- 基地正常挂牌：凭已发出的旧地点通知确认开课。
- 基地已撤销：旧通知已失效，须先在候补场地安置取得有效安排，由讲师在此确认。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class TeachingActivityService(BaseModuleService):
    MODULE = "teaching_activity"
    ENTITY = "活动记录"
    OPERATION_TERM = "审核记录"
    LIST_FIELDS = ["活动主题", "主讲传承人", "参训人数", "活动日期", "活动地点", "教学内容", "成果形式", "备注说明"]
    REQUIRED_FIELDS = ["活动主题", "主讲传承人", "参训人数"]
    STATUS_ORDER = ["草稿", "待审核", "已审核", "已归档"]
    ACTION_RULES = {"审核记录": "已审核", "退回重填": "草稿", "归档记录": "已归档"}
    NEGATIVE_ACTIONS = []

    # 自定义动作（不走通用状态流转，由服务内业务逻辑处理）
    EXTRA_ACTIONS = ["确认开课地点"]

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "确认开课地点":
            return self._confirm_venue(entry_id)
        return super().run_action(entry_id, action, remark=remark)

    def _confirm_venue(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        from app.services.course_notice import CourseNoticeService
        from app.services.venue_relocation import (
            VenueRelocationService,
            affected_activities,
        )

        activity = store.find(self.MODULE, entry_id)
        if activity is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        course = str(activity.get("活动主题", ""))

        if activity in affected_activities():
            # 基地已撤销：只能凭有效安置单确认，旧地点通知不再可用
            relocation = VenueRelocationService()
            ok, message = relocation.confirm_activity_venue(activity)
            return (activity if ok else None), message

        # 基地正常挂牌：凭已发出的旧地点通知确认开课
        notice_service = CourseNoticeService()
        formal = [
            row for row in notice_service.notices_for_course(course)
            if row.get("通知类型") == "正式开课通知" and row.get("status") == "已发出"
        ]
        if formal:
            return None, f"课程「{course}」已完成开课地点确认，请勿重复操作"
        notice = notice_service.valid_notice_for_course(course)
        if notice is None:
            return None, (
                f"课程「{course}」没有有效的开课通知（旧通知已失效或未发出），"
                "不能确认开课地点")
        venue = str(notice.get("上课地点", ""))
        slot = str(notice.get("使用时段", ""))
        activity["活动地点"] = venue or activity.get("活动地点", "")
        activity["备注说明"] = (
            f"{activity.get('备注说明', '')}（已确认开课地点：{venue}{slot}）").strip()
        notice_service.issue_formal_notice(course, venue, slot)
        return activity, f"课程「{course}」已凭开课通知确认地点：{venue}{slot}"
