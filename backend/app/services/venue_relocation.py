"""候补场地安置领域服务：传习基地撤销后，为受影响课程提供换址看板。

业务规则：
- 只有活动地点落在「已撤销」基地的课程才进入本次安置范围。
- 候补场地按「场地+时段」控制容量：同一时段同一场室只承接一场课，先到先得——
  先送到的候补申请取得有效安排（待确认），后到的冲突申请转为「待改选」。
- 讲师在传习活动里确认开课地点：取得有效安排的课程确认成功并补发正式开课通知；
  未取得的课程可改选其他场地后再次确认。
"""
from __future__ import annotations

import re
import threading
from typing import Any

from app.services.base import BaseModuleService, DomainError
from app.store import store

# 候补场地目录：场地 -> 可承接时段与容量
CANDIDATE_VENUES: list[dict[str, Any]] = [
    {"场地名称": "北室", "容量": "30人", "可承接时段": ["周六14:00-16:00", "周日10:00-12:00"]},
    {"场地名称": "南室", "容量": "20人", "可承接时段": ["周六14:00-16:00", "周日14:00-16:00"]},
    {"场地名称": "东厅", "容量": "40人", "可承接时段": ["周六09:00-11:00"]},
]

# 安置单创建涉及「检查档期 + 写入」两步，加锁保证两个窗口同时提交时先到先得。
_create_lock = threading.Lock()

SLOT_PATTERN = re.compile(r"周[一二三四五六日]\d{1,2}:\d{2}-\d{1,2}:\d{2}")


def revoked_base_names() -> set[str]:
    """已撤销基地的名称与依托单位（课程活动地点按两者之一匹配）。"""
    names: set[str] = set()
    for row in store.rows("workshop"):
        if row.get("status") == "已撤销":
            for key in ("基地名称", "依托单位"):
                value = str(row.get(key, "")).strip()
                if value:
                    names.add(value)
    return names


def affected_activities() -> list[dict[str, Any]]:
    """活动地点落在已撤销基地的传习活动，即本次安置的受影响课程。"""
    revoked = revoked_base_names()
    if not revoked:
        return []
    return [
        row for row in store.rows("teaching_activity")
        if str(row.get("活动地点", "")).strip() in revoked
    ]


def find_activity(course: str) -> dict[str, Any] | None:
    for row in store.rows("teaching_activity"):
        if row.get("活动主题") == course:
            return row
    return None


def instructor_qualified(name: str) -> bool:
    """安置资格：讲师须为已认定的传承人。"""
    for row in store.rows("inheritor"):
        if row.get("姓名") == name:
            return row.get("status") == "已认定"
    return False


def course_in_relocation_scope(course: str) -> bool:
    """课程是否属于本次安置范围。

    现址在已撤销基地的课程在范围内；已提交过安置单（原上课地点为已撤销基地）
    的课程即使已确认搬迁，也留在范围内以便接续办理与看板跟踪。
    """
    activity = find_activity(course)
    if activity is not None and activity in affected_activities():
        return True
    revoked = revoked_base_names()
    return any(
        row.get("关联课程") == course and row.get("原上课地点") in revoked
        for row in store.rows("venue_relocation")
    )


