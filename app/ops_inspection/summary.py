import json
import logging
import re

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.agent import build_chat_model
from app.config import Settings
from app.ops_inspection.models import InspectionReport
from app.ops_inspection.store import LatestReportStore

logger = logging.getLogger("smart_product_python.inspection.summary")


class ReportSummary(BaseModel):
    summary: str = Field(min_length=1, max_length=500)


class InspectionSummaryService:

    def __init__(self, settings: Settings, store: LatestReportStore):
        self.settings = settings
        self.store = store

    async def summarize(self, report: InspectionReport) -> str:
        if report.summary:
            return report.summary
        summary = await self.model_summary(report) if self.settings.inspection_summary_enabled else ""
        if not summary:
            summary = self.fallback_summary(report)
        report.summary = summary
        await self.store.save(report)
        return summary

    async def model_summary(self, report: InspectionReport) -> str:
        try:
            runnable = build_chat_model(self.settings).with_structured_output(ReportSummary)
            content = json.dumps(
                report.model_dump(mode="json", exclude={"summary"}),
                ensure_ascii=False,
            )
            result = runnable.invoke([
                SystemMessage(content=(
                    "你是运营巡检报告编辑。仅根据给定 JSON 写一段不超过 180 字的简体中文摘要。"
                    "概括异常项、关键数据和建议顺序，不得改变任何数字、风险等级或处理建议，"
                    "不得添加新业务结论、原因推测或执行结果。仅返回 summary 字段。"
                )),
                HumanMessage(content=content),
            ])
            validated = result if isinstance(result, ReportSummary) else ReportSummary.model_validate(result)
            summary = validated.summary.strip()
            return summary if self.valid_summary(report, summary) else ""
        except Exception as error:
            logger.warning("Inspection summary model failed: %s", type(error).__name__)
            return ""

    def valid_summary(self, report: InspectionReport, summary: str) -> bool:
        source_text = json.dumps(report.model_dump(mode="json", exclude={"summary"}), ensure_ascii=False)
        if any(number not in source_text for number in re.findall(r"\d+(?:\.\d+)?", summary)):
            return False
        if report.riskLevel != "NONE" and any(text in summary for text in ("无异常", "全部正常", "一切正常")):
            return False
        return not any(text in summary for text in ("已补货", "已重建", "已审核通过", "已处理完成"))

    def fallback_summary(self, report: InspectionReport) -> str:
        if report.status == "FAILED":
            return "本次巡检未能完成，请检查各业务服务状态后重试。"
        findings = [finding for source in report.sources for finding in source.findings]
        if not findings:
            if report.status == "PARTIAL":
                return "巡检部分完成，有数据项暂不可用，其余项目暂未发现异常。"
            return "本次巡检完成，暂未发现库存、售后或搜索异常。"
        highlights = "；".join(finding.title for finding in findings[:2])
        summary = f"本次巡检发现 {len(findings)} 项需关注事项，优先关注：{highlights}。{findings[0].recommendation}"
        if report.status == "PARTIAL":
            summary += "另有数据项暂不可用。"
        return summary
