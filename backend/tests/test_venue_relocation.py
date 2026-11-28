"""候补场地安置端到端场景测试：基地撤销后的换址、档期冲突与确认开课。

场景还原：
- 城南非遗传承馆被撤销，古琴课与围棋课都要周六14:00-16:00的北室，档期冲突；
  书法研习课在正常挂牌基地，不参与本次安置。
- 旧地点通知撤销后仍可查但已失效，不能再凭它确认开课。
- 两位讲师都具备安置资格；古琴课的候补申请先送到（取得北室有效安排），
  围棋课讲师先到传习活动确认北室（应失败），随后改选南室完成确认。
"""
from __future__ import annotations

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app.services import service_for
from app.services.base import DomainError
from app.services.venue_relocation import (
    VenueRelocationService,
    affected_activities,
    revoked_base_names,
)
from app.services.course_notice import CourseNoticeService
from app.store import store

OLD_BASE = "城南非遗传承馆"
COURSE_GUQIN = "古琴指法传习课"
COURSE_WEIQI = "围棋入门传习课"
COURSE_SHUFA = "书法研习课"
SLOT = "周六14:00-16:00"


def _workshop_id(name: str) -> int:
    row = next(r for r in store.rows("workshop") if r.get("基地名称") == name)
    return int(row["id"])


def _activity_id(theme: str) -> int:
    row = next(r for r in store.rows("teaching_activity") if r.get("活动主题") == theme)
    return int(row["id"])


def _notices(course: str) -> list[dict]:
    return CourseNoticeService().notices_for_course(course)


@pytest.fixture(scope="module")
def revoked_base():
    """撤销城南非遗传承馆，整个场景在该前提上展开。"""
    workshop = service_for("workshop")
    entry, msg = workshop.run_action(_workshop_id(OLD_BASE), "撤销基地")
    assert entry is not None, f"撤销基地失败: {msg}"
    assert entry["status"] == "已撤销"
    return entry


class TestRevokePrerequisite:
    """撤销后的前置状态：受影响课程与旧通知失效。"""

    def test_revoked_base_recognized(self, revoked_base):
        assert OLD_BASE in revoked_base_names()

    def test_two_courses_affected_shufa_not(self, revoked_base):
        themes = {row["活动主题"] for row in affected_activities()}
        assert COURSE_GUQIN in themes
        assert COURSE_WEIQI in themes
        assert COURSE_SHUFA not in themes, "正常挂牌基地的课程不参与本次安置"

    def test_old_notices_queryable_but_invalid(self, revoked_base):
        """已发的旧地点通知还能查到，但状态已失效。"""
        for course in (COURSE_GUQIN, COURSE_WEIQI):
            notices = _notices(course)
            assert len(notices) == 1, f"{course} 应有1条旧通知留存"
            assert notices[0]["通知类型"] == "旧地点通知"
            assert notices[0]["status"] == "已失效"
        # 正常基地课程的通知不受影响
        shufa = _notices(COURSE_SHUFA)
        assert shufa[0]["status"] == "已发出"

    def test_cannot_confirm_with_old_notice(self, revoked_base):
        """撤销之后不能再凭旧地点通知确认开课。"""
        teaching = service_for("teaching_activity")
        entry, msg = teaching.run_action(_activity_id(COURSE_GUQIN), "确认开课地点")
        assert entry is None
        assert "安置" in msg or "失效" in msg


class TestPlacementSubmission:
    """两个窗口分别提交两场课的安置：先到先得。"""

    def test_window_a_guqin_gets_north_room(self, revoked_base):
        """窗口A：古琴课的候补申请先送到，取得北室有效安排。"""
        relocation = service_for("venue_relocation")
        entry, missing = relocation.create_entry({
            "关联课程": COURSE_GUQIN, "候补场地": "北室", "使用时段": SLOT,
            "申请讲师": "林清音", "安置说明": "窗口A提交", "备注说明": "",
        })
        assert not missing
        assert entry is not None
        assert entry["status"] == "待确认"
        assert entry["原上课地点"] == OLD_BASE

    def test_window_b_weiqi_conflicts_to_reselect(self, revoked_base):
        """窗口B：围棋课申请同一时段北室，档期冲突转待改选。"""
        relocation = service_for("venue_relocation")
        entry, missing = relocation.create_entry({
            "关联课程": COURSE_WEIQI, "候补场地": "北室", "使用时段": SLOT,
            "申请讲师": "祁云峰", "安置说明": "窗口B提交", "备注说明": "",
        })
        assert not missing
        assert entry is not None
        assert entry["status"] == "待改选"
        assert entry["abnormal"] is True

    def test_normal_base_course_rejected(self, revoked_base):
        """正常挂牌基地的课程不参与本次安置。"""
        relocation = service_for("venue_relocation")
        with pytest.raises(DomainError, match="不在本次安置范围"):
            relocation.create_entry({
                "关联课程": COURSE_SHUFA, "候补场地": "东厅", "使用时段": "周六09:00-11:00",
                "申请讲师": "苏墨白", "安置说明": "", "备注说明": "",
            })

    def test_duplicate_application_rejected(self, revoked_base):
        """同一课程已有办理中的安置单，不能重复提交。"""
        relocation = service_for("venue_relocation")
        with pytest.raises(DomainError, match="已存在办理中的安置单"):
            relocation.create_entry({
                "关联课程": COURSE_GUQIN, "候补场地": "南室", "使用时段": SLOT,
                "申请讲师": "林清音", "安置说明": "", "备注说明": "",
            })

    def test_unqualified_instructor_rejected(self, revoked_base):
        """不具备安置资格的讲师（申请人与主讲不符）不能提交。"""
        relocation = service_for("venue_relocation")
        with pytest.raises(DomainError, match="主讲传承人不符"):
            relocation.create_entry({
                "关联课程": COURSE_WEIQI, "候补场地": "南室", "使用时段": SLOT,
                "申请讲师": "林清音", "安置说明": "", "备注说明": "",
            })


