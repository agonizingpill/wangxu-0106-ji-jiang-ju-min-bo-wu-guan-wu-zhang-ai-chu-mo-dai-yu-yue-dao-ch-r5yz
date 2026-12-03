"""Separate physical occurrence, delayed entry and once-only mature outcomes."""
from runtime.errors import BusinessError

from domain import kit_ledger, visits
from domain.input import code, integer, require_row, transition


def pickup_row(conn,key):
    row=conn.execute("SELECT * FROM kit_pickups WHERE booking=?",(key,)).fetchone()
    return dict(row) if row else None


def returns_row(conn,key):
    row=conn.execute("SELECT * FROM kit_returns WHERE booking=?",(key,)).fetchone()
    return dict(row) if row else None


def store_pickup(conn,data):
    record=visits.booking(conn,code(data,"booking"))
    place=visits.window(conn,record["window"])
    receipt=code(data,"receipt")
    observed=integer(data,"occurred_at")
    filed=integer(data,"filed_at")
    actual=integer(data,"pieces",minimum=1,maximum=30)
    presented=code(data,"kit")
    if presented!=record["kit"]:
        raise BusinessError("Pickup serial does not match the physically reserved touch kit")
    previous=pickup_row(conn,record["code"])
    if previous:
        if (previous["receipt"],previous["occurred_at"],previous["filed_at"],previous["pieces"])==(receipt,observed,filed,actual):
            return {**previous,"replayed":True}
        raise BusinessError("This touch bag already has a different actual pickup occurrence")
    if conn.execute("SELECT 1 FROM attribution_ledgers WHERE window=?",(place["code"],)).fetchone():
        raise BusinessError("Attribution ledger closed before this receipt was entered")
    if not place["opens"]<=observed<place["ends"]:
        raise BusinessError("Pickup must occur inside the reserved site window")
    if not observed<=filed<=place["attribution_cutoff"]:
        raise BusinessError("Delayed evidence must be filed inside the attribution period")
    if record["state"]!="booked" or not visits.visitor(conn,record["visitor"])["approved"]:
        raise BusinessError("This booking is no longer entitled to a physical handover")
    kit_ledger.checkout(conn,record,place,actual)
    conn.execute("INSERT INTO kit_pickups VALUES(?,?,?,?,?)",(record["code"],receipt,observed,filed,actual))
    conn.execute("UPDATE bag_bookings SET state='picked_up' WHERE code=?",(record["code"],))
    transition(conn,record["code"],"bag-picked-up",receipt)
    return {**pickup_row(conn,record["code"]),"replayed":False}


def store_return(conn,data):
    key=code(data,"booking")
    record=visits.booking(conn,key)
    presented=code(data,"kit")
    if presented!=record["kit"]:
        raise BusinessError("Return serial does not match the collected touch kit")
    actual=integer(data,"pieces",maximum=30)
    moment=integer(data,"at")
    original=pickup_row(conn,key)
    if record["state"]!="picked_up" or not original or moment<original["occurred_at"]:
        raise BusinessError("Physical return must follow its single checkout")
    receipt=code(data,"receipt")
    condition=kit_ledger.restore(conn,record,actual,moment)
    conn.execute("INSERT INTO kit_returns VALUES(?,?,?,?,?)",(key,receipt,moment,actual,condition))
    conn.execute("UPDATE bag_bookings SET state='returned' WHERE code=?",(key,))
    transition(conn,key,"bag-returned",receipt)
    return returns_row(conn,key)


def outcomes(conn,key):
    return [dict(row) for row in conn.execute(
        """
        SELECT a.booking,a.outcome,p.receipt,p.occurred_at,p.filed_at
        FROM attribution_outcomes a LEFT JOIN kit_pickups p ON p.booking=a.booking
        WHERE a.ledger=? ORDER BY a.booking
        """,(key,),
    )]


