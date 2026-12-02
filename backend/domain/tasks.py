from core.errors import DomainError
from domain.planning import plan
from domain.retrace import execute_retrace


def run(conn,kind,payload):
    if kind=="scroll-walkthrough":
        return plan(conn,payload["card_id"])
    if kind=="scroll-retrace":
        return execute_retrace(conn,payload["retrace_id"])
    raise DomainError(400,"Unsupported scroll task")
