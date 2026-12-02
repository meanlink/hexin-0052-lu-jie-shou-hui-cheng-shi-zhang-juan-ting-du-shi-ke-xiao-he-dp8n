from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import cards, floor_checks, timing

MOVEMENT_MS_PER_MM = 3


def _marks(conn, code):
    return conn.execute(
        "SELECT * FROM stopping_marks WHERE scroll_code=%s ORDER BY position_mm", (code,)
    ).fetchall()


def reconcile(conn, card):
    """Coverage and shared-window accounting for the card's current station lineage."""
    key = card["id"]
    phase = card["active_phase"] or 1
    active_stops = floor_checks.observations(conn, key, phase)
    marks = _marks(conn, card["scroll_code"])
    mandatory = [m["mark"] for m in marks if m["mandatory"]]
    tail = max(marks, key=lambda m: m["position_mm"]) if marks else None
    tail_mark = tail["mark"] if tail else None

    active_witnesses = conn.execute(
        "SELECT phase, mark, actual_ms FROM dwell_witnesses "
        "WHERE card_id=%s AND status='active'", (key,)
    ).fetchall()
    read_marks = {row["mark"] for row in active_witnesses}

    all_selected_read = bool(active_stops) and all(
        stop["actual_ms"] is not None for stop in active_stops
    )
    mandatory_read = [mark for mark in mandatory if mark in read_marks]
    mandatory_complete = len(mandatory_read) == len(mandatory)
    tail_read = tail_mark is not None and tail_mark in read_marks

    retraces = conn.execute(
        "SELECT id, phase, state, route_ms, charge_ms, walked_ms "
        "FROM guide_retraces WHERE card_id=%s ORDER BY id", (key,)
    ).fetchall()
    deviations = sum(
        int(stop["actual_ms"]) - int(stop["dwell_ms"])
        for stop in active_stops
        if stop["actual_ms"] is not None
    )
    if not retraces:
        baseline = int(card["total_ms"] or 0)
        witnessed_total = baseline + deviations
        walked_ms = card["walked_ms"]
        supplement_ms = int(card["supplement_ms"] or 0)
        planned_total = witnessed_total
    else:
        latest = retraces[-1]
        walked_ms = int(
            card["walked_ms"]
            if card["walked_ms"] is not None
            else (latest["walked_ms"] or 0)
        )
        route_ms = int(latest["route_ms"] or 0)
        supplement_ms = int(card["supplement_ms"] or 0)
        # walked_ms already books the real dwells of the walked prefix; the retrace
        # route books the card-opening rehearsal estimates for the supplemental
        # read stops, adjusted below by the witnesses actually recorded.
        planned_total = walked_ms + route_ms
        witnessed_total = planned_total + deviations

    window = int(card["max_run_ms"])
    missing = [stop["mark"] for stop in active_stops if stop["actual_ms"] is None]
    for mark in mandatory:
        if mark not in read_marks and mark not in missing:
            missing.append(mark)
    if tail_mark and not tail_read and tail_mark not in missing:
        missing.append(tail_mark)

    within_window = witnessed_total <= window
    ready_to_sign = (
        card["state"] == "ready"
        and all_selected_read
        and mandatory_complete
        and tail_read
        and within_window
    )
    return {
        "phase": phase,
        "active_stop_count": len(active_stops),
        "all_selected_read": all_selected_read,
        "mandatory_marks": mandatory,
        "mandatory_read": mandatory_read,
        "mandatory_complete": mandatory_complete,
        "tail_mark": tail_mark,
        "tail_read": tail_read,
        "read_marks": sorted(read_marks),
        "window_ms": window,
        "walked_ms": walked_ms,
        "supplement_ms": supplement_ms,
        "planned_total_ms": planned_total,
        "witnessed_total_ms": witnessed_total,
        "remaining_ms": window - witnessed_total,
        "within_window": within_window,
        "ready_to_sign": ready_to_sign,
        "missing": missing,
    }


