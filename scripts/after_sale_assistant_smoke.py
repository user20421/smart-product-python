import argparse
import asyncio
import json
import os
import random
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.after_sales.store import AfterSaleReviewStore
from app.config import get_settings

BASE_URL = os.getenv("GATEWAY_BASE_URL", "http://127.0.0.1:8080")
MYSQL_ROOT_PASSWORD = os.getenv("MYSQL_ROOT_PASSWORD", "Root@123456")


def call(method: str, path: str, token: str | None = None, payload: Any = None, timeout: int = 240) -> Any:
    data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    with urlopen(Request(BASE_URL + path, data=data, headers=headers, method=method), timeout=timeout) as response:
        return json.load(response)


def sql(database: str, statement: str) -> str:
    result = subprocess.check_output(
        [
            "docker", "exec", "smart-product-mysql", "mysql", "-uroot",
            f"-p{MYSQL_ROOT_PASSWORD}", "--default-character-set=utf8mb4", "-N", "-B", database, "-e", statement,
        ],
        encoding="utf-8",
        errors="replace",
    )
    return result.strip()


def quote(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def new_id() -> int:
    return 900000000000 + random.randrange(1000000000)


class SmokeFixture:

    def __init__(self, high_amount: bool = False, invalid_quantity: bool = False, reason: str = "不想要了，未拆封，符合无理由退货。"):
        self.high_amount = high_amount
        self.invalid_quantity = invalid_quantity
        self.reason = reason
        self.suffix = uuid.uuid4().hex[:12]
        self.order_id, self.order_item_id, self.payment_id, self.after_sale_item_id, self.after_sale_id, self.flow_id = [
            new_id() for _ in range(6)
        ]
        self.order_no = "ORD-AI-" + self.suffix
        self.after_sale_no = "AS-AI-" + self.suffix
        self.member_id: int | None = None
        self.member_token: str | None = None
        self.stock_id: int | None = None
        self.original_stock: int | None = None
        self.review_id: str | None = None

    def create(self) -> None:
        registered = call("POST", "/api/member/auth/register", payload={
            "username": "aitest" + self.suffix,
            "phone": "139" + str(random.randrange(10000000, 99999999)),
            "nickname": "AI审核测试",
            "password": "Member@123456",
            "confirmPassword": "Member@123456",
        })
        assert registered["code"] == "SUCCESS", registered
        self.member_id = int(registered["data"]["user"]["id"])
        self.member_token = registered["data"]["accessToken"]
        condition = "price>100" if self.high_amount else "price<=100"
        order = "price DESC" if self.high_amount else "price ASC"
        sku = sql("smart_product_catalog", (
            "SELECT id,spu_id,sku_no,sku_name,price FROM product_sku "
            f"WHERE deleted=0 AND status='ENABLED' AND {condition} ORDER BY {order},id LIMIT 1"
        )).split("\t")
        sku_id, spu_id, sku_no, sku_name, price = int(sku[0]), int(sku[1]), sku[2], sku[3], sku[4]
        stock = sql("smart_product_inventory", (
            f"SELECT id,warehouse_id,available_qty FROM inventory_stock WHERE sku_id={sku_id} AND deleted=0 ORDER BY id LIMIT 1"
        )).split("\t")
        self.stock_id, warehouse_id, self.original_stock = int(stock[0]), int(stock[1]), int(stock[2])
        requested_quantity = 2 if self.invalid_quantity else 1
        after_sale_refund = str(float(price) * requested_quantity)
        sql("smart_product_order", "START TRANSACTION;" + "".join([
            f"INSERT INTO order_info (id,order_no,member_id,request_no,status,total_quantity,total_amount,receiver_name,receiver_phone,province,city,district,detail,paid_at,expires_at,created_at,updated_at,created_by,updated_by,version,deleted,received_at) VALUES ({self.order_id},{quote(self.order_no)},{self.member_id},{quote('REQ-' + self.suffix)},'COMPLETED',1,{price},'AI测试','13900000000','浙江省','杭州市','西湖区','AI审核测试',NOW(6),NOW(6),NOW(6),NOW(6),{self.member_id},{self.member_id},0,0,NOW(6));",
            f"INSERT INTO order_item (id,order_id,cart_item_id,sku_id,spu_id,sku_no,sku_name,specs_json,image_url,unit_price,quantity,line_total,created_at) VALUES ({self.order_item_id},{self.order_id},0,{sku_id},{spu_id},{quote(sku_no)},{quote(sku_name)},'[]',NULL,{price},1,{price},NOW(6));",
            f"INSERT INTO payment_record (id,payment_no,order_id,member_id,order_no,request_no,amount,channel,status,created_at) VALUES ({self.payment_id},{quote('PAY-AI-' + self.suffix)},{self.order_id},{self.member_id},{quote(self.order_no)},{quote('PAY-REQ-' + self.suffix)},{price},'SIMULATED','SUCCESS',NOW(6));",
            f"INSERT INTO after_sale (id,after_sale_no,order_id,order_no,member_id,request_no,status,reason,total_quantity,refund_amount,created_at,updated_at,created_by,updated_by,version,deleted) VALUES ({self.after_sale_id},{quote(self.after_sale_no)},{self.order_id},{quote(self.order_no)},{self.member_id},{quote('AS-REQ-' + self.suffix)},'PENDING',{quote(self.reason)},{requested_quantity},{after_sale_refund},NOW(6),NOW(6),{self.member_id},{self.member_id},0,0);",
            f"INSERT INTO after_sale_item (id,after_sale_id,order_item_id,sku_id,quantity,unit_price,refund_amount,created_at) VALUES ({self.after_sale_item_id},{self.after_sale_id},{self.order_item_id},{sku_id},{requested_quantity},{price},{after_sale_refund},NOW(6));",
        ]) + "COMMIT;")
        sql("smart_product_inventory", (
            "INSERT INTO inventory_flow (id,flow_no,request_no,warehouse_id,sku_id,biz_type,operation_type,change_qty,before_qty,after_qty,operator_id,remark,created_at) "
            f"VALUES ({self.flow_id},{quote('FLOW-DEDUCT-' + self.suffix)},{quote(self.order_no)},{warehouse_id},{sku_id},'ORDER','DEDUCT',-1,{self.original_stock + 1},{self.original_stock},{self.member_id},{quote(self.order_no)},NOW(6));"
        ))

    def make_oldest(self) -> None:
        sql("smart_product_order", f"UPDATE after_sale SET created_at='2000-01-01 00:00:00' WHERE id={self.after_sale_id};")

    def review(self, admin_token: str) -> dict[str, Any]:
        body = call("POST", f"/api/admin/after-sales/assistant/{self.after_sale_id}/review", admin_token)
        assert body["code"] == "SUCCESS", body
        review = body["data"]
        self.review_id = review["reviewId"]
        print("INITIAL", json.dumps({
            "status": review["status"], "decision": review["decision"], "summary": review["summary"],
            "analysis": review["analysis"], "critic": review["critic"], "round": review["reviewRound"],
        }, ensure_ascii=False))
        return review

    def confirm(self, admin_token: str, decision: str) -> dict[str, Any]:
        assert self.review_id
        review = call("POST", f"/api/admin/after-sales/assistant/reviews/{self.review_id}/confirm?decision={decision}", admin_token)["data"]
        for _ in range(24):
            if review["status"] not in {"EXECUTING", "UNKNOWN"}:
                break
            time.sleep(5)
            review = call("GET", f"/api/admin/after-sales/assistant/reviews/{self.review_id}", admin_token)["data"]
        return review

    def cancel(self, admin_token: str) -> dict[str, Any]:
        assert self.review_id
        return call("POST", f"/api/admin/after-sales/assistant/reviews/{self.review_id}/cancel", admin_token)["data"]

    def audit_statuses(self, admin_token: str) -> list[str]:
        assert self.review_id
        records = call("GET", f"/api/admin/after-sales/assistant/reviews/{self.review_id}/audit", admin_token)["data"]
        return [record["status"] for record in records]

    def stock(self) -> int:
        assert self.stock_id is not None
        return int(sql("smart_product_inventory", f"SELECT available_qty FROM inventory_stock WHERE id={self.stock_id}"))

    def cleanup(self) -> None:
        try:
            sql("smart_product_order", (
                f"DELETE FROM after_sale_review_audit WHERE after_sale_id={self.after_sale_id};"
                f"DELETE FROM after_sale_item WHERE after_sale_id={self.after_sale_id};"
                f"DELETE FROM refund_record WHERE after_sale_id={self.after_sale_id};"
                f"DELETE FROM after_sale WHERE id={self.after_sale_id};"
                f"DELETE FROM payment_record WHERE order_id={self.order_id};"
                f"DELETE FROM order_item WHERE order_id={self.order_id};"
                f"DELETE FROM order_info WHERE id={self.order_id};"
            ))
            if self.stock_id is not None:
                sql("smart_product_inventory", (
                    f"UPDATE inventory_stock SET available_qty={self.original_stock},version=version+1 WHERE id={self.stock_id};"
                    f"DELETE FROM inventory_flow WHERE request_no IN ({quote(self.order_no)},{quote(self.after_sale_no)});"
                ))
            if self.member_id is not None:
                sql("smart_product_member", f"DELETE FROM member_user WHERE id={self.member_id};")
            async def clear_redis():
                store = AfterSaleReviewStore(get_settings())
                keys = [store.sale_key(self.after_sale_id)]
                if self.review_id:
                    keys.append(store.key(self.review_id))
                await store.client.delete(*keys)
                await store.client.aclose()
            asyncio.run(clear_redis())
            if self.member_token:
                try:
                    call("POST", "/api/member/auth/logout", self.member_token)
                except Exception:
                    pass
        except Exception as error:
            print("CLEANUP_ERROR", type(error).__name__, str(error))
            raise


def admin_login() -> str:
    body = call("POST", "/api/auth/login", payload={"username": "admin", "password": "Admin@123456"})
    assert body["code"] == "SUCCESS", body
    return body["data"]["accessToken"]


def settings(admin_token: str) -> dict[str, Any]:
    return call("GET", "/api/admin/after-sales/assistant/settings", admin_token)["data"]


def set_mode(admin_token: str, mode: str) -> None:
    current = settings(admin_token)
    result = call("PUT", "/api/admin/after-sales/assistant/settings", admin_token, {
        "mode": mode,
        "autoApproveMaxAmount": current["autoApproveMaxAmount"],
        "afterSaleMaxAgeDays": current["afterSaleMaxAgeDays"],
        "autoRejectEnabled": current["autoRejectEnabled"],
        "version": current["version"],
    })["data"]
    assert result["mode"] == mode, result


def run_review_only(admin_token: str) -> None:
    original = settings(admin_token)["mode"]
    fixture = SmokeFixture()
    try:
        set_mode(admin_token, "PREVIEW")
        fixture.create()
        review = fixture.review(admin_token)
        assert review["status"] == "WAITING_ADMIN" and review["decision"] == "APPROVE", review
        result = fixture.confirm(admin_token, "APPROVE")
        assert result["status"] == "SUCCEEDED" and result["result"]["status"] == "COMPLETED", result
        assert result["result"]["refundStatus"] == "SUCCESS", result
        assert fixture.stock() == fixture.original_stock + 1
        statuses = fixture.audit_statuses(admin_token)
        assert "WAITING_ADMIN" in statuses and "EXECUTING" in statuses and "SUCCEEDED" in statuses, statuses
        print("PASS review-only approval and audit")
    finally:
        if original != "PREVIEW":
            set_mode(admin_token, original)
        fixture.cleanup()


def run_auto_approve(admin_token: str) -> None:
    original = settings(admin_token)["mode"]
    fixture = SmokeFixture()
    try:
        set_mode(admin_token, "ALL_AUTO")
        fixture.create()
        review = fixture.review(admin_token)
        assert review["status"] == "SUCCEEDED" and review["decision"] == "APPROVE", review
        assert review["attempted"] and review["result"]["refundStatus"] == "SUCCESS", review
        assert fixture.stock() == fixture.original_stock + 1
        print("PASS automatic approval")
    finally:
        if original != "ALL_AUTO":
            set_mode(admin_token, original)
        fixture.cleanup()


def run_auto_reject(admin_token: str) -> None:
    original = settings(admin_token)["mode"]
    fixture = SmokeFixture(invalid_quantity=True)
    try:
        set_mode(admin_token, "SINGLE_AUTO")
        fixture.create()
        review = fixture.review(admin_token)
        assert review["status"] == "SUCCEEDED" and review["decision"] == "REJECT", review
        assert review["result"]["status"] == "REJECTED" and not review["result"]["refundStatus"], review
        assert fixture.stock() == fixture.original_stock
        print("PASS automatic rejection")
    finally:
        if original != "SINGLE_AUTO":
            set_mode(admin_token, original)
        fixture.cleanup()


def run_manual(admin_token: str, high_amount: bool) -> None:
    original = settings(admin_token)["mode"]
    fixture = SmokeFixture(
        high_amount=high_amount,
        reason="商品少发了一件，请核实。" if not high_amount else "不想要了，未拆封，符合无理由退货。",
    )
    try:
        set_mode(admin_token, "SINGLE_AUTO")
        fixture.create()
        review = fixture.review(admin_token)
        assert review["status"] == "WAITING_ADMIN" and review["decision"] == "MANUAL", review
        assert not review["attempted"], review
        cancelled = fixture.cancel(admin_token)
        assert cancelled["status"] == "CANCELLED", cancelled
        assert fixture.stock() == fixture.original_stock
        print("PASS manual routing:", "high amount" if high_amount else "evidence required")
    finally:
        if original != "SINGLE_AUTO":
            set_mode(admin_token, original)
        fixture.cleanup()


def run_disabled(admin_token: str) -> None:
    original = settings(admin_token)["mode"]
    fixture = SmokeFixture()
    try:
        set_mode(admin_token, "DISABLED")
        fixture.create()
        review = fixture.review(admin_token)
        assert review["status"] == "NO_ACTION" and review["decision"] == "NONE", review
        assert not review["attempted"], review
        print("PASS disabled mode")
    finally:
        if original != "DISABLED":
            set_mode(admin_token, original)
        fixture.cleanup()


def run_preview_to_all(admin_token: str) -> None:
    original = settings(admin_token)["mode"]
    fixture = SmokeFixture()
    try:
        set_mode(admin_token, "PREVIEW")
        fixture.create()
        preview = fixture.review(admin_token)
        assert preview["status"] == "WAITING_ADMIN" and preview["decision"] == "APPROVE", preview
        set_mode(admin_token, "ALL_AUTO")
        result = fixture.review(admin_token)
        assert result["reviewId"] == preview["reviewId"], result
        assert result["createdAt"] == preview["createdAt"], result
        assert result["mode"] == "ALL_AUTO" and result["status"] == "SUCCEEDED", result
        assert result["result"]["refundStatus"] == "SUCCESS", result
        print("PASS preview reused by all-auto without another analysis")
    finally:
        if original != "ALL_AUTO":
            set_mode(admin_token, original)
        fixture.cleanup()


OFFLINE_SCHEDULER_CODE = r'''
import asyncio
from app.after_sales.models import AfterSaleAnalysis, AfterSaleCritic
from app.after_sales.scheduler import AfterSaleAutoScheduler
from app.after_sales.service import AfterSaleAssistantService
from app.after_sales.store import AfterSaleReviewStore
from app.config import get_settings

class OfflineModel:
    async def initial(self, context, previous=None, issues=None):
        return AfterSaleAnalysis(reasonCategory='NO_LONGER_NEEDED', consistency='CONSISTENT', clarity='CLEAR', riskFlags=[], suggestedDecision='APPROVE', summary='固定离线初审结果', evidenceRefs=['items'])
    async def evaluate(self, context, analysis):
        return AfterSaleCritic(verdict='PASS', issues=[], summaryQuality='GOOD', rationale='固定离线评审结果')

async def main():
    settings = get_settings().model_copy(update={'after_sale_auto_batch_size': 1})
    service = AfterSaleAssistantService(settings, AfterSaleReviewStore(settings), OfflineModel())
    print(await AfterSaleAutoScheduler(settings, service).run_once())

asyncio.run(main())
'''


def scheduler_quota() -> int:
    async def action():
        store = AfterSaleReviewStore(get_settings())
        try:
            return await store.auto_slots_used()
        finally:
            await store.client.aclose()
    return asyncio.run(action())


def scheduler_review_id(after_sale_id: int) -> str | None:
    async def action():
        store = AfterSaleReviewStore(get_settings())
        try:
            return await store.client.get(store.sale_key(after_sale_id))
        finally:
            await store.client.aclose()
    return asyncio.run(action())


def restore_scheduler_quota(quota_before: int) -> None:
    async def action():
        store = AfterSaleReviewStore(get_settings())
        try:
            current = await store.auto_slots_used()
            if current > quota_before:
                await store.client.decrby(store.daily_auto_key(), current - quota_before)
        finally:
            await store.client.aclose()
    asyncio.run(action())


def run_scheduler_offline(admin_token: str) -> None:
    original = settings(admin_token)["mode"]
    fixture = SmokeFixture()
    quota_before = scheduler_quota()
    try:
        set_mode(admin_token, "PREVIEW")
        fixture.create()
        fixture.make_oldest()
        result = subprocess.check_output([
            "docker", "exec", "smart-product-agent-service", "python", "-c", OFFLINE_SCHEDULER_CODE,
        ], encoding="utf-8", errors="replace", timeout=60).strip()
        assert result == "PROCESSED:1", result
        fixture.review_id = scheduler_review_id(fixture.after_sale_id)
        assert fixture.review_id
        review = call("GET", f"/api/admin/after-sales/assistant/reviews/{fixture.review_id}", admin_token)["data"]
        assert review["status"] == "WAITING_ADMIN" and review["mode"] == "PREVIEW", review
        assert not review["attempted"] and fixture.stock() == fixture.original_stock
        print("PASS real scheduler, MCP, MySQL and Redis with offline model")
    finally:
        if original != "PREVIEW":
            set_mode(admin_token, original)
        if not fixture.review_id:
            fixture.review_id = scheduler_review_id(fixture.after_sale_id)
        fixture.cleanup()
        restore_scheduler_quota(quota_before)


def main() -> None:
    parser = argparse.ArgumentParser(description="智能售后助手真实验收，自动创建并清理隔离业务数据")
    parser.add_argument("scenario", choices=["review-only", "auto-approve", "auto-reject", "high-amount", "evidence", "disabled", "preview-to-all", "scheduler-offline", "all"])
    args = parser.parse_args()
    admin_token = admin_login()
    try:
        if args.scenario in {"review-only", "all"}:
            run_review_only(admin_token)
        if args.scenario in {"auto-approve", "all"}:
            run_auto_approve(admin_token)
        if args.scenario in {"auto-reject", "all"}:
            run_auto_reject(admin_token)
        if args.scenario in {"high-amount", "all"}:
            run_manual(admin_token, high_amount=True)
        if args.scenario in {"evidence", "all"}:
            run_manual(admin_token, high_amount=False)
        if args.scenario in {"disabled", "all"}:
            run_disabled(admin_token)
        if args.scenario == "preview-to-all":
            run_preview_to_all(admin_token)
        if args.scenario in {"scheduler-offline", "all"}:
            run_scheduler_offline(admin_token)
    finally:
        try:
            call("POST", "/api/auth/logout", admin_token)
        except Exception:
            pass


if __name__ == "__main__":
    main()