def seal(conn,data):
    key=code(data,"window")
    window=visits.window(conn,key)
    seal_time=integer(data,"as_of")
    if seal_time<=window["attribution_cutoff"]:
        raise BusinessError("Do not call no-shows until the delayed pickup evidence window has closed")
    if conn.execute("SELECT 1 FROM attribution_ledgers WHERE window=?",(key,)).fetchone():
        raise BusinessError("Attribution window is already sealed")
    report=[]
    counts={"missed":0,"picked_up":0,"excluded":0}
    for row in conn.execute("SELECT code, state FROM bag_bookings WHERE window=? ORDER BY code",(key,)):
        if pickup_row(conn,row["code"]):
            result="picked_up"
        elif row["state"] in {"held","withdrawn"}:
            result="excluded"
        else:
            result="missed"
        counts[result]+=1
        report.append((row["code"],key,result))
    ref=code(data,"signature")
    conn.execute("INSERT INTO attribution_ledgers VALUES(?,?,?,?,?,?)",
                 (key,seal_time,ref,counts["missed"]+counts["picked_up"],counts["picked_up"],counts["excluded"]))
    conn.executemany("INSERT INTO attribution_outcomes VALUES(?,?,?)",report)
    conn.execute("UPDATE bag_bookings SET state='expired' WHERE window=? AND state='booked'",(key,))
    transition(conn,key,"attribution-sealed",ref)
    return {"window":key,"sealed_at":seal_time,"outcomes":counts}


def read(conn,data):
    key=code(data,"window")
    head=require_row(conn.execute("SELECT * FROM attribution_ledgers WHERE window=?",(key,)).fetchone(),
                     "Window does not yet have matured attribution")
    return {"attribution":head,"outcomes":outcomes(conn,key)}


def timeline(conn,data):
    key=code(data,"booking")
    record=visits.booking(conn,key)
    actual=pickup_row(conn,key)
    returned=returns_row(conn,key)
    eventual=conn.execute("SELECT * FROM attribution_outcomes WHERE booking=?",(key,)).fetchone()
    events=[]
    if actual:
        events.extend(({"kind":"actual-pickup","at":actual["occurred_at"]},
                       {"kind":"evidence-filed","at":actual["filed_at"]}))
    if returned:
        events.append({"kind":"return","at":returned["returned_at"],"condition":returned["condition"]})
    return {"booking":record["code"],"state":record["state"],"events":sorted(events,key=lambda row:row["at"]),
            "matured":dict(eventual) if eventual else None}


def maturity_report(conn,data):
    key=code(data,"window")
    actual=visits.window(conn,key)
    clock=integer(data,"as_of")
    waiting=0
    recorded=0
    pending=conn.execute("SELECT code,state FROM bag_bookings WHERE window=? ORDER BY code",(key,))
    for row in pending:
        evidence=pickup_row(conn,row["code"])
        if evidence and evidence["filed_at"]<=clock:
            recorded+=1
        elif row["state"] not in {"held","withdrawn"}:
            waiting+=1
    already=conn.execute("SELECT 1 FROM attribution_ledgers WHERE window=?",(key,)).fetchone()
    return {"window":key,"as_of":clock,"eligible_to_seal":clock>actual["attribution_cutoff"] and not already,
            "raw_observed_count":recorded,"possible_delayed":waiting,"cutoff":actual["attribution_cutoff"],
            "sealed":bool(already)}


def delayed_receipts(conn,data):
    key=code(data,"window")
    scope=visits.window(conn,key)
    moment=integer(data,"as_of")
    seen=[]
    for row in conn.execute(
        """
        SELECT k.booking,k.receipt,k.occurred_at,k.filed_at FROM kit_pickups k
        JOIN bag_bookings b ON b.code=k.booking WHERE b.window=? AND k.filed_at<=?
        ORDER BY k.filed_at,k.booking
        """,(key,moment),
    ):
        if row["filed_at"]>scope["ends"]:
            seen.append({**dict(row),"delay_seconds":row["filed_at"]-row["occurred_at"]})
    return {"window":key,"visible_receipts":seen,"cutoff":scope["attribution_cutoff"]}