def execute_retrace(conn, retrace_id):
    """Persist a retrace batch's stop sequence and charge.

    Idempotent: an already ready batch is returned as-is and never inserts a
    second stop sequence or charges time twice. A held batch keeps its zero
    charge and can be retried once the window situation changes.
    """
    batch = conn.execute(
        "SELECT * FROM guide_retraces WHERE id=%s FOR UPDATE", (retrace_id,)
    ).fetchone()
    if batch is None:
        raise DomainError(404, "Retrace plan was not found")
    key = batch["card_id"]
    card = cards.find(conn, key, lock=True)
    spec = batch["route_spec"] or []

    existing = conn.execute(
        "SELECT ordinal FROM guide_stops WHERE card_id=%s AND phase=%s",
        (key, batch["phase"]),
    ).fetchall()
    if not existing:
        for step in spec:
            conn.execute(
                "INSERT INTO guide_stops("
                "card_id,scroll_code,mark,phase,ordinal,dwell_ms,arrival_ms,active,leg"
                ") VALUES (%s,%s,%s,%s,%s,%s,%s,true,'retrace')",
                (
                    key, card["scroll_code"], step["mark"], batch["phase"],
                    step["ordinal"], step["dwell_ms"], step["arrival_ms"],
                ),
            )

    required = int(batch["walked_ms"] or 0) + int(batch["route_ms"] or 0)
    if required <= int(card["max_run_ms"]):
        if int(batch["charge_ms"] or 0) == 0:
            conn.execute(
                "UPDATE guide_retraces SET state='ready', charge_ms=%s, attempt=attempt+1, "
                "completed_at=now(), error=NULL WHERE id=%s",
                (batch["route_ms"], retrace_id),
            )
            conn.execute(
                "UPDATE guide_cards SET state='ready', active_phase=%s, walked_ms=%s, "
                "supplement_ms=%s, total_ms=%s, blocker=NULL WHERE id=%s",
                (
                    batch["phase"], batch["walked_ms"], batch["route_ms"],
                    required, key,
                ),
            )
        else:
            conn.execute(
                "UPDATE guide_retraces SET state='ready', completed_at=now() WHERE id=%s",
                (retrace_id,),
            )
        state = "ready"
    else:
        # 余时不够：暂扣补走批次与卡片，不扣时、不签发。
        conn.execute(
            "UPDATE guide_retraces SET state='held', attempt=attempt+1, "
            "completed_at=now(), error='insufficient_remaining_time' WHERE id=%s",
            (retrace_id,),
        )
        conn.execute(
            "UPDATE guide_cards SET state='held', active_phase=%s, walked_ms=%s, "
            "blocker='insufficient_remaining_time' WHERE id=%s",
            (batch["phase"], batch["walked_ms"], key),
        )
        state = "held"

    return {
        "retrace_id": retrace_id,
        "phase": batch["phase"],
        "state": state,
        "route_ms": batch["route_ms"],
        "charge_ms": batch["route_ms"] if state == "ready" else 0,
        "walked_ms": batch["walked_ms"],
        "projected_total_ms": required,
        "stops": floor_checks.observations(conn, key, batch["phase"]),
    }


def withdraw(conn, key, mark_code, actor, reason=None):
    """Withdraw one active witness and arrange the supplemental retrace walk."""
    card = cards.find(conn, key, lock=True)
    if card["state"] != "ready":
        raise DomainError(409, "A witness can only be withdrawn before the card is signed")
    if actor == card["author"]:
        raise DomainError(409, "Withdrawal needs a supervisor independent from the author")

    phase = card["active_phase"] or 1
    stops = floor_checks.observations(conn, key, phase)
    target = next((stop for stop in stops if stop["mark"] == mark_code), None)
    if target is None:
        raise DomainError(404, "The mark is not part of the active stop sequence")

    witness = conn.execute(
        "SELECT * FROM dwell_witnesses "
        "WHERE card_id=%s AND phase=%s AND mark=%s AND status='active' FOR UPDATE",
        (key, phase, mark_code),
    ).fetchone()
    if witness is None:
        raise DomainError(409, "There is no active witness for this mark to withdraw")

    # 折返起点＝最后到过的景标：当前批次中序数最大的到达站。被撤回的漏站本身
    # 也算“到过”（只是没有读）；与撤回同时提交且先入账的下一站见证，因卡片行锁
    # 串行化，若先提交则已在本事务可见，起点自然取到它。
    witnessed_ordinals = {
        stop["ordinal"]
        for stop in stops
        if stop["actual_ms"] is not None and stop["mark"] != mark_code
    }
    origin_ordinal = max([int(target["ordinal"]), *witnessed_ordinals])
    origin = next(stop for stop in stops if int(stop["ordinal"]) == origin_ordinal)
    origin_mark = origin["mark"]
    origin_position = int(origin["position_mm"])

    # 已走时间共用原窗口：卷首到折返起点的移动（每毫米 3ms）加上各站有效停留；
    # 被撤回的漏站按零停留计，其补读停留改用开卡时的彩排估算。
    walked_ms = origin_position * MOVEMENT_MS_PER_MM
    for stop in stops:
        if int(stop["ordinal"]) > origin_ordinal:
            continue
        if stop["mark"] == mark_code:
            continue
        if stop["actual_ms"] is not None:
            walked_ms += int(stop["actual_ms"])
        else:
            walked_ms += int(stop["dwell_ms"])

    # 补走读点顺序：先折返到漏站补读（dwell 取开卡彩排估算），再沿长卷方向
    # 补读所有仍无有效见证的后续站（尾章在其中）。
    steps = [(target, int(target["dwell_ms"]))]
    for stop in stops:
        if int(stop["ordinal"]) > int(target["ordinal"]) and stop["actual_ms"] is None:
            steps.append((stop, int(stop["dwell_ms"])))

    parts, route_ms = timing.retrace_stops(origin_position, steps)
    spec = [
        {
            "mark": mark["mark"],
            "position_mm": int(mark["position_mm"]),
            "dwell_ms": int(dwell),
            "arrival_ms": int(arrival),
            "ordinal": number,
        }
        for number, (mark, arrival, dwell) in enumerate(parts, 1)
    ]
    new_phase = phase + 1
    remaining_ms = int(card["max_run_ms"]) - walked_ms

    # 撤回原见证：行保留并标记 withdrawn，查卡接口可与补走结果对账。
    conn.execute(
        "UPDATE dwell_witnesses SET status='withdrawn', withdrawn_at=now(), withdrawn_by=%s "
        "WHERE card_id=%s AND phase=%s AND mark=%s AND status='active'",
        (actor, key, phase, mark_code),
    )
    withdrawal_id = conn.execute(
        "INSERT INTO witness_withdrawals(card_id,phase,mark,actor,reason,origin_mark) "
        "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
        (key, phase, mark_code, actor, reason, origin_mark),
    ).fetchone()["id"]

    # 撤回即停用旧站序（同事务立即生效，并发请求由卡片行锁串行）。
    conn.execute(
        "UPDATE guide_stops SET active=false WHERE card_id=%s AND phase=%s",
        (key, phase),
    )

    retrace_id = conn.execute(
        "INSERT INTO guide_retraces("
        "card_id,withdrawal_id,phase,missed_mark,origin_mark,state,"
        "route_ms,charge_ms,walked_ms,remaining_ms,route_spec,attempt"
        ") VALUES (%s,%s,%s,%s,%s,'queued',%s,0,%s,%s,%s,0) RETURNING id",
        (
            key, withdrawal_id, new_phase, mark_code, origin_mark,
            route_ms, walked_ms, remaining_ms, Jsonb(spec),
        ),
    ).fetchone()["id"]
    conn.execute(
        "UPDATE witness_withdrawals SET retrace_id=%s WHERE id=%s",
        (retrace_id, withdrawal_id),
    )

    plan = execute_retrace(conn, retrace_id)
    return {
        "withdrawal_id": withdrawal_id,
        "retrace_id": retrace_id,
        "card_id": key,
        "phase": new_phase,
        "mark": mark_code,
        "origin_mark": origin_mark,
        "walked_ms": walked_ms,
        "route_ms": route_ms,
        "remaining_ms": remaining_ms,
        "projected_total_ms": walked_ms + route_ms,
        **plan,
    }


