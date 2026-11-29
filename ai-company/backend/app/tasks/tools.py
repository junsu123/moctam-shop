"""Công cụ nội bộ của Task Engine, chạy qua Tool Gateway (Policy Engine + khóa chống trùng + audit) như mọi công cụ khác.

- `task.delegate`: giao việc cho agent khác theo hợp đồng (tiêu chí đo được, ngân sách, hạn chót). Kiểm hợp đồng NGAY khi gọi để
  agent lập lại kế hoạch được; task con được tạo bởi Message Bus từ message `task_request` (id task con định trước).
- `knowledge.share`: gửi ứng viên kiến thức qua Message Bus vào hộp thẩm định; không ghi thẳng vào trí nhớ của ai.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core import db
from app.core.errors import AppError
from app.tools.spec import ToolCtx

NS = uuid.UUID("6f1c2b5e-3a9d-4c7e-9b1a-5d2e8f0a7c41")


class Criterion(BaseModel):
    type: Literal["required_fields", "max_len", "min_len", "contains", "not_contains", "field_in", "min_items", "items_have", "manual"]
    field: str | None = None
    fields: list[str] | None = None
    n: int | None = None
    text: str | list[str] | None = None
    values: list[str] | None = None
    plain: bool | None = None  # min_len/max_len: đo chữ hiển thị, không tính thẻ HTML
    description: str | None = None


class DelegateIn(BaseModel):
    agent: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    title: str = Field(min_length=3, max_length=300)
    description: str = Field(default="", max_length=4000)
    task_type: str = Field(default="generic", pattern=r"^[a-z][a-z0-9_]{1,40}$")
    success_criteria: list[Criterion] = Field(default_factory=list, max_length=10)
    budget_usd: float = Field(gt=0, le=5)
    deadline_hours: float = Field(gt=0, le=720)
    input: dict[str, Any] = Field(default_factory=dict)
    priority: int = Field(default=2, ge=0, le=3)
    after: list[int] = Field(
        default_factory=list,
        max_length=5,
        description="số thứ tự các bước task.delegate TRƯỚC trong cùng kế hoạch mà việc này phải chờ; việc này nhận kết quả của chúng",
    )
    after_tasks: list[str] = Field(default_factory=list, max_length=5, description="runtime tự điền từ `after`, không cần ghi")
    consult: str | None = Field(
        default=None,
        max_length=300,
        description="hỏi ý kiến: câu hỏi chung; các bước cùng `consult` là một phiên, mỗi agent nộp một phương án (option, rationale, "
        "evidence); khác nhau thì Evaluation chấm bằng chứng, không rõ thì bạn quyết",
    )


class DelegateOut(BaseModel):
    task_id: str
    agent: str
    message_id: str


async def allowed_receivers(conn: Any, sender: str) -> list[str]:
    """Giao xuống cấp dưới trực tiếp, hoặc ngang cấp cùng phòng; AI CEO giao được cho mọi agent (AGENT_DESIGN §5)."""
    me = await db.one(conn, "SELECT agent_key, kind, department FROM agents WHERE agent_key = :a", {"a": sender})
    if me is None:
        return []
    rows = await db.all_(
        conn,
        "SELECT a.agent_key FROM agents a JOIN agent_status s ON s.agent_id = a.id WHERE a.agent_key <> :a AND s.state <> 'disabled' "
        "AND (:exec OR a.reports_to = :a OR (a.department = :d AND a.kind = :k)) ORDER BY a.sort_order",
        {"a": sender, "exec": me["kind"] == "executive", "d": me["department"], "k": me["kind"]},
    )
    return [r["agent_key"] for r in rows]


async def delegate(ctx: ToolCtx, inp: DelegateIn) -> DelegateOut:
    try:
        return await _delegate(ctx, inp)
    except AppError as e:  # lỗi hợp đồng: trả mã và lời giải thích để agent lập lại kế hoạch
        from app.tools.gateway import ToolError

        raise ToolError(e.code, e.message) from e


async def _delegate(ctx: ToolCtx, inp: DelegateIn) -> DelegateOut:
    from app.tasks import bus, engine

    if not ctx.task_id:
        raise AppError("TASK_CONTEXT_MISSING", "Chỉ giao việc được từ trong một task.", 422)
    if inp.agent not in await allowed_receivers(ctx.conn, ctx.agent_key):
        raise AppError("DELEGATE_NOT_ALLOWED", f"{ctx.agent_key} không được giao việc cho {inp.agent}.", 403)
    if not inp.success_criteria and not inp.consult:
        raise AppError("TASK_CONTRACT_INVALID", "Giao việc phải có tiêu chí thành công đo được (success_criteria).", 422)
    parent = await engine.get(ctx.conn, ctx.task_id, lock=True)
    after = await _check_after(ctx, inp)
    child_input, reviewer, publish_note = await _publish_rules(ctx, inp, parent)
    criteria = [c.model_dump(exclude_none=True) for c in inp.success_criteria]
    task_type = inp.task_type
    if inp.consult:  # hỏi ý kiến: việc "proposal", không qua review (cấp trên so các phương án rồi quyết)
        from app.tasks import collab

        task_type, criteria = "proposal", [*collab.PROPOSAL_CRITERIA, *criteria]
        child_input = {**child_input, "question": inp.consult}
    deadline = datetime.now(UTC) + timedelta(hours=inp.deadline_hours)
    await engine.check_child(ctx.conn, parent, inp.budget_usd, exclude=str(uuid.uuid5(NS, ctx.idempotency_key)))
    child = str(uuid.uuid5(NS, ctx.idempotency_key))
    await engine.add_dependency(ctx.conn, ctx.task_id, child)
    mid = await bus.send(
        ctx.conn,
        "task_request",
        sender=f"agent:{ctx.agent_key}",
        receiver=f"agent:{inp.agent}",
        task_id=ctx.task_id,
        correlation_id=str(parent["root_id"]),
        key=f"delegate:{ctx.idempotency_key}",
        priority=inp.priority,
        payload={
            "task_id": child,
            "title": inp.title,
            "description": inp.description,
            "task_type": task_type,
            "success_criteria": criteria,
            "budget_usd": inp.budget_usd,
            "deadline": (min(deadline, parent["deadline"]) if parent["deadline"] else deadline).isoformat(),
            "input": child_input,
            "priority": inp.priority,
            "requires_review": not inp.consult,
            "reviewer": None if inp.consult else reviewer,
            "autonomy_max": int(parent["autonomy_max"]),
            "after_tasks": after,
        },
    )
    if inp.consult:
        from app.tasks import collab

        await collab.add_option(ctx.conn, ctx.task_id, str(parent["root_id"]), inp.consult, inp.agent, child)
        publish_note += f' (hỏi ý kiến: "{inp.consult[:80]}")'
    txt = f"Giao cho {inp.agent}: {inp.title}" + (" (làm sau khi việc trước xong)" if after else "") + publish_note
    await engine.log_event(ctx.conn, ctx.task_id, "delegated", txt, agent=ctx.agent_key, data={"child": child, "after": after})
    return DelegateOut(task_id=child, agent=inp.agent, message_id=mid)


PUBLISH_REVIEWER = "marketing_director"  # Q-A1: bài FAQ/blog chỉ được đăng khi Giám đốc Marketing đã review đạt


async def publish_allowed(conn: Any, task: dict[str, Any]) -> tuple[bool, str]:
    """Chuỗi giao việc được đăng bài khi: cấp tự chủ ≥ L3 (site.publish) và việc gốc của Owner không tắt `allow_publish`."""
    if int(task["autonomy_max"]) < 3:
        return False, "cấp tự chủ của việc dưới L3"
    root = await db.one(conn, "SELECT input_data FROM tasks WHERE id = :r", {"r": task["root_id"]})
    if root is not None and (root["input_data"] or {}).get("allow_publish") is False:
        return False, "Owner không cho đăng bài ở mục tiêu này"
    return True, ""


async def _publish_rules(ctx: ToolCtx, inp: DelegateIn, parent: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
    """FAQ/blog có `publish`: người review luôn là Giám đốc Marketing (kể cả khi CEO giao thẳng); việc gốc không cho đăng thì chỉ viết."""
    child_input = dict(inp.input)
    reviewer = f"agent:{ctx.agent_key}"
    if not (inp.task_type in ("faq", "blog") and child_input.get("publish")):
        return child_input, reviewer, ""
    if inp.agent == PUBLISH_REVIEWER:
        raise AppError("DELEGATE_REVIEWER_SELF", "Giám đốc Marketing là người review bài đăng; giao viết cho Nội dung hoặc SEO.", 422)
    ok, why = await publish_allowed(ctx.conn, parent)
    if not ok:
        child_input["publish"] = False
        return child_input, reviewer, f" (chỉ viết, không đăng: {why})"
    return child_input, f"agent:{PUBLISH_REVIEWER}", " (đăng sau khi Giám đốc Marketing review)"


async def _check_after(ctx: ToolCtx, inp: DelegateIn) -> list[str]:
    """Việc nối tiếp (SRS §6.2: SEO → Nội dung): chỉ được chờ việc ANH EM do chính task này giao (đã tạo hoặc đang chờ tạo).

    `after` (số thứ tự bước) do runtime đổi thành `after_tasks`; còn sót `after` chưa đổi được = trỏ sai bước."""
    if len(inp.after_tasks) < len(inp.after):
        raise AppError(
            "DELEGATE_AFTER_INVALID", "`after` phải trỏ tới bước task.delegate đã làm xong TRƯỚC bước này trong cùng kế hoạch.", 422
        )
    deps = list(dict.fromkeys(inp.after_tasks))
    for d in deps:
        try:
            uuid.UUID(d)
        except ValueError:
            raise AppError("DELEGATE_AFTER_INVALID", "Mã việc cần chờ không hợp lệ.", 422) from None
        ok = await db.scalar(
            ctx.conn,
            "SELECT EXISTS (SELECT 1 FROM tasks WHERE id = CAST(:d AS uuid) AND parent_id = CAST(:p AS uuid)) OR EXISTS (SELECT 1 FROM "
            "agent_messages WHERE task_id = CAST(:p AS uuid) AND message_type = 'task_request' AND status <> 'failed' "
            "AND payload->>'task_id' = CAST(:d AS text))",
            {"d": d, "p": ctx.task_id},
        )
        if not ok:
            raise AppError("DELEGATE_AFTER_INVALID", "Chỉ chờ được việc do chính việc này giao đi.", 422)
    return deps


def resolve_after(step_input: dict[str, Any], results: list[dict[str, Any]], step_no: int) -> dict[str, Any]:
    """Runtime: đổi `after: [số bước]` thành mã việc con của các bước giao việc trước đó (tất định, chạy lại cho cùng kết quả)."""
    out = dict(step_input)
    ids = []
    for n in out.get("after") or []:
        if isinstance(n, int) and 1 <= n < step_no and n <= len(results):
            r = results[n - 1]
            if r.get("tool") == "task" and r.get("action") == "delegate" and r.get("status") == "succeeded" and r.get("output"):
                ids.append(str(r["output"]["task_id"]))
    if out.get("after"):
        out["after_tasks"] = ids
    return out


class ShareIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    claim: str = Field(min_length=10, max_length=4000)
    evidence: list[str] = Field(min_length=1, max_length=10)
    target_scope: str = Field(default="company", pattern=r"^(company|dept:[a-z_]+)$")


class ShareOut(BaseModel):
    message_id: str


async def share(ctx: ToolCtx, inp: ShareIn) -> ShareOut:
    from app.tasks import bus

    untrusted = bool(
        ctx.task_id
        and await db.scalar(
            ctx.conn,
            "SELECT EXISTS (SELECT 1 FROM tool_invocations ti WHERE ti.task_id = :t AND ti.status = 'succeeded' "
            "AND (ti.tool_id || '.' || ti.action) = ANY(:u))",
            {"t": ctx.task_id, "u": untrusted_actions()},
        )
    )
    mid = await bus.send(
        ctx.conn,
        "knowledge_sharing",
        sender=f"agent:{ctx.agent_key}",
        receiver="learning_engine",
        task_id=ctx.task_id,
        key=f"share:{ctx.idempotency_key}",
        trust="untrusted" if untrusted else "internal",
        payload=inp.model_dump(),
    )
    return ShareOut(message_id=mid)


def untrusted_actions() -> list[str]:
    from app.tools.spec import REGISTRY

    return [f"{t.id}.{a.name}" for t in REGISTRY.values() for a in t.actions.values() if a.untrusted_output]
