"""刊印签发与水资源公报核销的协同规则。

资料整编按卷单分件签发档案，签发即生成刊印交付回执（正式引用凭据）；
水资源公报开始编制时按回执逐件核销进卷资料：

- 已交付件逐件采用，不必等待全卷通过；
- 退修件列入补件待办，退修原因随卷单号保留备查；
- 未签发件登记核销请求，等整编员签发后回执自动交付公报。

同一（测站名称, 提交批次）只采纳一个刊印件；该次采用闭环后迟到的补页
不再自动补进，留在本卷待补页中，可在整编工作台继续办理。
"""
from __future__ import annotations

from typing import Any

TRACKING_KEYS = ("采用回执", "补件待办", "核销请求")
DELIVERED_STATUSES = ("已签发", "已刊印")


def ensure_tracking(bulletin: dict[str, Any]) -> None:
    for key in TRACKING_KEYS:
        bulletin.setdefault(key, [])


def group_key(piece: dict[str, Any]) -> tuple[str, str]:
    """同一提交的归组键：同站同批次的首印与补页视为同一提交。"""
    return (str(piece.get("测站名称") or ""), str(piece.get("提交批次") or ""))


def is_delivered(piece: dict[str, Any]) -> bool:
    """已签发/已刊印且持有交付回执的件才对公报可用。"""
    return piece.get("status") in DELIVERED_STATUSES and bool(str(piece.get("交付回执") or "").strip())


def pending_pages(pieces: list[dict[str, Any]], volume_no: str | None = None) -> list[dict[str, Any]]:
    """本卷待补页：补页件中尚未被公报采用的（待签发/已签发/已刊印/退修）。"""
    rows = [p for p in pieces if p.get("件别") == "补页" and p.get("status") != "已采用"]
    if volume_no:
        rows = [p for p in rows if p.get("卷单号") == volume_no]
    return rows


def _receipt_entry(piece: dict[str, Any]) -> dict[str, Any]:
    return {
        "刊印件id": piece.get("id"),
        "卷单号": piece.get("卷单号", ""),
        "测站名称": piece.get("测站名称", ""),
        "表件名称": piece.get("表件名称", ""),
        "件别": piece.get("件别", ""),
        "提交批次": piece.get("提交批次", ""),
        "交付回执": piece.get("交付回执", ""),
    }


def refresh_bulletin_note(bulletin: dict[str, Any]) -> None:
    """把核销进度汇总进公报备注，编制列表重新打开即可核对。"""
    base = bulletin.get("备注原文")
    if not base:
        base = str(bulletin.get("备注说明") or "")
        bulletin["备注原文"] = base
    adopted = len(bulletin.get("采用回执", []))
    todos = len(bulletin.get("补件待办", []))
    requests = len(bulletin.get("核销请求", []))
    suffix = f"核销进度：已采用{adopted}件、补件待办{todos}件、待回执{requests}件"
    bulletin["备注说明"] = f"{base}｜{suffix}" if base else suffix


def _adopt(bulletin: dict[str, Any], piece: dict[str, Any]) -> None:
    piece["status"] = "已采用"
    piece["pending"] = False
    piece["abnormal"] = False
    bulletin["采用回执"].append(_receipt_entry(piece))
    key = group_key(piece)
    bulletin["核销请求"] = [
        r for r in bulletin["核销请求"]
        if (str(r.get("测站名称") or ""), str(r.get("提交批次") or "")) != key
    ]
    bulletin["补件待办"] = [
        t for t in bulletin["补件待办"] if t.get("刊印件id") != piece.get("id")
    ]


