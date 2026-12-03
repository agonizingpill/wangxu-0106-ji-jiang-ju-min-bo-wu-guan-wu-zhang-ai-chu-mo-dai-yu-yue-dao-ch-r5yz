"""Freeze opt-in reminder eligibility and revalidate it before handing off a card file."""
from runtime.errors import BusinessError

from domain import kit_ledger, redemption_model, visits
from domain.input import code, integer, require_row, transition

MIN_LEAD=600
SEND_THRESHOLD=.80


def batch(conn,key):
    return require_row(conn.execute("SELECT * FROM reminder_batches WHERE code=?",(key,)).fetchone(),
                       "Touchable kit reminder batch not found")


def eligible(conn,item):
    person=visits.visitor(conn,item["visitor"])
    equipment=kit_ledger.kit(conn,item["kit"])
    if item["state"]!="booked" or not item["entitled"]:
        return None
    if not person["approved"] or not person["reminder_opted"] or not person["reminder_alias"]:
        return None
    if equipment["condition"]!="ready":
        return None
    return person,equipment


def guard_clock(holding,moment):
    if moment>=holding["opens"]-MIN_LEAD:
        raise BusinessError("Freeze or release reminders at least ten minutes before the pickup window")


def freeze(conn,data):
    key=code(data,"batch")
    holding=visits.window(conn,code(data,"window"))
    forecast_key=code(data,"forecast")
    now=integer(data,"as_of")
    guard_clock(holding,now)
    rank=redemption_model.read(conn,forecast_key)["result"]
    if rank["window"]!=holding["code"] or rank["as_of"]>now:
        raise BusinessError("Reminder evidence must match this window and precede freeze")
    live,_=redemption_model.estimate(conn,holding["code"],now)
    if live["fingerprint"]!=rank["fingerprint"]:
        raise BusinessError("Matured history changed; refresh the forecast before freeze")
    if rank["pickup_probability"]>=SEND_THRESHOLD:
        raise BusinessError("This window does not qualify for a targeted reminder")
    conn.execute("INSERT INTO reminder_batches(code,window,forecast,frozen_at) VALUES(?,?,?,?)",
                 (key,holding["code"],forecast_key,now))
    total=0
    for item in conn.execute(
        "SELECT * FROM bag_bookings WHERE window=? AND requested<=? ORDER BY code",(holding["code"],now),
    ):
        if valid:=eligible(conn,dict(item)):
            contact,kit=valid
            conn.execute(
                "INSERT INTO reminder_holds(batch,booking,visitor_version,kit_version) VALUES(?,?,?,?)",
                (key,item["code"],contact["version"],kit["version"]),
            )
            total+=1
    transition(conn,key,"reminders-frozen",str(total))
    return {"batch":key,"window":holding["code"],"eligible":total,"probability":rank["pickup_probability"]}


def members(conn,key):
    return [dict(row) for row in conn.execute(
        "SELECT * FROM reminder_holds WHERE batch=? ORDER BY booking",(key,),
    )]


def current_alias(conn,row):
    item=visits.booking(conn,row["booking"])
    proof=eligible(conn,item)
    if not proof:
        return None
    person,equipment=proof
    if (person["version"],equipment["version"])!=(row["visitor_version"],row["kit_version"]):
        return None
    return person["reminder_alias"]


def release(conn,data):
    current=batch(conn,code(data,"batch"))
    moment=integer(data,"as_of")
    if current["released_at"] is not None or moment<current["frozen_at"]:
        raise BusinessError("Reminder export releases once after the entitlement freeze")
    holding=visits.window(conn,current["window"])
    guard_clock(holding,moment)
    count=0
    blocked=0
    for row in members(conn,current["code"]):
        state="released" if current_alias(conn,row) else "suppressed"
        if state=="released":
            count+=1
        else:
            blocked+=1
        conn.execute(
            "UPDATE reminder_holds SET state=? WHERE batch=? AND booking=?",
            (state,current["code"],row["booking"]),
        )
    reference=code(data,"reference")
    conn.execute("UPDATE reminder_batches SET released_at=?,export_reference=? WHERE code=?",
                 (moment,reference,current["code"]))
    transition(conn,current["code"],"reminder-sheet-released",reference)
    return {"batch":current["code"],"released":count,"suppressed":blocked,"reference":reference}


def sheet(conn,data):
    issued=batch(conn,code(data,"batch"))
    if issued["released_at"] is None:
        raise BusinessError("Frozen membership is awaiting explicit release")
    safe=[]
    withheld=[]
    for row in members(conn,issued["code"]):
        alias=current_alias(conn,row) if row["state"]=="released" else None
        if alias:
            safe.append({"booking":row["booking"],"routing_alias":alias})
        else:
            withheld.append(row["booking"])
    return {"batch":issued["code"],"references":safe,"suppressed":withheld,"export":issued["export_reference"]}


def summaries(conn,data):
    scope=visits.window(conn,code(data,"window"))
    reports=[]
    for line in conn.execute("SELECT * FROM reminder_batches WHERE window=? ORDER BY frozen_at,code",(scope["code"],)):
        member_rows=members(conn,line["code"])
        status="released" if line["released_at"] is not None else "pending"
        counts={state:sum(row["state"]==state for row in member_rows) for state in ("frozen","released","suppressed")}
        reports.append({"batch":line["code"],"state":status,"counts":counts})
    return {"window":scope["code"],"reports":reports}


def suppressed_reasons(conn,data):
    note=batch(conn,code(data,"batch"))
    found=[]
    for row in members(conn,note["code"]):
        record=visits.booking(conn,row["booking"])
        person=visits.visitor(conn,record["visitor"])
        bag=kit_ledger.kit(conn,record["kit"])
        reasons=[]
        if record["state"]!="booked":
            reasons.append("booking_"+record["state"])
        if not person["approved"] or not person["reminder_opted"]:
            reasons.append("opt_in_absent")
        if bag["condition"]!="ready":
            reasons.append("bag_unavailable")
        if person["version"]!=row["visitor_version"] or bag["version"]!=row["kit_version"]:
            reasons.append("entitlement_version_changed")
        if reasons:
            found.append({"booking":record["code"],"reasons":reasons})
    return {"batch":note["code"],"suppression_reasons":found}
