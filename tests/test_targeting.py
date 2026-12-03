"""Targeted reminder uplift: stratification, lottery controls, slot occupation and consent."""
from concurrent.futures import ThreadPoolExecutor

from runtime.dispatch import invoke
from runtime.errors import BusinessError
from runtime.storage import connect

from domain import attribution, kit_ledger, targeting, visits
from domain.seed import SITE, WINDOW
from tests.support import MuseumCase

BANDS = ("zero", "one", "many")


class TargetingCase(MuseumCase):
    def make_visitor(self, key, opted=True):
        visits.set_visitor(self.conn, {
            "visitor": key, "version": 0, "approved": True,
            "reminder_opted": opted, "alias": f"BOX-{key}" if opted else None,
        })
        self.conn.commit()

    def window(self, name, opens, cap=30):
        return visits.create_window(self.conn, {
            "window": name, "site": SITE, "day_type": "workday",
            "opens": opens, "ends": opens + 2400,
            "attribution_cutoff": opens + 4400, "quiet_capacity": cap,
        })

    def ready_kit(self, key):
        kit_ledger.create(self.conn, {"kit": key, "site": SITE, "label": f"备袋 {key}",
                                      "kind": "relief", "pieces": 6})
        self.conn.execute("INSERT INTO kit_inspections VALUES(?,?, 'ready',?,6)",
                          (f"REF-{key}", key, 50))

    def sealed_history_campaign(self, index, opens, band_outcomes, control_sizes=None):
        """Insert a closed campaign whose contacted/control members feed uplift evidence."""
        control_sizes = control_sizes or {"zero": 5, "one": 5, "many": 5}
        window_key = f"HIST-W{index}"
        campaign_key = f"HIST-C{index}"
        self.window(window_key, opens)
        self.conn.execute(
            "INSERT INTO target_campaigns(code,window,reserve_fraction,slots,created_at,state,sealed_ledger) "
            "VALUES(?,?, '0.2000',15,?, 'closed',?)",
            (campaign_key, window_key, opens - 900, window_key),
        )
        self.conn.execute(
            "INSERT INTO attribution_ledgers VALUES(?,?,?,?,?,0)",
            (window_key, opens + 4401, f"SEAL-H{index}", 30,
             sum(a + b for a, b in band_outcomes)),
        )
        for band, (contact_pickups, control_pickups) in zip(BANDS, band_outcomes):
            control_size = control_sizes[band]
            for offset in range(10):
                person = f"VISITOR-H{index}-{band}-{offset}"
                kit = f"HIST-KIT-{index}-{band}-{offset}"
                booking_code = f"HB-{index}-{band}-{offset}"
                self.make_visitor(person)
                self.ready_kit(kit)
                self.conn.execute(
                    "INSERT INTO bag_bookings(code,visitor,window,kit,entitled,requested,state) "
                    "VALUES(?,?,?,?,?,?,'expired')",
                    (booking_code, person, window_key, kit, 1, opens - 100),
                )
                is_control = offset >= 10 - control_size
                if is_control:
                    control_index = offset - (10 - control_size)
                    picked = control_index < control_pickups
                else:
                    picked = offset < contact_pickups
                self.conn.execute(
                    """
                    INSERT INTO target_campaign_members(campaign,booking,visitor,stratum_key,day_type,
                      no_show_band,no_show_count,assignment,evidence_basis,lottery_rank,priority_rank,state)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (campaign_key, booking_code, person, f"{SITE}|workday|{band}", "workday", band,
                     {"zero": 0, "one": 1, "many": 2}[band],
                     "control" if is_control else "treatment", "positive_uplift", offset,
                     None if is_control else offset, "control" if is_control else "selected"),
                )
                self.conn.execute(
                    "INSERT INTO attribution_outcomes VALUES(?,?,?)",
                    (booking_code, window_key, "picked_up" if picked else "missed"),
                )
        self.conn.commit()

    def add_booking(self, index, person, window=WINDOW, moment=27000, kit=None):
        kit = kit or f"RELIEF-0{index + 1}"
        if not self.conn.execute("SELECT 1 FROM visitor_cards WHERE code=?", (person,)).fetchone():
            self.make_visitor(person)
        self.conn.execute(
            "INSERT INTO bag_bookings(code,visitor,window,kit,entitled,requested) VALUES(?,?,?,?,?,?)",
            (f"TBOOK-{index}", person, window, kit, 1, moment - 500),
        )
        self.conn.commit()

    def build_target(self, visitors, slots=None, fraction=0.25, window=WINDOW, moment=27000, key="CAMP-1"):
        for index, person in enumerate(visitors):
            self.add_booking(index, person, window=window, moment=moment)
        slots = slots or len(visitors)
        return invoke("build-target-campaign", {
            "campaign": key, "window": window, "as_of": moment,
            "reserve_fraction": fraction, "slots": slots,
        }, "operator", self.path)

    def member(self, booking, campaign="CAMP-1"):
        return dict(self.conn.execute(
            "SELECT * FROM target_campaign_members WHERE campaign=? AND booking=?", (campaign, booking),
        ).fetchone())


class UpliftEvidenceTest(TargetingCase):
    def test_cold_start_without_closed_controls_is_pure_lottery(self):
        plan = self.build_target(["VISITOR-E"], slots=1)
        self.assertEqual({row["evidence_basis"] for row in plan["strata"]}, {"insufficient_stratum"})
        self.assertTrue(all(row["assignment"] == "lottery" for row in plan["ranking"]))
        # A stratum of one cannot spare a lottery control member.
        self.assertEqual(plan["counts"]["control"], 0)
        self.window("COLD-W", 40000)
        self.ready_kit("RELIEF-07")
        self.add_booking(1, "VISITOR-F", window="COLD-W", moment=38000, kit="RELIEF-07")
        self.ready_kit("RELIEF-08")
        self.add_booking(2, "VISITOR-G", window="COLD-W", moment=38000, kit="RELIEF-08")
        cold = invoke("build-target-campaign", {
            "campaign": "CAMP-COLD", "window": "COLD-W", "as_of": 38000,
            "reserve_fraction": 0.25, "slots": 2,
        }, "operator", self.path)
        self.assertTrue(all(row["assignment"] == "lottery" for row in cold["ranking"]))
        self.assertEqual(cold["counts"]["control"], 1)

    def test_closed_lottery_controls_estimate_positive_and_missing_strata(self):
        # zero band: contacted 5/5, control 0/5 across two ledgers -> positive uplift 1.0.
        # one band: only two controls across the ledgers -> missing control group, lottery only.
        # many band: equal rates -> no positive uplift, lottery only.
        self.sealed_history_campaign(1, 4000, [(5, 0), (4, 0), (2, 2)],
                                     control_sizes={"zero": 5, "one": 1, "many": 5})
        self.sealed_history_campaign(2, 10000, [(5, 0), (4, 0), (2, 2)],
                                     control_sizes={"zero": 5, "one": 1, "many": 5})
        plan = self.build_target(["VISITOR-E", "VISITOR-F", "VISITOR-G", "VISITOR-H"], slots=3)
        # Fresh cards have no matured no-shows, so every candidate lands in the zero band,
        # whose closed-lottery uplift is positive; the other bands remain queryable as evidence.
        self.assertEqual({row["stratum"].split("|")[-1] for row in plan["strata"]}, {"zero"})
        zero = plan["strata"][0]
        self.assertEqual(zero["evidence_basis"], "positive_uplift")
        self.assertEqual(zero["estimated_uplift"], 1.0)
        treatments = [row for row in plan["ranking"] if row["assignment"] == "treatment"]
        self.assertTrue(treatments)
        self.assertTrue(all(row["evidence_basis"] == "positive_uplift" for row in treatments))
        evidence = invoke("target-uplift-evidence", {"window": WINDOW, "as_of": 27000}, "viewer", self.path)
        verdict = {row["no_show_band"]: row["evidence_basis"] for row in evidence["evidence"]}
        self.assertEqual(verdict["zero"], "positive_uplift")
        self.assertEqual(verdict["one"], "insufficient_control")
        self.assertEqual(verdict["many"], "no_uplift")

    def test_only_closed_ledgers_feed_evidence(self):
        self.sealed_history_campaign(1, 4000, [(5, 0), (4, 1), (2, 2)])
        report = invoke("target-uplift-evidence", {"window": WINDOW, "as_of": 27000}, "viewer", self.path)
        self.assertEqual(len(report["evidence"]), 3)
        zero = next(row for row in report["evidence"] if row["no_show_band"] == "zero")
        # Five contacts and five lottery controls in one sealed ledger already clear the minimum.
        self.assertEqual(zero["evidence_basis"], "positive_uplift")
        # The report reads only ledgers sealed by the requested clock; a future seal stays out.
        early = invoke("target-uplift-evidence", {"window": WINDOW, "as_of": 1000}, "viewer", self.path)
        self.assertEqual(early["evidence"], [])


class SlotAndControlTest(TargetingCase):
    def test_each_stratum_reserves_a_lottery_control_before_treatment_slots(self):
        self.sealed_history_campaign(1, 4000, [(5, 0), (4, 1), (2, 2)])
        self.sealed_history_campaign(2, 10000, [(5, 0), (4, 1), (2, 2)])
        plan = self.build_target(["VISITOR-E", "VISITOR-F", "VISITOR-G", "VISITOR-H"], slots=4)
        rows = [self.member(f"TBOOK-{i}") for i in range(4)]
        self.assertEqual(sum(row["state"] == "control" for row in rows), 1)
        self.assertEqual(plan["counts"]["selected"], 3)
        self.assertEqual(plan["counts"]["control"], 1)

    def test_slots_above_candidate_count_are_rejected(self):
        self.add_booking(0, "VISITOR-E")
        with self.assertRaisesRegex(BusinessError, "slots"):
            invoke("build-target-campaign", {
                "campaign": "CAMP-BAD", "window": WINDOW, "as_of": 27000,
                "reserve_fraction": 0.25, "slots": 9,
            }, "operator", self.path)

    def test_ranking_carries_uplift_basis_and_alias(self):
        self.sealed_history_campaign(1, 4000, [(5, 0), (4, 1), (2, 2)])
        self.sealed_history_campaign(2, 10000, [(5, 0), (4, 1), (2, 2)])
        plan = self.build_target(["VISITOR-E", "VISITOR-F"], slots=2)
        first = plan["ranking"][0]
        self.assertEqual(first["priority_rank"], 1)
        self.assertEqual(first["evidence_basis"], "positive_uplift")
        self.assertEqual(first["estimated_uplift"], 1.0)
        self.assertTrue(first["routing_alias"].startswith("BOX-"))
        evidence = invoke("target-uplift-evidence", {"window": WINDOW, "as_of": 27000}, "viewer", self.path)
        self.assertEqual(evidence["min_per_group"], targeting.MIN_EVIDENCE_PER_GROUP)
        self.assertTrue(any(row["evidence_basis"] == "positive_uplift" for row in evidence["evidence"]))


class OverlapAndConsentTest(TargetingCase):
    def test_card_in_overlapping_active_campaign_is_admitted_once(self):
        self.window("OVERLAP-1", 29000)
        self.build_target(["VISITOR-E"])
        # The first card also holds a booking in the overlapping window but cannot join a second group.
        self.ready_kit("RELIEF-05")
        self.ready_kit("RELIEF-08")
        self.add_booking(1, "VISITOR-E", window="OVERLAP-1", moment=27500, kit="RELIEF-05")
        self.add_booking(2, "VISITOR-F", window="OVERLAP-1", moment=27500, kit="RELIEF-08")
        second = invoke("build-target-campaign", {
            "campaign": "CAMP-2", "window": "OVERLAP-1", "as_of": 27500,
            "reserve_fraction": 0.25, "slots": 1,
        }, "operator", self.path)
        self.assertEqual(second["excluded_bookings"][0]["reason"], "card_active_in_overlapping_window")
        self.assertEqual(second["counts"]["selected"], 1)
        self.assertEqual(second["excluded_bookings"][0]["existing_campaign"], "CAMP-1")

    def test_card_can_join_a_non_overlapping_window_after_the_first_opens(self):
        self.window("LATER-1", 40000)
        self.build_target(["VISITOR-E"])
        self.ready_kit("RELIEF-07")
        self.add_booking(1, "VISITOR-F", window="LATER-1", moment=38000, kit="RELIEF-07")
        later = invoke("build-target-campaign", {
            "campaign": "CAMP-2", "window": "LATER-1", "as_of": 38000,
            "reserve_fraction": 0.25, "slots": 1,
        }, "operator", self.path)
        self.assertEqual(later["counts"]["selected"], 1)

    def test_withdrawn_consent_stops_sending_but_keeps_original_group_for_comparison(self):
        self.sealed_history_campaign(1, 4000, [(5, 0), (4, 1), (2, 2)])
        self.sealed_history_campaign(2, 10000, [(5, 0), (4, 1), (2, 2)])
        self.build_target(["VISITOR-E", "VISITOR-F", "VISITOR-G", "VISITOR-H"], slots=4)
        # TBOOK-0 may be the reserved control; pick a selected member for the withdrawal path.
        selected_booking = next(
            row["booking"] for row in targeting.members(self.conn, "CAMP-1") if row["state"] == "selected"
        )
        before = self.member(selected_booking)
        stopped = invoke("stop-target-reminder", {"campaign": "CAMP-1", "booking": selected_booking},
                         "operator", self.path)
        self.assertEqual(stopped["state"], "suppressed")
        after = self.member(selected_booking)
        self.assertEqual(after["assignment"], before["assignment"])
        self.assertTrue(after["opted_out"])
        plan = invoke("target-campaign-plan", {"campaign": "CAMP-1"}, "operator", self.path)
        self.assertNotIn(selected_booking, [row["booking"] for row in plan["ranking"]])
        # Replaying the same withdrawal is harmless and never double-counts.
        again = invoke("stop-target-reminder", {"campaign": "CAMP-1", "booking": selected_booking},
                       "operator", self.path, request_key="WITHDRAW-1")
        self.assertTrue(again["opted_out"])

    def test_evaluation_compares_actual_pickup_rates_by_original_group(self):
        self.sealed_history_campaign(1, 4000, [(5, 0), (4, 1), (2, 2)])
        self.sealed_history_campaign(2, 10000, [(5, 0), (4, 1), (2, 2)])
        self.build_target(["VISITOR-E", "VISITOR-F", "VISITOR-G", "VISITOR-H"], slots=4)
        selected = [row for row in targeting.members(self.conn, "CAMP-1") if row["state"] == "selected"]
        controls = [row for row in targeting.members(self.conn, "CAMP-1") if row["state"] == "control"]
        withdrawn = selected[0]["booking"]
        picked = selected[1]["booking"]
        invoke("stop-target-reminder", {"campaign": "CAMP-1", "booking": withdrawn}, "operator", self.path)
        # One contacted member actually picks up; the rest miss. Outcomes follow the original assignment.
        self.conn.execute(
            "INSERT INTO kit_pickups VALUES(?,?,?,?,6)", (picked, "RCPT-1", 30100, 30200),
        )
        self.conn.execute("UPDATE bag_bookings SET state='picked_up' WHERE code=?", (picked,))
        self.conn.commit()
        attribution.seal(self.conn, {"window": WINDOW, "as_of": 36500, "signature": "SEAL-TARGET"})
        self.conn.commit()
        report = invoke("evaluate-target-campaign", {"campaign": "CAMP-1"}, "operator", self.path)
        stratum = report["strata"][0]
        self.assertEqual(stratum["control"], len(controls))
        self.assertEqual(stratum["contacted"], len(selected))
        self.assertEqual(stratum["contacted_pickups"], 1)
        self.assertEqual(stratum["opted_out_members"], 1)
        self.assertAlmostEqual(stratum["contacted_pickup_rate"], 1 / len(selected))
        with self.assertRaisesRegex(BusinessError, "already been evaluated"):
            invoke("evaluate-target-campaign", {"campaign": "CAMP-1"}, "operator", self.path)


class ConcurrencyTest(TargetingCase):
    def test_concurrent_campaigns_resolve_without_double_slot_occupation(self):
        self.window("RACE-1", 50000)
        self.ready_kit("RELIEF-06")
        self.add_booking(0, "VISITOR-E", window="RACE-1", moment=48000, kit="RELIEF-06")
        body = {"window": "RACE-1", "as_of": 48100, "reserve_fraction": 0.25, "slots": 1}

        def attempt(key):
            try:
                return invoke("build-target-campaign", {**body, "campaign": key},
                              "operator", self.path, request_key=key)
            except BusinessError as error:
                return {"error": str(error)}

        with ThreadPoolExecutor(max_workers=2) as pool:
            answers = list(pool.map(attempt, ["CAMP-2", "CAMP-3"]))
        self.assertEqual(sum("error" in item for item in answers), 1)
        with connect(self.path) as live:
            campaigns = live.execute(
                "SELECT COUNT(*) FROM target_campaigns WHERE window='RACE-1'",
            ).fetchone()[0]
            occupied = live.execute(
                "SELECT COUNT(*) FROM target_campaign_members WHERE state IN ('selected','control')",
            ).fetchone()[0]
        self.assertEqual(campaigns, 1)
        self.assertEqual(occupied, 1)

    def test_eight_workers_contend_and_only_one_occupies_the_slot(self):
        self.window("RACE-2", 60000)
        self.ready_kit("RELIEF-09")
        self.add_booking(0, "VISITOR-E", window="RACE-2", moment=58000, kit="RELIEF-09")
        body = {"window": "RACE-2", "as_of": 58100, "reserve_fraction": 0.25, "slots": 1}

        def attempt(index):
            key = f"RACE-C{index}"
            try:
                return invoke("build-target-campaign", {**body, "campaign": key},
                              "operator", self.path, request_key=key)
            except BusinessError as error:
                return {"error": str(error)}

        with ThreadPoolExecutor(max_workers=8) as pool:
            answers = list(pool.map(attempt, range(8)))
        self.assertEqual(sum("error" not in item for item in answers), 1)
        with connect(self.path) as live:
            self.assertEqual(live.execute(
                "SELECT COUNT(*) FROM target_campaigns WHERE window='RACE-2'").fetchone()[0], 1)
            self.assertEqual(live.execute(
                "SELECT COUNT(*) FROM target_campaign_members "
                "WHERE state IN ('selected','suppressed','control')").fetchone()[0], 1)

    def test_idempotent_retry_returns_the_same_campaign_without_duplicate_rows(self):
        body = {"campaign": "CAMP-IDEM", "window": WINDOW, "as_of": 27000,
                "reserve_fraction": 0.25, "slots": 1}
        self.add_booking(0, "VISITOR-E")
        first = invoke("build-target-campaign", body, "operator", self.path, request_key="KEY-1")
        second = invoke("build-target-campaign", body, "operator", self.path, request_key="KEY-1")
        self.assertEqual(first["campaign"], second["campaign"])
        with connect(self.path) as live:
            rows = live.execute(
                "SELECT COUNT(*) FROM target_campaign_members WHERE campaign='CAMP-IDEM'",
            ).fetchone()[0]
        self.assertEqual(rows, 1)

    def test_viewer_plan_hides_routing_alias_but_keeps_ranking_and_basis(self):
        self.build_target(["VISITOR-E"])
        staff = invoke("target-campaign-plan", {"campaign": "CAMP-1"}, "operator", self.path)
        self.assertTrue(staff["ranking"][0]["routing_alias"].startswith("BOX-"))
        viewer = invoke("target-campaign-plan", {"campaign": "CAMP-1"}, "viewer", self.path)
        self.assertNotIn("routing_alias", viewer["ranking"][0])
        self.assertEqual(viewer["ranking"][0]["priority_rank"], 1)
        self.assertIn("evidence_basis", viewer["ranking"][0])
