"""成品仓储领域服务。

入库按「实际送检小批」逐批办理，而不是按灌装编号一刀切：
- 必须存在一份已签发（已确认）的检测报告，且报告引用的正是本小批的送检样品；
- 报告里的签发引用凭证必须与入库登记的标签凭证一致；
- 未实际检测（样品仍在待检队列）的小批不能跟着另一小批获准收货；
- 收货校验失败时不改变任何状态，待检实物继续留在原受理队列；已放行的只落到实测那批。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class WarehouseHoneyService(BaseModuleService):
    MODULE = "warehouse_honey"
    ENTITY = "仓储记录"
    OPERATION_TERM = "登记入库"
    LIST_FIELDS = [
        "入库温度", "入库湿度", "存放区域", "保质期限",
        "关联灌装批次", "入库小批", "关联送检样品", "签发引用号", "标签版本",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = [
        "入库温度", "入库湿度", "存放区域",
        "关联灌装批次", "入库小批", "关联送检样品",
    ]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记入库": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def validate_create(self, values: dict[str, Any]) -> tuple[bool, str]:
        fill_id = values.get("关联灌装批次")
        try:
            fid = int(fill_id)
        except (ValueError, TypeError):
            return False, f"关联灌装批次 ID 无效：{fill_id}"
        if not store.exists("filling_line", fid):
            return False, f"关联灌装批次 {fid} 不存在或已被撤回"

        sample = store.find("sample_submission", int(values.get("关联送检样品", 0)))
        if sample is None:
            return False, f"送检样品 {values.get('关联送检样品')} 不存在，请先完成送检受理"
        if int(sample.get("关联灌装批次", -1)) != fid:
            return False, "入库登记的送检样品与关联灌装批次不一致"
        if str(sample.get("小批代号")) != str(values.get("入库小批")):
            return False, "入库小批与送检样品的实际小批代号不一致"
        return True, ""

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = dict(values)
        sample = store.find("sample_submission", int(values["关联送检样品"]))
        if sample is not None:
            values.setdefault("签发引用号", sample.get("签发引用号"))
            values.setdefault("标签版本", sample.get("标签版本"))
        return super().create_entry(values)

    def validate_action(self, entry: dict[str, Any], action: str) -> tuple[bool, str]:
        if action != "登记入库":
            return True, ""

        fill_id = entry.get("关联灌装批次")
        try:
            fid = int(fill_id)
        except (ValueError, TypeError):
            return False, f"关联灌装批次 ID 无效：{fill_id}"
        if not store.exists_confirmed("filling_line", fid):
            return False, f"关联灌装批次 {fid} 未确认，请先确认灌装批次后再入库"

        sample = store.find("sample_submission", int(entry.get("关联送检样品", 0)))
        if sample is None:
            return False, "入库记录缺少送检样品引用，待检实物仍留在原受理队列"
        if sample.get("status") != "已采用":
            # 未实际检测的小批：不修改样品状态，原样留在待检队列
            return False, (
                f"小批 {sample.get('小批代号')} 的送检样品仍为{sample.get('status')}，"
                "未实际检测的小批不能跟着另一小批获准收货"
            )

        # 必须有一份已签发报告对应这一件实测样品（同灌装、同小批、同首检）
        matched_report = None
        for report in store.rows("quality_lab"):
            if (
                report.get("status") == "已确认"
                and int(report.get("关联送检样品", -1)) == int(sample["id"])
                and str(report.get("送检小批")) == str(entry.get("入库小批"))
            ):
                matched_report = report
                break
        if matched_report is None:
            return False, f"小批 {entry.get('入库小批')} 没有对应实测样品的已签发报告，不能入库"

        # 凭证必须对得上：仓库只能凭报告引用的同一张标签签发凭证收货
        if matched_report.get("签发引用号") != entry.get("签发引用号"):
            return False, (
                f"入库凭证 {entry.get('签发引用号')} 与报告凭证 "
                f"{matched_report.get('签发引用号')} 不一致，收货失败，待检实物留在原受理队列"
            )
        return True, ""