def retry(conn, key, retrace_id, actor=None):
    batch = conn.execute(
        "SELECT * FROM guide_retraces WHERE id=%s AND card_id=%s",
        (retrace_id, key),
    ).fetchone()
    if batch is None:
        raise DomainError(404, "Retrace plan was not found for this walkthrough card")
    card = cards.find(conn, key)
    if card["state"] == "witnessed":
        raise DomainError(409, "The card is already signed; retrace is closed")
    return execute_retrace(conn, retrace_id)


def retry_latest(conn, key, retrace_id=None, actor=None):
    if retrace_id is None:
        batch = conn.execute(
            "SELECT id FROM guide_retraces WHERE card_id=%s ORDER BY id DESC LIMIT 1",
            (key,),
        ).fetchone()
        if batch is None:
            raise DomainError(409, "This card has no supplemental retrace to retry")
        retrace_id = batch["id"]
    return retry(conn, key, retrace_id, actor)


def snapshot(conn, key):
    card = cards.find(conn, key)
    phase = card["active_phase"] or 1
    stops = floor_checks.observations(conn, key, phase)
    witnesses = conn.execute(
        "SELECT w.*, g.ordinal, g.dwell_ms AS stop_dwell_ms, s.position_mm, "
        "s.caption_count, s.mandatory "
        "FROM dwell_witnesses w "
        "JOIN guide_stops g ON g.card_id=w.card_id AND g.phase=w.phase AND g.mark=w.mark "
        "JOIN stopping_marks s ON s.scroll_code=g.scroll_code AND s.mark=g.mark "
        "WHERE w.card_id=%s ORDER BY w.phase, g.ordinal, w.recorded_at",
        (key,),
    ).fetchall()
    withdrawals = conn.execute(
        "SELECT * FROM witness_withdrawals WHERE card_id=%s ORDER BY id", (key,)
    ).fetchall()
    retraces = conn.execute(
        "SELECT * FROM guide_retraces WHERE card_id=%s ORDER BY id", (key,)
    ).fetchall()
    retrace_views = []
    for batch in retraces:
        view = dict(batch)
        view["stops"] = floor_checks.observations(conn, key, batch["phase"])
        retrace_views.append(view)
    return {
        "card": card,
        "stops": stops,
        "witnesses": witnesses,
        "witness_records": witnesses,
        "withdrawals": withdrawals,
        "retraces": retrace_views,
        "retrace": retrace_views[-1] if retrace_views else None,
        "reconciliation": reconcile(conn, card),
    }