class TestConfirmFromTeachingActivity:
    """讲师从传习活动确认开课地点。"""

    def test_weiqi_confirm_north_fails_without_arrangement(self, revoked_base):
        """围棋课讲师先到场确认北室，但未取得有效安排，确认失败。"""
        teaching = service_for("teaching_activity")
        entry, msg = teaching.run_action(_activity_id(COURSE_WEIQI), "确认开课地点")
        assert entry is None
        assert "未取得" in msg and "改选" in msg

    def test_no_formal_notice_sent_yet(self, revoked_base):
        """此时还未向任一门课发过正式开课通知。"""
        for course in (COURSE_GUQIN, COURSE_WEIQI):
            formal = [n for n in _notices(course) if n["通知类型"] == "正式开课通知"]
            assert formal == [], f"{course} 不应有正式开课通知"

    def test_guqin_confirm_succeeds(self, revoked_base):
        """古琴课已取得北室有效安排，讲师确认成功。"""
        teaching = service_for("teaching_activity")
        entry, msg = teaching.run_action(_activity_id(COURSE_GUQIN), "确认开课地点")
        assert entry is not None, msg
        assert entry["活动地点"] == "北室"
        assert "已确认开课地点" in entry["备注说明"]

        placement = VenueRelocationService().active_placement_for_course(COURSE_GUQIN)
        assert placement is not None and placement["status"] == "已确认"

        formal = [n for n in _notices(COURSE_GUQIN) if n["通知类型"] == "正式开课通知"]
        assert len(formal) == 1
        assert formal[0]["上课地点"] == "北室"
        assert formal[0]["status"] == "已发出"

    def test_weiqi_reselect_south_and_confirm(self, revoked_base):
        """围棋课重新打开活动列表接续原申请：改选南室后确认成功。"""
        relocation = service_for("venue_relocation")
        placement = VenueRelocationService().active_placement_for_course(COURSE_WEIQI)
        assert placement is not None and placement["status"] == "待改选"

        # 北室已被古琴课占用，改选北室同一时段仍失败
        entry, msg = relocation.run_action(
            int(placement["id"]), "改选场地", remark=f"北室 {SLOT}")
        assert entry is None
        assert "占用" in msg

        # 改选南室成功，取得有效安排
        entry, msg = relocation.run_action(
            int(placement["id"]), "改选场地", remark=f"南室 {SLOT}")
        assert entry is not None, msg
        assert entry["status"] == "待确认"
        assert entry["候补场地"] == "南室"

        # 再次从传习活动确认开课地点
        teaching = service_for("teaching_activity")
        entry, msg = teaching.run_action(_activity_id(COURSE_WEIQI), "确认开课地点")
        assert entry is not None, msg
        assert entry["活动地点"] == "南室"

    def test_double_confirm_rejected(self, revoked_base):
        """已确认的课程不能重复确认。"""
        teaching = service_for("teaching_activity")
        entry, msg = teaching.run_action(_activity_id(COURSE_GUQIN), "确认开课地点")
        assert entry is None
        assert "重复" in msg


class TestNotificationsAndVenueBoard:
    """查两场课各自的通知和仍可用的候补场地。"""

    def test_each_course_has_old_and_formal_notices(self, revoked_base):
        for course, venue in ((COURSE_GUQIN, "北室"), (COURSE_WEIQI, "南室")):
            notices = _notices(course)
            old = [n for n in notices if n["通知类型"] == "旧地点通知"]
            formal = [n for n in notices if n["通知类型"] == "正式开课通知"]
            assert len(old) == 1 and old[0]["status"] == "已失效"
            assert len(formal) == 1 and formal[0]["status"] == "已发出"
            assert formal[0]["上课地点"] == venue
            assert formal[0]["使用时段"] == SLOT

    def test_available_venues_after_placement(self, revoked_base):
        """北室/南室周六时段已被占用，其余候补场地仍可用。"""
        board = { (v["场地名称"], v["使用时段"]): v for v in VenueRelocationService().available_venues() }
        assert board[("北室", SLOT)]["可用"] is False
        assert board[("北室", SLOT)]["占用课程"] == COURSE_GUQIN
        assert board[("南室", SLOT)]["可用"] is False
        assert board[("南室", SLOT)]["占用课程"] == COURSE_WEIQI
        assert board[("北室", "周日10:00-12:00")]["可用"] is True
        assert board[("南室", "周日14:00-16:00")]["可用"] is True
        assert board[("东厅", "周六09:00-11:00")]["可用"] is True

    def test_relocation_board_shows_progress(self, revoked_base):
        board = VenueRelocationService().relocation_board()
        assert OLD_BASE in board["已撤销基地"]
        courses = {c["活动主题"]: c for c in board["受影响课程"]}
        assert courses[COURSE_GUQIN]["安置状态"] == "已确认"
        assert courses[COURSE_WEIQI]["安置状态"] == "已确认"
        assert COURSE_SHUFA not in courses

    def test_historical_placements_stay_expired(self, revoked_base):
        """种子里的历史安置单保持已失效，不参与档期占用。"""
        rows = [r for r in store.rows("venue_relocation") if r.get("原上课地点") == "老城传习点"]
        assert len(rows) == 3
        assert all(r["status"] == "已失效" for r in rows)
