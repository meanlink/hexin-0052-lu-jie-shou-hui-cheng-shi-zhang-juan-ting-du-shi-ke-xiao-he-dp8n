from core.errors import DomainError
from domain import cards


def observations(conn,key,phase):
    return conn.execute(
        "SELECT g.*,s.position_mm,s.caption_count,s.mandatory,w.actual_ms,w.witness,"
        "w.status AS witness_status,w.phase AS witness_phase "
        "FROM guide_stops g "
        "JOIN stopping_marks s USING(scroll_code,mark) "
        "LEFT JOIN dwell_witnesses w ON w.card_id=g.card_id AND w.phase=g.phase "
        "  AND w.mark=g.mark AND w.status='active' "
        "WHERE g.card_id=%s AND g.phase=%s AND g.active "
        "ORDER BY g.ordinal",(key,phase),
    ).fetchall()


def active_phase(conn,key):
    card=cards.find(conn,key)
    return card["active_phase"] or 1


def mark(conn,key,body,actor):
    card=cards.find(conn,key,lock=True)
    if card["state"]!="ready" or actor==card["author"]:
        raise DomainError(409,"Ready stops need a floor witness independent from the author")
    phase=card["active_phase"] or 1
    stops=observations(conn,key,phase)
    next_stop=next((stop for stop in stops if stop["actual_ms"] is None),None)
    if next_stop is None or next_stop["mark"]!=body.mark:
        raise DomainError(409,"Walkthrough witness must record the next selected mark in order")
    if body.actual_ms < next_stop["dwell_ms"]*0.8:
        raise DomainError(409,"The rehearsal stopped for too little time at this mark")
    return conn.execute(
        "INSERT INTO dwell_witnesses(card_id,phase,mark,actual_ms,witness) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (key,phase,body.mark,body.actual_ms,actor),
    ).fetchone()


def close(conn,key,actor):
    card=cards.find(conn,key,lock=True)
    if card["state"]!="ready" or actor==card["author"]:
        raise DomainError(409,"Only an independent supervisor may close a ready walkthrough")
    # Local import keeps the floor_checks <-> retrace dependency acyclic.
    from domain import retrace
    info=retrace.reconcile(conn,card)
    if not info["all_selected_read"]:
        raise DomainError(409,"Every selected stopping mark requires a witnessed read")
    if not info["mandatory_complete"] or not info["tail_read"]:
        raise DomainError(409,"All required landmarks and the tail chapter must be read before signing")
    if not info["within_window"]:
        raise DomainError(409,"The witnessed guide was longer than its reserved visitor window")
    return conn.execute(
        "UPDATE guide_cards SET state='witnessed',signed_by=%s WHERE id=%s RETURNING *",
        (actor,key),
    ).fetchone()
