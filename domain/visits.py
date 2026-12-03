"""Maintain reminder entitlements and time-bounded physical bag bookings."""
from runtime.errors import BusinessError

from domain import kit_ledger
from domain.input import boolean, choice, code, integer, require_row, transition


def visitor(conn,key):
    return require_row(conn.execute("SELECT * FROM visitor_cards WHERE code=?",(key,)).fetchone(),
                       "Museum booking card not found")


def set_visitor(conn,data):
    key=code(data,"visitor")
    expected=integer(data,"version")
    current=conn.execute("SELECT * FROM visitor_cards WHERE code=?",(key,)).fetchone()
    if expected!=(current["version"] if current else 0):
        raise BusinessError("Visitor entitlement version changed")
    approved=boolean(data,"approved")
    opted=boolean(data,"reminder_opted")
    if opted and not approved:
        raise BusinessError("Reminder permission requires an active museum card")
    alias=code(data,"alias") if opted else None
    conn.execute(
        """
        INSERT INTO visitor_cards VALUES(?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET
          approved=excluded.approved,reminder_opted=excluded.reminder_opted,
          reminder_alias=excluded.reminder_alias,version=excluded.version
        """,(key,approved,opted,alias,expected+1),
    )
    if not approved:
        conn.execute("UPDATE bag_bookings SET state='withdrawn' WHERE visitor=? AND state='booked'",(key,))
    transition(conn,key,"visitor-entitlement",str(expected+1))
    return visitor(conn,key)


def window(conn,key):
    return require_row(conn.execute("SELECT * FROM museum_windows WHERE code=?",(key,)).fetchone(),
                       "Museum pickup window not found")


def create_window(conn,data):
    key=code(data,"window")
    room=kit_ledger.site(conn,code(data,"site"))
    subtype=choice(data,"day_type",{"workday","weekend"})
    opens,end,limit=(integer(data,field) for field in ("opens","ends","attribution_cutoff"))
    if not 900<=end-opens<=14400 or not 900<=limit-end<=259200:
        raise BusinessError("Pickup and delayed recording intervals must both be bounded")
    cap=integer(data,"quiet_capacity",minimum=1,maximum=100)
    conn.execute("INSERT INTO museum_windows VALUES(?,?,?,?,?,?,?)",
                 (key,room["code"],subtype,opens,end,limit,cap))
    return window(conn,key)


def booking(conn,key):
    return require_row(conn.execute("SELECT * FROM bag_bookings WHERE code=?",(key,)).fetchone(),
                       "Touch bag booking not found")


def allocate(conn,data):
    key=code(data,"booking")
    card=visitor(conn,code(data,"visitor"))
    scope=window(conn,code(data,"window"))
    unit=kit_ledger.kit(conn,code(data,"kit"))
    now=integer(data,"requested")
    if not card["approved"]:
        raise BusinessError("A current museum card is required for a touch kit")
    if now>=scope["opens"]:
        raise BusinessError("Reserve the touch bag before the pickup window opens")
    if conn.execute("SELECT 1 FROM attribution_ledgers WHERE window=?",(scope["code"],)).fetchone():
        raise BusinessError("This pickup window has already closed its outcome ledger")
    kit_ledger.verify_ready(conn,unit,scope["site"])
    count=conn.execute(
        "SELECT COUNT(*) AS n FROM bag_bookings WHERE window=? AND state NOT IN ('withdrawn','held')",(scope["code"],),
    ).fetchone()["n"]
    if count>=scope["quiet_capacity"]:
        raise BusinessError("Quiet pickup capacity for this window is full")
    conflict=conn.execute(
        """
        SELECT 1 FROM bag_bookings b JOIN museum_windows w ON w.code=b.window
        WHERE b.kit=? AND b.state='booked' AND w.opens<? AND w.ends>? LIMIT 1
        """,(unit["code"],scope["ends"],scope["opens"]),
    ).fetchone()
    if conflict:
        raise BusinessError("Physical kit already has a reservation in an overlapping window")
    conn.execute(
        "INSERT INTO bag_bookings(code,visitor,window,kit,entitled,requested) VALUES(?,?,?,?,?,?)",
        (key,card["code"],scope["code"],unit["code"],card["approved"],now),
    )
    transition(conn,key,"bag-reserved",unit["code"])
    return booking(conn,key)


def withdraw(conn,data):
    record=booking(conn,code(data,"booking"))
    if record["state"]!="booked":
        raise BusinessError("Only an uncollected active bag booking can be withdrawn")
    scope=window(conn,record["window"])
    moment=integer(data,"at")
    if moment>=scope["ends"]:
        raise BusinessError("Withdrawal window has passed")
    conn.execute("UPDATE bag_bookings SET state='withdrawn' WHERE code=?",(record["code"],))
    transition(conn,record["code"],"booking-withdrawn",scope["code"])
    return booking(conn,record["code"])


def listings(conn,data):
    scope=window(conn,code(data,"window"))
    table=[dict(row) for row in conn.execute(
        """
        SELECT b.code,b.kit,b.state,b.requested,p.occurred_at,p.filed_at,r.returned_at
        FROM bag_bookings b LEFT JOIN kit_pickups p ON p.booking=b.code
        LEFT JOIN kit_returns r ON r.booking=b.code WHERE b.window=? ORDER BY b.requested,b.code
        """,(scope["code"],),
    )]
    counts={}
    for row in table:
        counts[row["state"]]=counts.get(row["state"],0)+1
    return {"window":scope,"bookings":table,"counts":counts}


def preflight(conn,data):
    record=booking(conn,code(data,"booking"))
    scope=window(conn,record["window"])
    person=visitor(conn,record["visitor"])
    part=kit_ledger.kit(conn,record["kit"])
    moment=integer(data,"as_of")
    blockers=[]
    if record["state"]!="booked":
        blockers.append("booking_"+record["state"])
    if not record["entitled"] or not person["approved"]:
        blockers.append("card_entitlement_missing")
    if not scope["opens"]<=moment<scope["ends"]:
        blockers.append("outside_pickup_window")
    if part["condition"]!="ready":
        blockers.append("bag_not_ready")
    return {"booking":record["code"],"kit":part["code"],"pickup_site":scope["site"],
            "clock_window":[scope["opens"],scope["ends"]],"eligible_now":not blockers,"blockers":blockers}


def entitlement_card(conn,data):
    key=code(data,"visitor")
    person=visitor(conn,key)
    outstanding=[dict(row) for row in conn.execute(
        "SELECT code,window,kit,state FROM bag_bookings WHERE visitor=? ORDER BY requested,code",
        (key,),
    )]
    return {"visitor":key,"approved":bool(person["approved"]),"reminder_opted":bool(person["reminder_opted"]),
            "version":person["version"],"bookings":outstanding}
