"""Seed fictional relief bags and aggregated prior closed windows."""
from runtime.errors import BusinessError

from domain import attribution, kit_ledger, redemption_model, reminder_release, visits

SITE="WILLOW-MUSEUM"
WINDOW="WILLOW-30000"
BAGS=("RELIEF-01","RELIEF-02","RELIEF-03","RELIEF-04")
OBSERVATIONS=(
    ("OLD-W0","workday",1800,4200,4,2),("OLD-W1","workday",4500,6900,5,3),
    ("OLD-W2","workday",7000,9600,4,1),("OLD-H0","weekend",7800,10200,4,3),
    ("OLD-H1","weekend",11000,13600,4,3),("OLD-W3","workday",14300,16800,5,2),
)


def seed(conn):
    conn.execute("INSERT OR IGNORE INTO museum_sites VALUES(?,?,?)",(SITE,"柳纹居民博物馆","LU-DESK"))
    for index,name in enumerate(BAGS,1):
        conn.execute(
            "INSERT OR IGNORE INTO touch_kits(code,site,label,pieces,kind) VALUES(?,?,?,?,?)",
            (name,SITE,f"浮雕触摸袋 {index}",6,"relief"),
        )
        conn.execute("INSERT OR IGNORE INTO kit_inspections VALUES(?,?,'ready',50,6)",(f"REF-CLEAN-{index}",name))
    for key,eligible in (("VISITOR-A",1),("VISITOR-B",0),("VISITOR-C",1),("VISITOR-D",1)):
        conn.execute("INSERT OR IGNORE INTO visitor_cards VALUES(?,1,?,?,1)",(key,eligible,f"BOX-{key}" if eligible else None))
    conn.executemany(
        "INSERT OR IGNORE INTO museum_windows VALUES(?,?, 'workday',?,?,?,?)",
        [(WINDOW,SITE,30000,33000,36000,4),("WILLOW-NEXT",SITE,44000,46000,48000,4)],
    )
    for key,kind,opens,ends,booked,picked in OBSERVATIONS:
        conn.execute("INSERT OR IGNORE INTO museum_windows VALUES(?,?,?,?,?,?,8)",(key,SITE,kind,opens,ends,ends+2000))
        conn.execute("INSERT OR IGNORE INTO attribution_ledgers VALUES(?,?,?,?,?,0)",
                     (key,ends+2001,f"SEALED-{key}",booked,picked))
    return {"sites":1,"kits":len(BAGS),"closed_history":len(OBSERVATIONS)}


def booking_form(key="BAG-BOOK-A",person="VISITOR-A",kit="RELIEF-01",requested=24000):
    return {"booking":key,"visitor":person,"window":WINDOW,"kit":kit,"requested":requested}


def pickup_form(key="BAG-BOOK-A",kit="RELIEF-01",receipt="ACTUAL-001",occurrence=30120,filed=34020):
    return {"booking":key,"kit":kit,"receipt":receipt,"occurred_at":occurrence,"filed_at":filed,"pieces":6}


def demo(conn):
    first=visits.allocate(conn,booking_form())
    visits.allocate(conn,booking_form("BAG-BOOK-B","VISITOR-B","RELIEF-02"))
    visits.allocate(conn,booking_form("BAG-BOOK-C","VISITOR-C","RELIEF-03"))
    result=redemption_model.create(conn,{"forecast":"F-01","window":WINDOW,"as_of":26000})
    frost=reminder_release.freeze(conn,{"batch":"R-01","window":WINDOW,"forecast":"F-01","as_of":27000})
    visits.set_visitor(conn,{"visitor":"VISITOR-C","version":1,"approved":True,"reminder_opted":False})
    mailed=reminder_release.release(conn,{"batch":"R-01","as_of":27200,"reference":"QUEUE-OUT"})
    kit_ledger.record_inspection(conn,{"kit":"RELIEF-03","reference":"KIT-WET","pieces":5,"observed":28000,
                                      "version":1,"result":"held"})
    guard=""
    try:
        attribution.seal(conn,{"window":WINDOW,"as_of":35000,"signature":"EARLY-HOLD"})
    except BusinessError as exc:
        guard=str(exc)
    accepted=attribution.store_pickup(conn,pickup_form())
    attribution.store_return(conn,{"booking":first["code"],"kit":"RELIEF-01","at":34200,"pieces":6,"receipt":"RETURNED-A"})
    close=attribution.seal(conn,{"window":WINDOW,"as_of":36500,"signature":"REAL-LEDGER"})
    return {"forecast":result,"reminders":frost,"released":mailed,"early_seal_guard":guard,"delayed_pickup":accepted,
            "attribution":close,"score":redemption_model.scoring(conn,{"forecast":"F-01"})}
