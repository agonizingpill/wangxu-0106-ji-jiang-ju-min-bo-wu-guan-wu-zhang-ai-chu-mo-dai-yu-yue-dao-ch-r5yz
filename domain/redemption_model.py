"""Estimate distinct venue-day pickup distributions with Beta-binomial updating."""
from hashlib import sha256
import json
from math import exp, lgamma

from runtime.dispatch import canonical
from runtime.errors import BusinessError

from domain.input import code, integer, require_row
from domain.visits import window

ALPHA=2.0
BETA=2.0


def history(conn,holding,as_of):
    records=[dict(row) for row in conn.execute(
        """
        SELECT w.code,w.day_type,w.ends,a.sealed_at,a.booked_count,a.collected_count
        FROM attribution_ledgers a JOIN museum_windows w ON w.code=a.window
        WHERE w.site=? AND w.code<>? AND w.ends<? AND a.sealed_at<=? AND a.booked_count>0
        ORDER BY w.ends DESC,w.code LIMIT 28
        """,(holding["site"],holding["code"],holding["opens"],as_of),
    )]
    preferred=[row for row in records if row["day_type"]==holding["day_type"]]
    if len(preferred)>=3 and sum(row["booked_count"] for row in preferred)>=8:
        return preferred,"venue_day"
    if len(records)>=3 and sum(row["booked_count"] for row in records)>=8:
        return records,"venue_only"
    return [],"cold_prior"


def parameters(previous):
    eligible=sum(row["booked_count"] for row in previous)
    picked=sum(row["collected_count"] for row in previous)
    return ALPHA+picked,BETA+eligible-picked


def beta_log(a,b):
    return lgamma(a)+lgamma(b)-lgamma(a+b)


def probability_curve(n,alpha,beta):
    base=beta_log(alpha,beta)
    probs=[]
    for count in range(n+1):
        combinations=lgamma(n+1)-lgamma(count+1)-lgamma(n-count+1)
        value=exp(combinations+beta_log(count+alpha,n-count+beta)-base)
        probs.append(value)
    scale=sum(probs)
    return [value/scale for value in probs]


def quantile(curve, probability):
    cdf=0.0
    for count,value in enumerate(curve):
        cdf+=value
        if cdf>=probability:
            return count
    return len(curve)-1


def estimate(conn,code_value,as_of):
    holding=window(conn,code_value)
    if as_of>=holding["opens"]:
        raise BusinessError("Venue pickup forecast must be prepared before the window opens")
    observations,scope=history(conn,holding,as_of)
    a,b=parameters(observations)
    count=conn.execute(
        "SELECT COUNT(*) AS n FROM bag_bookings WHERE window=? AND state='booked'",(code_value,),
    ).fetchone()["n"]
    curve=probability_curve(count,a,b)
    evidence=sha256(canonical(observations).encode()).hexdigest()
    report={
        "window":code_value,"as_of":as_of,"prior_scope":scope,
        "posterior_alpha":a,"posterior_beta":b,"pickup_probability":round(a/(a+b),7),
        "booked":count,"pickup_quantiles":[quantile(curve,.2),quantile(curve,.5),quantile(curve,.8)],
        "history_windows":len(observations),"known_bookings":int(a+b-ALPHA-BETA),
        "fingerprint":evidence,"method":"venue_day_beta_binomial",
    }
    return report,observations


def create(conn,data):
    key=code(data,"forecast")
    code_value=code(data,"window")
    as_of=integer(data,"as_of")
    report,source=estimate(conn,code_value,as_of)
    conn.execute("INSERT INTO forecast_cards VALUES(?,?,?,?,?)",
                 (key,code_value,as_of,canonical(source),canonical(report)))
    return {"forecast":key,**report}


def read(conn,key):
    item=require_row(conn.execute("SELECT * FROM forecast_cards WHERE code=?",(key,)).fetchone(),
                     "Venue redemption forecast not found")
    return {"forecast":key,"result":json.loads(item["result"]),"history":json.loads(item["history"])}


def validation(conn,data):
    report=read(conn,code(data,"forecast"))
    live,_=estimate(conn,report["result"]["window"],integer(data,"as_of"))
    return {"forecast":report["forecast"],"history_current":live["fingerprint"]==report["result"]["fingerprint"],
            "booking_count_at_issue":report["result"]["booked"],"current_booking_count":live["booked"],
            "probability_now":live["pickup_probability"]}


def scoring(conn,data):
    data_set=read(conn,code(data,"forecast"))
    model=data_set["result"]
    target=require_row(conn.execute("SELECT * FROM attribution_ledgers WHERE window=?",(model["window"],)).fetchone(),
                       "Wait until the window actually matures before checking forecast performance")
    amount=target["booked_count"]
    successes=target["collected_count"]
    if not amount:
        return {"status":"unscorable","reason":"no_entitled_outcome"}
    expected=model["pickup_probability"]
    loss=(successes*(1-expected)**2+(amount-successes)*expected**2)/amount
    return {"forecast":data_set["forecast"],"window":model["window"],"actual_eligible":amount,
            "actual_pickup":successes,"forecast_probability":expected,"brier":round(loss,7)}


def coverage(conn,data):
    include=window(conn,code(data,"window"))
    moment=integer(data,"as_of")
    samples,scope=history(conn,include,moment)
    by_type={}
    for sample in samples:
        target=by_type.setdefault(sample["day_type"],{"windows":0,"eligible":0,"pickups":0})
        target["windows"]+=1
        target["eligible"]+=sample["booked_count"]
        target["pickups"]+=sample["collected_count"]
    a,b=parameters(samples)
    return {"site":include["site"],"basis":scope,"coverage":by_type,
            "prior_weight":ALPHA+BETA,"posterior_count":a+b}


def capacity_options(conn,data):
    key=code(data,"window")
    scope=window(conn,key)
    estimate_now,_=estimate(conn,key,integer(data,"as_of"))
    extra=integer(data,"additional",maximum=scope["quiet_capacity"])
    expected=estimate_now["booked"]+extra
    capacity=scope["quiet_capacity"]
    if expected>capacity:
        raise BusinessError("Projected reservation count exceeds this quiet reception's declared capacity")
    weights=probability_curve(expected,estimate_now["posterior_alpha"],estimate_now["posterior_beta"])
    expected_pickups=sum(i*p for i,p in enumerate(weights))
    likely_queue=quantile(weights,.95)
    return {
        "window":key,"total_hypothetical_bookings":expected,"new_bookings":extra,
        "expected_pickups":round(expected_pickups,5),"staff_for_at_least":likely_queue,
        "no_pickup_probability":round(weights[0],6),"hard_capacity":capacity,
    }
