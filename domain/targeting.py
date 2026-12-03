"""Targeted reminder uplift: rank opted-in bookings by gains observed in closed lottery controls.

Only matured (sealed) attribution ledgers are used as evidence. Candidates are stratified
by site, day type and the card's own no-show history. Each stratum reserves a fraction of
its members as an uncontacted lottery control; only strata with a strictly positive uplift
feed the prioritized treatment queue, every other stratum is handled by an auditable
deterministic lottery. A card already held by an active campaign on an overlapping window
is never admitted twice.
"""
from hashlib import sha256

from runtime.errors import BusinessError

from domain import reminder_release, visits
from domain.input import code, integer, require_row, transition

MIN_LEAD = 600
MIN_EVIDENCE_PER_GROUP = 3
MIN_EVIDENCE_STRATUM = 8
BANDS = ("zero", "one", "many")
TREATMENT_ASSIGNMENTS = ("treatment", "lottery")


def campaign(conn, key):
    return require_row(conn.execute("SELECT * FROM target_campaigns WHERE code=?", (key,)).fetchone(),
                       "Targeted reminder campaign not found")


def members(conn, key):
    return [dict(row) for row in conn.execute(
        "SELECT * FROM target_campaign_members WHERE campaign=? ORDER BY priority_rank,lottery_rank,booking", (key,))]


def band(no_show_count):
    if no_show_count <= 0:
        return "zero"
    if no_show_count == 1:
        return "one"
    return "many"


def no_show_count(conn, visitor, before_opens):
    """Count matured no-shows on the card; held/withdrawn cases are excluded, not penalized."""
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM attribution_outcomes o
        JOIN bag_bookings b ON b.code=o.booking
        JOIN museum_windows w ON w.code=b.window
        WHERE b.visitor=? AND o.outcome='missed' AND w.opens<?
        """, (visitor, before_opens),
    ).fetchone()
    return row["n"]


def lottery_token(campaign_key, booking):
    digest = sha256(f"target-lottery:{campaign_key}:{booking}".encode()).hexdigest()
    return int(digest[:12], 16)


def guard_open_window(holding, moment):
    if moment >= holding["opens"] - MIN_LEAD:
        raise BusinessError("Targeted reminder groups must be fixed at least ten minutes before the pickup window")


def overlapping_hold(conn, visitor, holding):
    return conn.execute(
        """
        SELECT m.campaign FROM target_campaign_members m
        JOIN target_campaigns c ON c.code=m.campaign
        JOIN museum_windows w ON w.code=c.window
        WHERE m.visitor=? AND m.state IN ('selected','suppressed','control')
          AND w.opens<? AND w.ends>?
        LIMIT 1
        """, (visitor, holding["ends"], holding["opens"]),
    ).fetchone()


def eligible_bookings(conn, holding, moment):
    """Reuse the reminder freeze entitlement: opt-in, valid card, ready kit, active booking."""
    accepted = []
    rows = conn.execute(
        "SELECT * FROM bag_bookings WHERE window=? AND requested<=? ORDER BY code",
        (holding["code"], moment),
    )
    for item in rows:
        record = dict(item)
        if reminder_release.eligible(conn, record):
            accepted.append(record)
    return accepted


def query_evidence(conn, site, as_of):
    """Live aggregation of every sealed ledger's assigned members, never reading open windows."""
    rows = conn.execute(
        """
        SELECT w.day_type AS day_type, m.no_show_band AS no_show_band,
               m.assignment AS assignment, o.outcome AS outcome
        FROM target_campaign_members m
        JOIN target_campaigns c ON c.code=m.campaign
        JOIN museum_windows w ON w.code=c.window
        JOIN attribution_ledgers l ON l.window=c.window AND l.sealed_at<=?
        JOIN attribution_outcomes o ON o.booking=m.booking
        WHERE w.site=?
        """, (as_of, site),
    ).fetchall()
    totals = {}
    for row in rows:
        key = (row["day_type"], row["no_show_band"])
        bucket = totals.setdefault(key, {"control_n": 0, "control_pickups": 0,
                                         "treatment_n": 0, "treatment_pickups": 0})
        if row["assignment"] == "control":
            bucket["control_n"] += 1
            bucket["control_pickups"] += row["outcome"] == "picked_up"
        elif row["assignment"] in TREATMENT_ASSIGNMENTS:
            bucket["treatment_n"] += 1
            bucket["treatment_pickups"] += row["outcome"] == "picked_up"
    return totals


