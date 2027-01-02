import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from app.agent import AgentInvocationError
from app.after_sales.models import ALLOWED_RISK_FLAGS, AfterSaleAnalysis, AfterSaleCritic
from app.after_sales.usage import AfterSaleUsageStore, ModelUsageCollector, get_after_sale_usage_store
from app.config import Settings

ALLOWED_EVIDENCE = {
    "afterSale.reason", "afterSale.status", "afterSale.version", "order.status",
    "order.totalAmount", "payment.status", "payment.amount", "history.memberPreviousCount",
    "history.memberRejectedCount", "history.overlappingPendingCount", "policy.recommendation",
    "policy.ruleCodes", "items",
}


class AfterSaleModelService:

    def __init__(self, settings: Settings, usage_store: AfterSaleUsageStore | None = None):
        self.settings = settings
        self.usage_store = usage_store or get_after_sale_usage_store()
        self._model: ChatOpenAI | None = None

    async def initial(self, context: dict[str, Any], previous: dict[str, Any] | None = None, issues: list[str] | None = None) -> AfterSaleAnalysis:
        prompt = (
            "你是商城售后初审员。阅读用户退款理由和真实交易资料，只输出规定 JSON。"
            "负责原因分类、事实一致性、清晰度、风险、审核建议和小总结。"
            "不能修改金额，不能虚构证据，不能声称已退款。质量、少发、错发、损坏等需要证据的情况建议 MANUAL。"
            "只有低风险且事实完整的无理由申请才建议 APPROVE；明确违反规则才建议 REJECT。"
            "证据引用只能使用：" + ", ".join(sorted(ALLOWED_EVIDENCE)) + "。"
            "riskFlags 只能从这个列表选择，不得附加解释、字段值或数字：" + ", ".join(sorted(ALLOWED_RISK_FLAGS)) + "。"
            "小总结中的数字必须来自资料，不得添加资料外数字。"
            "remainingQuantity 表示扣除本次申请后的剩余数量，退完时为 0 是正常结果，不是冲突。"
            "orderStatus=COMPLETED 已表示确认收货，不要仅因 receivedAt 为空而质疑 Java 已确认的状态。"
            "不要评审 policyRecommendation 本身，只分析用户理由和业务事实。"
            "小总结控制在一到两句，只写结论、关键事实和必要风险，不复述流程。"
        )
        payload: dict[str, Any] = {"context": context}
        if previous:
            payload["previousDraft"] = previous
            payload["reviewIssues"] = issues or []
            prompt += "请根据评审意见修改上一稿，解决全部问题。"
        result = await self.invoke(AfterSaleAnalysis, [
            SystemMessage(content=prompt),
            HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
        ])
        analysis = result if isinstance(result, AfterSaleAnalysis) else AfterSaleAnalysis.model_validate(result)
        self.validate_analysis(analysis, context)
        return analysis

    async def evaluate(self, context: dict[str, Any], analysis: AfterSaleAnalysis) -> AfterSaleCritic:
        prompt = (
            "你是售后初审的评审模型，不负责最终审批。检查初审中的事实引用、逻辑、风险和总结质量。"
            "发现无依据断言、事实冲突、遗漏重要风险或总结不清楚时返回 REVISE；无法可靠判断时返回 MANUAL。"
            "只有内容完整且依据充分才返回 PASS。不要给出新的退款金额或执行结论。"
            "扣除本次申请后的 remainingQuantity=0 属于正常退完，COMPLETED 已代表确认收货，不要因此打回。"
            "policyRecommendation 是 Java 规则结果，不是需要评审的风险项。"
            "riskFlags 只允许包含这些固定代码：" + ", ".join(sorted(ALLOWED_RISK_FLAGS)) + "；不接受附加字段名、解释或数字。"
        )
        result = await self.invoke(AfterSaleCritic, [
            SystemMessage(content=prompt),
            HumanMessage(content=json.dumps({"context": context, "draft": analysis.model_dump()}, ensure_ascii=False)),
        ])
        return result if isinstance(result, AfterSaleCritic) else AfterSaleCritic.model_validate(result)

    async def invoke(self, output_type: Any, messages: list[Any]) -> Any:
        usage = ModelUsageCollector()
        try:
            result = await self.model().with_structured_output(output_type).ainvoke(
                messages,
                config={"callbacks": [usage]},
            )
        except Exception:
            await self.usage_store.record(usage, True)
            raise
        await self.usage_store.record(usage, False)
        return result

    def validate_analysis(self, analysis: AfterSaleAnalysis, context: dict[str, Any]) -> None:
        if any(ref not in ALLOWED_EVIDENCE for ref in analysis.evidenceRefs):
            raise ValueError("Unknown evidence reference")
        allowed_numbers = set()
        collect_numbers(context, allowed_numbers)
        for value in re.findall(r"-?\d+(?:\.\d+)?", analysis.summary):
            try:
                if Decimal(value).normalize() not in allowed_numbers:
                    raise ValueError("Summary contains unsupported number")
            except InvalidOperation as error:
                raise ValueError("Invalid summary number") from error

    def model(self) -> ChatOpenAI:
        if self._model is None:
            if not self.settings.aliyun_api_key:
                raise AgentInvocationError("模型访问密钥未配置")
            self._model = ChatOpenAI(
                model=self.settings.openai_model,
                api_key=self.settings.aliyun_api_key,
                base_url=self.settings.openai_base_url,
                temperature=0,
                max_tokens=900,
                timeout=30,
                max_retries=0,
                extra_body={"enable_thinking": False},
            )
        return self._model


def collect_numbers(value: Any, output: set[Decimal]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float, str)):
        try:
            output.add(Decimal(str(value)).normalize())
        except InvalidOperation:
            pass
    elif isinstance(value, dict):
        for item in value.values():
            collect_numbers(item, output)
    elif isinstance(value, list):
        for item in value:
            collect_numbers(item, output)
