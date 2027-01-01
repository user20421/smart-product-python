import asyncio
import logging
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

from app.config import Settings, get_settings
from app.ops_inspection.mcp import McpInspectionClient
from app.ops_inspection.models import Finding, InspectionReport, SourceReport
from app.ops_inspection.store import get_report_store
from app.ops_inspection.summary import InspectionSummaryService

logger = logging.getLogger("smart_product_python.inspection")
SEVERITY_ORDER = {"INFO": 1, "WARNING": 2, "CRITICAL": 3}


class InspectionService:

    def __init__(self, settings: Settings):
        self.settings = settings
        self.store = get_report_store()
        self.summary_service = InspectionSummaryService(settings, self.store)
        self.locks: dict[int, asyncio.Lock] = {}

    def lock_for(self, admin_id: int) -> asyncio.Lock:
        if admin_id not in self.locks:
            self.locks[admin_id] = asyncio.Lock()
        return self.locks[admin_id]

    async def run(self, admin_id: int, include_summary: bool = False) -> InspectionReport:
        async with self.lock_for(admin_id):
            client = McpInspectionClient(self.settings, admin_id)
            sources = await asyncio.gather(
                self.inspect_source("inventory", client, "inventoryRisks", {"days": 7, "limit": 5}),
                self.inspect_source("afterSale", client, "afterSaleBacklog", {"staleHours": 24, "limit": 5}),
                self.inspect_source("search", client, "searchConsistency", {}),
            )
            succeeded = sum(source.status == "SUCCESS" for source in sources)
            status = "SUCCESS" if succeeded == len(sources) else "PARTIAL" if succeeded else "FAILED"
            highest = max(
                (finding.severity for source in sources for finding in source.findings),
                key=SEVERITY_ORDER.get,
                default=None,
            )
            report = InspectionReport(
                status=status,
                riskLevel=highest or "NONE",
                generatedAt=datetime.now(timezone.utc).isoformat(),
                requestedBy=admin_id,
                sources=sources,
            )
            await self.store.save(report)
            if include_summary:
                await self.summary_service.summarize(report)
            return report

    async def latest(self, admin_id: int) -> InspectionReport | None:
        async with self.lock_for(admin_id):
            report = await self.store.latest(admin_id)
            if report is None:
                return None
            await self.summary_service.summarize(report)
            return report

    async def inspect_source(
        self,
        source: str,
        client: McpInspectionClient,
        tool: str,
        arguments: dict[str, Any],
    ) -> SourceReport:
        try:
            payload = await client.call_tool(tool, arguments)
        except Exception as error:
            logger.warning("Inspection source %s failed: %s", source, type(error).__name__)
            return SourceReport(source=source, status="FAILED", error="该项数据暂时不可用")
        return SourceReport(source=source, status="SUCCESS", findings=self.findings(source, payload))

    def findings(self, source: str, payload: dict[str, Any]) -> list[Finding]:
        if source == "inventory":
            return self.inventory_findings(payload)
        if source == "afterSale":
            return self.after_sale_findings(payload)
        if source == "search":
            return self.search_findings(payload)
        return []

    def inventory_findings(self, payload: dict[str, Any]) -> list[Finding]:
        findings = []
        for item in payload.get("records", []):
            coverage = float(item.get("coverageDays", 0))
            severity = "CRITICAL" if coverage <= 2 else "WARNING"
            sku_id = item["skuId"]
            findings.append(Finding(
                id=f"inventory:{item['warehouseId']}:{sku_id}",
                type="INVENTORY_RISK",
                severity=severity,
                title=f"SKU {sku_id} 预计还可销售 {coverage} 天",
                evidence=item,
                recommendation=(
                    f"建议补货 {item.get('recommendedQty', 0)} 件；确认前请再次核对近期消耗。"
                    if item.get("recommendedQty", 0) > 0
                    else "请核对库存和近期出库记录。"
                ),
            ))
        return findings

    def after_sale_findings(self, payload: dict[str, Any]) -> list[Finding]:
        pending = payload.get("pendingCount", 0)
        if pending == 0:
            return []
        oldest = payload.get("oldestPendingHours", 0)
        return [Finding(
            id="after-sale:backlog",
            type="AFTER_SALE_BACKLOG",
            severity="CRITICAL" if oldest >= 48 else "WARNING",
            title=f"{pending} 笔售后待审核，最久等待 {oldest} 小时",
            evidence=payload,
            recommendation="请先到售后审核页面处理等待时间最长的申请。",
        )]

    def search_findings(self, payload: dict[str, Any]) -> list[Finding]:
        difference = payload.get("difference", 0)
        pending = payload.get("outboxPendingCount", 0)
        sample_mismatches = payload.get("sampleMismatchCount", 0)
        if difference == 0 and pending == 0 and sample_mismatches == 0:
            return []
        if pending > 0:
            return [Finding(
                id="search:syncing",
                type="SEARCH_SYNCING",
                severity="INFO",
                title=f"搜索仍有 {pending} 条商品事件等待同步",
                evidence=payload,
                recommendation="先等待 Outbox 和消费队列追平，再判断是否需要重建索引。",
            )]
        details = []
        if difference != 0:
            details.append(f"文档数相差 {abs(difference)} 条")
        if sample_mismatches > 0:
            details.append(f"抽样发现 {sample_mismatches} 项内容或版本不一致")
        return [Finding(
            id="search:inconsistent",
            type="SEARCH_INCONSISTENT",
            severity="WARNING",
            title="MySQL 与 ES " + "，".join(details),
            evidence=payload,
            recommendation="确认同步状态后，再决定是否执行全量索引重建。",
        )]


@lru_cache
def get_inspection_service() -> InspectionService:
    return InspectionService(get_settings())