class VenueRelocationService(BaseModuleService):
    MODULE = "venue_relocation"
    ENTITY = "安置单"
    OPERATION_TERM = "提交安置"
    LIST_FIELDS = ["关联课程", "原上课地点", "候补场地", "使用时段", "申请讲师", "安置说明", "备注说明"]
    REQUIRED_FIELDS = ["关联课程", "候补场地", "使用时段", "申请讲师"]
    STATUS_ORDER = ["待确认", "待改选", "已确认", "已失效"]
    ACTION_RULES = {"改选场地": "待确认", "作废安置": "已失效"}
    NEGATIVE_ACTIONS = ["作废安置"]

    # ── 查询辅助 ────────────────────────────────────────────────

    def placements_for_course(self, course: str) -> list[dict[str, Any]]:
        return [
            row for row in store.rows(self.MODULE)
            if row.get("关联课程") == course
        ]

    def active_placement_for_course(self, course: str) -> dict[str, Any] | None:
        """课程当前仍在办理中的安置单（待确认/待改选/已确认）。"""
        for row in self.placements_for_course(course):
            if row.get("status") in ("待确认", "待改选", "已确认"):
                return row
        return None

    def slot_holder(self, venue: str, slot: str) -> dict[str, Any] | None:
        """占用某场地某时段的有效安置单（待确认或已确认）。"""
        for row in store.rows(self.MODULE):
            if (
                row.get("候补场地") == venue
                and row.get("使用时段") == slot
                and row.get("status") in ("待确认", "已确认")
            ):
                return row
        return None

    def available_venues(self) -> list[dict[str, Any]]:
        """候补场地看板：逐场地逐时段标注是否仍可承接。"""
        board: list[dict[str, Any]] = []
        for venue in CANDIDATE_VENUES:
            for slot in venue["可承接时段"]:
                holder = self.slot_holder(venue["场地名称"], slot)
                board.append({
                    "场地名称": venue["场地名称"],
                    "使用时段": slot,
                    "容量": venue["容量"],
                    "可用": holder is None,
                    "占用课程": holder.get("关联课程") if holder else "",
                })
        return board

    def relocation_board(self) -> dict[str, Any]:
        """换址看板：已撤销基地、受影响课程及其安置进度。

        现址在已撤销基地的课程（待安置）与已提交安置单的课程（含已确认）
        都保留在看板上，直到课程完成搬迁确认。
        """
        revoked = revoked_base_names()
        courses: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _board_entry(activity: dict[str, Any] | None, course: str) -> dict[str, Any]:
            placement = self.active_placement_for_course(course)
            return {
                "活动id": activity.get("id") if activity else None,
                "活动主题": course,
                "主讲传承人": activity.get("主讲传承人") if activity else "",
                "原上课地点": (
                    placement.get("原上课地点") if placement else activity.get("活动地点")
                ) if (placement or activity) else "",
                "安置单id": placement.get("id") if placement else None,
                "安置状态": placement.get("status") if placement else "未申请",
                "候补场地": placement.get("候补场地") if placement else "",
                "使用时段": placement.get("使用时段") if placement else "",
            }

        for activity in affected_activities():
            course = str(activity.get("活动主题", ""))
            courses.append(_board_entry(activity, course))
            seen.add(course)
        # 已确认搬迁的课程现址已不在撤销基地，凭安置单的原上课地点补充回看板
        for placement in store.rows(self.MODULE):
            course = str(placement.get("关联课程", ""))
            if course and course not in seen and placement.get("原上课地点") in revoked:
                courses.append(_board_entry(find_activity(course), course))
                seen.add(course)

        return {
            "已撤销基地": sorted(revoked),
            "受影响课程": courses,
            "候补场地": self.available_venues(),
        }

    # ── 登记（提交安置申请） ────────────────────────────────────

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        course = str(values.get("关联课程", "")).strip()
        venue = str(values.get("候补场地", "")).strip()
        slot = str(values.get("使用时段", "")).strip()
        applicant = str(values.get("申请讲师", "")).strip()

        activity = find_activity(course)
        if activity is None:
            raise DomainError(f"未找到课程「{course}」的传习活动登记")
        if not course_in_relocation_scope(course):
            raise DomainError(f"课程「{course}」所在基地正常挂牌，不在本次安置范围")
        if applicant != str(activity.get("主讲传承人", "")).strip():
            raise DomainError(f"申请讲师「{applicant}」与课程「{course}」的主讲传承人不符")
        if not instructor_qualified(applicant):
            raise DomainError(f"讲师「{applicant}」不具备安置资格（须为已认定传承人）")

        catalog_venue = next(
            (item for item in CANDIDATE_VENUES if item["场地名称"] == venue), None)
        if catalog_venue is None:
            raise DomainError(f"场地「{venue}」不在候补场地目录内")
        if slot not in catalog_venue["可承接时段"]:
            raise DomainError(f"场地「{venue}」不承接时段「{slot}」")

        with _create_lock:
            if self.active_placement_for_course(course) is not None:
                raise DomainError(
                    f"课程「{course}」已存在办理中的安置单，可在原申请上改选场地")
            # 先查档期再写入：同一时段同一场室只承接一场课，先到先得
            holder = self.slot_holder(venue, slot)
            entry, _ = super().create_entry(values)
            assert entry is not None
            entry["原上课地点"] = activity.get("活动地点", "")
            if holder is not None:
                # 档期冲突：先到先得，后到申请转待改选，不占用场地
                entry["status"] = "待改选"
                entry["abnormal"] = True
                entry["_message"] = (
                    f"安置单已登记：{venue}{slot}已被课程「{holder.get('关联课程')}」"
                    "先行候补，本单转为待改选，可改选其他场地"
                )
            else:
                entry["_message"] = f"安置单已登记：已取得{venue}{slot}的有效安排，待讲师确认"
        return entry, []

    # ── 动作（改选场地 / 作废安置） ─────────────────────────────

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "改选场地":
            return self._reselect_venue(entry_id, remark)
        return super().run_action(entry_id, action, remark=remark)

    def _reselect_venue(
        self, entry_id: int, remark: str | None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") != "待改选":
            return None, f"安置单当前状态为「{entry.get('status')}」，仅待改选的申请可改选场地"

        text = (remark or "").strip()
        venue = next(
            (item["场地名称"] for item in CANDIDATE_VENUES if item["场地名称"] in text), None)
        if venue is None:
            options = "、".join(item["场地名称"] for item in CANDIDATE_VENUES)
            return None, f"请在改选说明中填写新的候补场地（可选：{options}）"
        slot_match = SLOT_PATTERN.search(text)
        slot = slot_match.group(0) if slot_match else str(entry.get("使用时段", ""))
        catalog_venue = next(item for item in CANDIDATE_VENUES if item["场地名称"] == venue)
        if slot not in catalog_venue["可承接时段"]:
            return None, f"场地「{venue}」不承接时段「{slot}」"

        with _create_lock:
            holder = self.slot_holder(venue, slot)
            if holder is not None and int(holder.get("id", 0)) != entry_id:
                return None, (
                    f"{venue}{slot}已被课程「{holder.get('关联课程')}」占用，请改选其他场地")
            entry["候补场地"] = venue
            entry["使用时段"] = slot
            entry["status"] = "待确认"
            entry["pending"] = True
            entry["abnormal"] = False
            entry["备注说明"] = f"{entry.get('备注说明', '')}（已改选{venue}{slot}）".strip()
        return entry, f"安置单已改选：取得{venue}{slot}的有效安排，待讲师确认"

    # ── 确认开课（由传习活动触发） ──────────────────────────────

    def confirm_activity_venue(self, activity: dict[str, Any]) -> tuple[bool, str]:
        """讲师在传习活动确认开课地点：须已取得有效安排（待确认的安置单）。

        确认成功：安置单转「已确认」、活动地点改为候补场地、补发正式开课通知。
        """
        from app.services.course_notice import CourseNoticeService

        course = str(activity.get("活动主题", ""))
        placement = self.active_placement_for_course(course)
        if placement is None:
            return False, (
                f"课程「{course}」所在基地已撤销，旧地点通知已失效，"
                "请先在候补场地安置提交换址安排")
        if placement.get("status") == "已确认":
            return False, f"课程「{course}」已完成开课地点确认，请勿重复操作"
        if placement.get("status") == "待改选":
            return False, (
                f"课程「{course}」未取得{placement.get('候补场地')}"
                f"{placement.get('使用时段')}的有效安排（档期冲突），请改选其他场地后再确认")

        venue = str(placement.get("候补场地", ""))
        slot = str(placement.get("使用时段", ""))
        placement["status"] = "已确认"
        placement["pending"] = False
        placement["abnormal"] = False

        activity["活动地点"] = venue
        activity["备注说明"] = (
            f"{activity.get('备注说明', '')}（已确认开课地点：{venue}{slot}）").strip()

        CourseNoticeService().issue_formal_notice(course, venue, slot)
        return True, f"课程「{course}」已确认开课地点：{venue}{slot}，正式开课通知已发出"
