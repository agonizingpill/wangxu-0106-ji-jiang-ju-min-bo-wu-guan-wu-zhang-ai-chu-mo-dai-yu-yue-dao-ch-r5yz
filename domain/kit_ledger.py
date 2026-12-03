"""Keep touch-kit custody and complete-piece sanitation evidence tied to its site."""
from runtime.errors import BusinessError

from domain.input import choice, code, integer, require_row, transition, value

CONDITIONS={"ready","held"}
KIT_TYPES={"relief","pattern"}


def site(conn,key):
    return require_row(conn.execute("SELECT * FROM museum_sites WHERE code=?",(key,)).fetchone(),
                       "Touch kit venue not found")


def kit(conn,key):
    return require_row(conn.execute("SELECT * FROM touch_kits WHERE code=?",(key,)).fetchone(),
                       "Serialized touch kit not found")


def create(conn,data):
    key=code(data,"kit")
    holder=site(conn,code(data,"site"))
    label=value(data,"label",minimum=3)
    kind=choice(data,"kind",KIT_TYPES)
    pieces=integer(data,"pieces",minimum=1,maximum=30)
    conn.execute("INSERT INTO touch_kits(code,site,label,pieces,kind) VALUES(?,?,?,?,?)",
                 (key,holder["code"],label,pieces,kind))
    transition(conn,key,"kit-registered",holder["code"])
    return kit(conn,key)


def record_inspection(conn,data):
    unit=kit(conn,code(data,"kit"))
    marker=code(data,"reference")
    condition=choice(data,"result",CONDITIONS)
    measured=integer(data,"pieces",maximum=30)
    moment=integer(data,"observed")
    expected=integer(data,"version",minimum=1)
    if unit["version"]!=expected:
        raise BusinessError("Kit custody version changed")
    if unit["condition"]=="out":
        raise BusinessError("A checked-out bag must be physically returned before inspection")
    if condition=="ready" and measured!=unit["pieces"]:
        raise BusinessError("Ready state requires the complete tactile piece count")
    previous=conn.execute(
        "SELECT MAX(observed_at) AS stamp FROM kit_inspections WHERE kit=?",(unit["code"],),
    ).fetchone()["stamp"]
    if previous is not None and moment<=previous:
        raise BusinessError("A renewed kit inspection must be later than the last inspection")
    conn.execute("INSERT INTO kit_inspections VALUES(?,?,?,?,?)",
                 (marker,unit["code"],condition,moment,measured))
    conn.execute("UPDATE touch_kits SET version=version+1,condition=? WHERE code=?",(condition,unit["code"]))
    if condition=="held":
        count=conn.execute(
            """
            UPDATE bag_bookings SET state='held' WHERE kit=? AND state='booked'
            AND window IN (SELECT code FROM museum_windows WHERE ends>?)
            """,(unit["code"],moment),
        ).rowcount
    else:
        count=0
    transition(conn,unit["code"],"kit-inspected",condition)
    return {"kit":kit(conn,unit["code"]),"affected_bookings":count,"reference":marker}


def latest(conn,key):
    record=conn.execute(
        "SELECT * FROM kit_inspections WHERE kit=? ORDER BY observed_at DESC,reference LIMIT 1",(key,),
    ).fetchone()
    return dict(record) if record else None


def verify_ready(conn,unit,location):
    if unit["site"]!=location:
        raise BusinessError("The touch kit is shelved at another venue")
    stamp=latest(conn,unit["code"])
    if unit["condition"]!="ready" or not stamp or stamp["result"]!="ready":
        raise BusinessError("A complete inspected touch kit is required")


def list_inventory(conn,data):
    room=site(conn,code(data,"site"))
    stock=[]
    items=conn.execute("SELECT * FROM touch_kits WHERE site=? ORDER BY kind,code",(room["code"],))
    for item in items:
        part=dict(item)
        part["inspection"]=latest(conn,part["code"])
        part["reserved"]=conn.execute(
            "SELECT COUNT(*) AS n FROM bag_bookings WHERE kit=? AND state='booked'",(part["code"],),
        ).fetchone()["n"]
        stock.append(part)
    return {"site":room,"inventory":stock}


def active_hold(conn,data):
    unit=kit(conn,code(data,"kit"))
    shipments=[dict(row) for row in conn.execute(
        """
        SELECT b.code,b.state,w.code AS window,w.opens,w.ends
        FROM bag_bookings b JOIN museum_windows w ON w.code=b.window
        WHERE b.kit=? AND b.state IN ('booked','held','picked_up') ORDER BY w.opens,b.code
        """,(unit["code"],),
    )]
    return {"kit":unit["code"],"condition":unit["condition"],"reservations":shipments}


def checkout(conn,record,window,pieces):
    unit=kit(conn,record["kit"])
    verify_ready(conn,unit,window["site"])
    if pieces!=unit["pieces"]:
        raise BusinessError("Actual handover count does not match the inspected touch kit")
    conn.execute("UPDATE touch_kits SET condition='out',version=version+1 WHERE code=?",(unit["code"],))
    transition(conn,unit["code"],"kit-issued",record["code"])
    return unit


def restore(conn,record,actual,stamp):
    unit=kit(conn,record["kit"])
    if unit["condition"]!="out" or actual>unit["pieces"]:
        raise BusinessError("Return count and checkout state do not identify this kit")
    condition="ready" if actual==unit["pieces"] else "held"
    if condition=="held":
        conn.execute(
            """
            UPDATE bag_bookings SET state='held' WHERE kit=? AND state='booked'
            AND window IN (SELECT code FROM museum_windows WHERE ends>?)
            """,(unit["code"],stamp),
        )
    conn.execute("UPDATE touch_kits SET condition=?,version=version+1 WHERE code=?",(condition,unit["code"]))
    conn.execute("INSERT INTO kit_inspections VALUES(?,?,?,?,?)",
                 (f"RETURN-{record['code']}",unit["code"],condition,stamp,actual))
    transition(conn,unit["code"],"kit-returned",condition)
    return condition


def inventory_reconciliation(conn,data):
    window_key=code(data,"window")
    desk=require_row(conn.execute("SELECT * FROM museum_windows WHERE code=?",(window_key,)).fetchone(),
                     "Museum pickup window not found")
    records=conn.execute(
        """
        SELECT k.code,k.condition,k.pieces,b.code AS booking,b.state,r.pieces AS returned
        FROM bag_bookings b JOIN touch_kits k ON k.code=b.kit LEFT JOIN kit_returns r ON r.booking=b.code
        WHERE b.window=? ORDER BY k.code
        """,(window_key,),
    )
    unresolved=[]
    ready=0
    for item in records:
        if item["state"]=="picked_up":
            unresolved.append({"kit":item["code"],"booking":item["booking"],"reason":"awaiting_return"})
        elif item["condition"]=="held":
            unresolved.append({"kit":item["code"],"booking":item["booking"],"reason":"condition_hold"})
        else:
            ready+=1
    return {"site":desk["site"],"window":window_key,"accounted_for":ready,"exceptions":unresolved}
