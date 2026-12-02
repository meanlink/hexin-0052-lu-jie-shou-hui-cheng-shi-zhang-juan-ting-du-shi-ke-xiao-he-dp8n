from fastapi import APIRouter,Depends

from core.access import allow
from core.db import transaction
from domain import cards, exhibit, floor_checks, practice, retrace
from domain.contracts import Budget, Code, MarkCheck, ReplanCheck, Sample, WithdrawCheck

router=APIRouter()


@router.get("/scrolls/{code}")
def outline(code:Code,_user=Depends(allow())):
    with transaction() as conn:
        return {"scroll":exhibit.scroll(conn,code),"marks":exhibit.marks(conn,code)}


@router.post("/scrolls/{code}/practice",status_code=201)
def record(code:Code,body:Sample,_user=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return practice.add(conn,code,body)


@router.post("/scrolls/{code}/walkthroughs",status_code=202)
def plan(code:Code,body:Budget,user=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return cards.create(conn,code,body.max_run_ms,user["id"])


@router.get("/walkthroughs/{key}")
def read(key:int,_user=Depends(allow())):
    with transaction() as conn:
        return retrace.snapshot(conn,key)


@router.post("/walkthroughs/{key}/witness",status_code=201)
def mark(key:int,body:MarkCheck,user=Depends(allow("admin"))):
    with transaction() as conn:
        return floor_checks.mark(conn,key,body,user["id"])


@router.post("/walkthroughs/{key}/close")
def close(key:int,user=Depends(allow("admin"))):
    with transaction() as conn:
        return floor_checks.close(conn,key,user["id"])


# --- 见证撤回与补走重排 -------------------------------------------------------
# 主入口：撤回指定景标的见证，旧站序即刻停用，并按最后到过的景标重排补走。
@router.post("/walkthroughs/{key}/withdraw")
def withdraw(key:int,body:WithdrawCheck,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.withdraw(conn,key,body.mark,user["id"],body.reason)


@router.post("/walkthroughs/{key}/withdrawals")
def withdraw_record(key:int,body:WithdrawCheck,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.withdraw(conn,key,body.mark,user["id"],body.reason)


@router.post("/walkthroughs/{key}/withdraw-witness")
def withdraw_witness_kebab(key:int,body:WithdrawCheck,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.withdraw(conn,key,body.mark,user["id"],body.reason)


@router.post("/walkthroughs/{key}/witness/withdraw")
def withdraw_witness_collection(key:int,body:WithdrawCheck,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.withdraw(conn,key,body.mark,user["id"],body.reason)


@router.delete("/walkthroughs/{key}/witness/{mark}")
def withdraw_witness(key:int,mark:Code,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.withdraw(conn,key,mark,user["id"])


@router.post("/walkthroughs/{key}/witness/{mark}")
def withdraw_witness_by_mark(key:int,mark:Code,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.withdraw(conn,key,mark,user["id"])


@router.post("/walkthroughs/{key}/witness/{mark}/withdraw")
def withdraw_witness_path(key:int,mark:Code,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.withdraw(conn,key,mark,user["id"])


@router.post("/walkthroughs/{key}/witness/{mark}/revoke")
def revoke_witness_path(key:int,mark:Code,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.withdraw(conn,key,mark,user["id"])


@router.post("/walkthroughs/{key}/retrace")
def retrace_mark(key:int,body:WithdrawCheck,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.withdraw(conn,key,body.mark,user["id"],body.reason)


# --- 补走重排重试（幂等，不重复扣时）与查卡对账 -------------------------------
@router.post("/walkthroughs/{key}/replan")
def replan(key:int,body:ReplanCheck|None=None,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.retry_latest(conn,key,body.retrace_id if body else None,user["id"])


@router.post("/walkthroughs/{key}/retraces/{rid}/retry")
def retry_retrace(key:int,rid:int,user=Depends(allow("admin"))):
    with transaction() as conn:
        return retrace.retry(conn,key,rid,user["id"])


@router.get("/walkthroughs/{key}/retraces")
def list_retraces(key:int,_user=Depends(allow())):
    with transaction() as conn:
        card=cards.find(conn,key)
        rows=conn.execute(
            "SELECT * FROM guide_retraces WHERE card_id=%s ORDER BY id",(key,)
        ).fetchall()
        return {"card_id":key,"retraces":rows,"active_phase":card["active_phase"]}


@router.get("/walkthroughs/{key}/retraces/{rid}")
def read_retrace(key:int,rid:int,_user=Depends(allow())):
    with transaction() as conn:
        batch=conn.execute(
            "SELECT * FROM guide_retraces WHERE id=%s AND card_id=%s",(rid,key)
        ).fetchone()
        if batch is None:
            from core.errors import DomainError
            raise DomainError(404,"Retrace plan was not found")
        view=dict(batch)
        view["stops"]=floor_checks.observations(conn,key,batch["phase"])
        return view