def sweep_bulletin(
    bulletin: dict[str, Any], pieces: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """开始编制：以刊印交付回执逐件核销进卷资料。

    返回 (本次采用件, 本次补件待办, 本次核销请求)。重复执行幂等：
    已采用的提交批次不再改动，迟到的补页留在本卷待补页继续办理。
    """
    ensure_tracking(bulletin)
    basin = str(bulletin.get("公报范围") or "")
    adopted_groups = {
        (str(r.get("测站名称") or ""), str(r.get("提交批次") or ""))
        for r in bulletin["采用回执"]
    }
    requested_groups = {
        (str(r.get("测站名称") or ""), str(r.get("提交批次") or ""))
        for r in bulletin["核销请求"]
    }
    todo_ids = {t.get("刊印件id") for t in bulletin["补件待办"]}

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for piece in pieces:
        if str(piece.get("所在流域") or "") != basin:
            continue
        groups.setdefault(group_key(piece), []).append(piece)

    adopted_now: list[dict[str, Any]] = []
    todo_now: list[dict[str, Any]] = []
    requested_now: list[dict[str, Any]] = []
    for key, members in groups.items():
        if key in adopted_groups:
            continue  # 该次采用已闭环，同一提交不再纳入第二件
        delivered = [p for p in members if is_delivered(p)]
        if delivered:
            # 同一提交只见一个可采用刊印件：取最新签发的一件
            chosen = max(
                delivered,
                key=lambda p: (str(p.get("签发日期") or ""), int(p.get("id") or 0)),
            )
            _adopt(bulletin, chosen)
            adopted_groups.add(key)
            adopted_now.append(chosen)
            continue
        for piece in members:
            if piece.get("status") == "退修" and piece.get("id") not in todo_ids:
                bulletin["补件待办"].append({
                    "刊印件id": piece.get("id"),
                    "卷单号": piece.get("卷单号", ""),
                    "测站名称": piece.get("测站名称", ""),
                    "表件名称": piece.get("表件名称", ""),
                    "退修原因": piece.get("退修原因", ""),
                })
                todo_ids.add(piece.get("id"))
                todo_now.append(piece)
        if any(p.get("status") == "待签发" for p in members) and key not in requested_groups:
            base = next((p for p in members if p.get("件别") == "首印"), members[0])
            bulletin["核销请求"].append({
                "卷单号": base.get("卷单号", ""),
                "测站名称": base.get("测站名称", ""),
                "提交批次": base.get("提交批次", ""),
                "表件名称": base.get("表件名称", ""),
                "请求说明": "已请求取得正式引用凭据，待刊印交付回执",
            })
            requested_groups.add(key)
            requested_now.append(base)
    if adopted_now or todo_now or requested_now:
        refresh_bulletin_note(bulletin)
    return adopted_now, todo_now, requested_now


def fulfill_requests(piece: dict[str, Any], bulletins: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """签发交付后，把回执交给等待该提交批次的公报；返回采纳本件的公报。"""
    key = group_key(piece)
    basin = str(piece.get("所在流域") or "")
    adopted_by: list[dict[str, Any]] = []
    for bulletin in bulletins:
        if str(bulletin.get("公报范围") or "") != basin:
            continue
        ensure_tracking(bulletin)
        adopted_groups = {
            (str(r.get("测站名称") or ""), str(r.get("提交批次") or ""))
            for r in bulletin["采用回执"]
        }
        if key in adopted_groups:
            continue  # 该次采用已闭环，本件留待下次继续办理
        waiting = any(
            (str(r.get("测站名称") or ""), str(r.get("提交批次") or "")) == key
            for r in bulletin["核销请求"]
        )
        if not waiting:
            continue
        _adopt(bulletin, piece)
        refresh_bulletin_note(bulletin)
        adopted_by.append(bulletin)
    return adopted_by


def mark_returned(
    piece: dict[str, Any], bulletins: list[dict[str, Any]], reason: str
) -> list[dict[str, Any]]:
    """退修：把等待该提交批次的核销请求转为补件待办，退修原因随卷单号保留。"""
    key = group_key(piece)
    basin = str(piece.get("所在流域") or "")
    touched: list[dict[str, Any]] = []
    for bulletin in bulletins:
        if str(bulletin.get("公报范围") or "") != basin:
            continue
        ensure_tracking(bulletin)
        waiting = [
            r for r in bulletin["核销请求"]
            if (str(r.get("测站名称") or ""), str(r.get("提交批次") or "")) == key
        ]
        if not waiting:
            continue
        bulletin["核销请求"] = [
            r for r in bulletin["核销请求"]
            if (str(r.get("测站名称") or ""), str(r.get("提交批次") or "")) != key
        ]
        if all(t.get("刊印件id") != piece.get("id") for t in bulletin["补件待办"]):
            bulletin["补件待办"].append({
                "刊印件id": piece.get("id"),
                "卷单号": piece.get("卷单号", ""),
                "测站名称": piece.get("测站名称", ""),
                "表件名称": piece.get("表件名称", ""),
                "退修原因": reason,
            })
        refresh_bulletin_note(bulletin)
        touched.append(bulletin)
    return touched