def stratum_verdict(evidence):
    """Return (basis, uplift) using closed lottery controls; missing groups fall back to lottery."""
    if evidence is None:
        return "insufficient_stratum", None
    control_n = evidence["control_n"]
    treatment_n = evidence["treatment_n"]
    if control_n < MIN_EVIDENCE_PER_GROUP:
        return "insufficient_control", None
    if treatment_n < MIN_EVIDENCE_PER_GROUP or control_n + treatment_n < MIN_EVIDENCE_STRATUM:
        return "insufficient_stratum", None
    control_rate = evidence["control_pickups"] / control_n
    treatment_rate = evidence["treatment_pickups"] / treatment_n
    uplift = round(treatment_rate - control_rate, 7)
    if uplift > 0:
        return "positive_uplift", uplift
    return "no_uplift", uplift


def reserve_count(size, fraction):
    if size <= 1:
        return 0
    reserved = round(size * fraction)
    return max(1, min(reserved, size - 1))


def build_campaign(conn, data):
    key = code(data, "campaign")
    holding = visits.window(conn, code(data, "window"))
    moment = integer(data, "as_of")
    guard_open_window(holding, moment)
    fraction = data.get("reserve_fraction")
    if type(fraction) not in (int, float) or isinstance(fraction, bool) or not 0.0 < float(fraction) <= 0.5:
        raise BusinessError("reserve_fraction must be a number greater than 0 and at most 0.5", 400)
    fraction = round(float(fraction), 4)
    if conn.execute("SELECT 1 FROM target_campaigns WHERE window=?", (holding["code"],)).fetchone():
        raise BusinessError("This window already has a targeted reminder campaign")
    candidates = eligible_bookings(conn, holding, moment)
    if not candidates:
        raise BusinessError("No reminder-eligible booking can join this campaign")
    raw_slots = integer(data, "slots", minimum=1)
    # All group decisions and slot occupation land in this one transaction.
    evidence_totals = query_evidence(conn, holding["site"], moment)
    strata = {}
    rejected = []
    admitted = set()
    for record in candidates:
        clash = overlapping_hold(conn, record["visitor"], holding)
        if clash:
            rejected.append({"booking": record["code"], "reason": "card_active_in_overlapping_window",
                             "existing_campaign": clash["campaign"]})
            continue
        count = no_show_count(conn, record["visitor"], holding["opens"])
        label = band(count)
        strata.setdefault((holding["day_type"], label), []).append((record, count))
        admitted.add(record["code"])
    if not admitted:
        raise BusinessError("Every eligible card already holds a place in an overlapping campaign")
    if raw_slots > len(admitted):
        raise BusinessError(f"slots must not exceed the {len(admitted)} admitted reminder candidates", 400)
    slots = raw_slots

    planned = []
    for (day_type, label), entries in sorted(strata.items()):
        stratum_key = f"{holding['site']}|{day_type}|{label}"
        bucket = evidence_totals.get((day_type, label))
        evidence = None
        if bucket is not None:
            evidence = {"control_n": bucket["control_n"], "control_pickups": bucket["control_pickups"],
                        "treatment_n": bucket["treatment_n"], "treatment_pickups": bucket["treatment_pickups"]}
        basis, uplift = stratum_verdict(evidence)
        ordered = sorted(entries, key=lambda pair: (lottery_token(key, pair[0]["code"]), pair[0]["code"]))
        size = len(ordered)
        reserved = reserve_count(size, fraction)
        controls = ordered[:reserved]
        pool = ordered[reserved:]
        for record, count in controls:
            planned.append({"booking": record, "day_type": day_type, "band": label, "count": count,
                            "stratum": stratum_key, "assignment": "control", "basis": basis,
                            "uplift": uplift, "rank": lottery_token(key, record["code"])})
        for record, count in pool:
            assignment = "treatment" if basis == "positive_uplift" else "lottery"
            planned.append({"booking": record, "day_type": day_type, "band": label, "count": count,
                            "stratum": stratum_key, "assignment": assignment, "basis": basis,
                            "uplift": uplift, "rank": lottery_token(key, record["code"])})

    treatments = [item for item in planned if item["assignment"] == "treatment"]
    lotteries = [item for item in planned if item["assignment"] == "lottery"]
    treatments.sort(key=lambda item: (-item["uplift"], item["rank"], item["booking"]["code"]))
    lotteries.sort(key=lambda item: (item["rank"], item["booking"]["code"]))
    queue = treatments + lotteries

    conn.execute(
        "INSERT INTO target_campaigns(code,window,reserve_fraction,slots,created_at) VALUES(?,?,?,?,?)",
        (key, holding["code"], f"{fraction:.4f}", slots, moment),
    )
    rank_by_booking = {}
    for position, item in enumerate(queue, 1):
        rank_by_booking[item["booking"]["code"]] = position
    selected = 0
    for item in planned:
        record = item["booking"]
        if item["assignment"] == "control":
            state = "control"
            priority = None
        elif selected < slots and item["assignment"] in TREATMENT_ASSIGNMENTS:
            state = "selected"
            priority = rank_by_booking[record["code"]]
            selected += 1
        else:
            state = "unselected"
            priority = rank_by_booking[record["code"]]
        conn.execute(
            """
            INSERT INTO target_campaign_members(campaign,booking,visitor,stratum_key,day_type,no_show_band,
              no_show_count,assignment,evidence_basis,uplift,lottery_rank,priority_rank,state)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (key, record["code"], record["visitor"], item["stratum"], item["day_type"], item["band"],
             item["count"], item["assignment"], item["basis"], item["uplift"],
             item["rank"] % 1000000000, priority, state),
        )
    transition(conn, key, "target-campaign-built", f"slots={selected}")
    return plan_payload(conn, key, rejected)


def stop_reminder(conn, data):
    key = code(data, "campaign")
    head = campaign(conn, key)
    if head["state"] != "planned":
        raise BusinessError("Campaign already closed; consent changes no longer apply")
    booking_code = code(data, "booking")
    member = require_row(conn.execute(
        "SELECT * FROM target_campaign_members WHERE campaign=? AND booking=?", (key, booking_code),
    ).fetchone(), "Booking is not a member of this campaign")
    if member["opted_out"]:
        return {"campaign": key, "booking": booking_code, "state": member["state"], "opted_out": True}
    if member["state"] == "selected":
        new_state = "suppressed"
    else:
        new_state = member["state"]
    conn.execute(
        "UPDATE target_campaign_members SET opted_out=1,state=? WHERE campaign=? AND booking=?",
        (new_state, key, booking_code),
    )
    transition(conn, key, "target-reminder-stopped", booking_code)
    return {"campaign": key, "booking": booking_code, "state": new_state, "opted_out": True,
            "assignment": member["assignment"]}


def rate(pickups, total):
    return round(pickups / total, 7) if total else None


def evaluate_campaign(conn, data):
    key = code(data, "campaign")
    head = campaign(conn, key)
    if head["state"] != "planned":
        raise BusinessError("Campaign has already been evaluated")
    ledger = require_row(conn.execute(
        "SELECT * FROM attribution_ledgers WHERE window=?", (head["window"],),
    ).fetchone(), "Wait until the window ledger is sealed before evaluating the campaign")
    holding = visits.window(conn, head["window"])
    conn.execute(
        "UPDATE target_campaigns SET state='closed',sealed_ledger=? WHERE code=?",
        (head["window"], key),
    )
    strata_report = []
    rows = conn.execute(
        "SELECT * FROM target_campaign_members WHERE campaign=? ORDER BY stratum_key,assignment,booking", (key,),
    )
    grouped = {}
    for row in rows:
        item = dict(row)
        outcome = conn.execute(
            "SELECT outcome FROM attribution_outcomes WHERE booking=?", (item["booking"],),
        ).fetchone()
        item["outcome"] = outcome["outcome"] if outcome else None
        grouped.setdefault(item["stratum_key"], []).append(item)
    for stratum_key, entries in sorted(grouped.items()):
        contacted = [e for e in entries if e["assignment"] in TREATMENT_ASSIGNMENTS]
        controls = [e for e in entries if e["assignment"] == "control"]
        sample = entries[0]
        contact_pickups = sum(e["outcome"] == "picked_up" for e in contacted)
        control_pickups = sum(e["outcome"] == "picked_up" for e in controls)
        strata_report.append({
            "stratum": stratum_key, "evidence_basis": sample["evidence_basis"],
            "estimated_uplift_at_build": sample["uplift"],
            "contacted": len(contacted),
            "contacted_pickups": contact_pickups,
            "contacted_pickup_rate": rate(contact_pickups, len(contacted)),
            "control": len(controls),
            "control_pickups": control_pickups,
            "control_pickup_rate": rate(control_pickups, len(controls)),
            "observed_rate_gap": None if not controls or not contacted else round(
                contact_pickups / len(contacted) - control_pickups / len(controls), 7),
            "opted_out_members": sum(e["opted_out"] for e in entries),
        })
    transition(conn, key, "target-campaign-evaluated", head["window"])
    return {"campaign": key, "window": head["window"], "sealed_ledger": head["window"],
            "strata": strata_report}


def plan_payload(conn, key, rejected=None, include_alias=True):
    head = campaign(conn, key)
    ranking = []
    strata = {}
    for row in members(conn, key):
        item = dict(row)
        if item["state"] == "selected":
            entry = {
                "priority_rank": item["priority_rank"], "booking": item["booking"],
                "stratum": item["stratum_key"], "assignment": item["assignment"],
                "evidence_basis": item["evidence_basis"], "estimated_uplift": item["uplift"],
                "deliver_now": bool(item["state"] == "selected"),
            }
            if include_alias:
                contact = visits.visitor(conn, item["visitor"])
                entry["routing_alias"] = contact["reminder_alias"]
            ranking.append(entry)
        bucket = strata.setdefault(item["stratum_key"], {
            "stratum": item["stratum_key"], "evidence_basis": item["evidence_basis"],
            "estimated_uplift": item["uplift"], "members": 0, "control": 0,
            "selected": 0, "suppressed": 0, "unselected": 0,
        })
        bucket["members"] += 1
        bucket[item["state"]] = bucket.get(item["state"], 0) + 1
    counts = {state: sum(row["state"] == state for row in members(conn, key))
              for state in ("selected", "control", "suppressed", "unselected")}
    return {
        "campaign": key, "window": head["window"], "state": head["state"],
        "slots": head["slots"], "reserve_fraction": float(head["reserve_fraction"]),
        "counts": counts, "ranking": ranking,
        "strata": sorted(strata.values(), key=lambda item: item["stratum"]),
        "excluded_bookings": rejected or [],
    }


def read_plan(conn, data, role):
    return plan_payload(conn, code(data, "campaign"), include_alias=role in ("admin", "operator"))


def evidence_report(conn, data):
    holding = visits.window(conn, code(data, "window"))
    moment = integer(data, "as_of")
    report = []
    for (day_type, no_show_band), bucket in sorted(query_evidence(conn, holding["site"], moment).items()):
        item = {"site": holding["site"], "day_type": day_type, "no_show_band": no_show_band, **bucket}
        basis, uplift = stratum_verdict(item)
        item["evidence_basis"] = basis
        item["estimated_uplift"] = uplift
        item["control_pickup_rate"] = rate(item["control_pickups"], item["control_n"])
        item["treatment_pickup_rate"] = rate(item["treatment_pickups"], item["treatment_n"])
        report.append(item)
    return {"site": holding["site"], "as_of": moment, "evidence": report,
            "min_per_group": MIN_EVIDENCE_PER_GROUP, "min_stratum_size": MIN_EVIDENCE_STRATUM}
