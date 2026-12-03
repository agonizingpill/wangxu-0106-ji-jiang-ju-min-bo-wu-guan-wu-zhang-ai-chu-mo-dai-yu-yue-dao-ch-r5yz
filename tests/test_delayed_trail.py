from domain import attribution, kit_ledger, redemption_model, reminder_release, visits
from domain.seed import WINDOW, pickup_form
from runtime.dispatch import invoke
from runtime.errors import BusinessError

from tests.support import MuseumCase


class TimelineRepairTest(MuseumCase):
    def test_post_window_inspection_cannot_erase_an_earned_no_show(self):
        self.book()
        slot={"kit":"RELIEF-01","reference":"POST-CLOSE","version":1,"pieces":4,"result":"held","observed":35000}
        effect=kit_ledger.record_inspection(self.conn,slot)
        self.assertEqual(effect["affected_bookings"],0)
        ledger={"window":WINDOW,"as_of":36510,"signature":"FIRST-SEAL"}
        report=attribution.seal(self.conn,ledger)
        self.assertEqual(report["outcomes"],{"missed":1,"picked_up":0,"excluded":0})

    def test_delayed_proof_only_appears_after_it_was_recorded(self):
        self.book()
        pickup=pickup_form(occurrence=30200,filed=34100)
        attribution.store_pickup(self.conn,pickup)
        earlier=attribution.delayed_receipts(self.conn,{"window":WINDOW,"as_of":33600})
        current=attribution.delayed_receipts(self.conn,{"window":WINDOW,"as_of":35000})
        self.assertEqual(earlier["visible_receipts"],[])
        self.assertEqual(current["visible_receipts"][0]["delay_seconds"],3900)

    def test_capability_scenarios_are_bounded_by_quiet_reception(self):
        self.book()
        pre={"window":WINDOW,"as_of":27000}
        larger=redemption_model.capacity_options(self.conn,{**pre,"additional":2})
        original=redemption_model.capacity_options(self.conn,{**pre,"additional":0})
        self.assertGreater(larger["expected_pickups"],original["expected_pickups"])
        self.assertEqual(larger["total_hypothetical_bookings"],3)
        self.reject("capacity",redemption_model.capacity_options,{**pre,"additional":4})

    def test_latest_live_reminder_requests_disable_historical_alias_replay(self):
        invoke("book-bag",{"booking":"REQ-REPLAY","visitor":"VISITOR-A","kit":"RELIEF-01",
                           "window":WINDOW,"requested":24000},"operator",self.path)
        invoke("build-forecast",{"forecast":"FR-A","window":WINDOW,"as_of":26000},"operator",self.path)
        invoke("freeze-reminders",{"batch":"REPLAY","window":WINDOW,"forecast":"FR-A","as_of":27000},
               "operator",self.path)
        invoke("release-reminders",{"batch":"REPLAY","as_of":27200,"reference":"READY-SHEET"},
               "admin",self.path)
        before=invoke("reminder-sheet",{"batch":"REPLAY"},"operator",self.path,"snapshot-test")
        invoke("set-visitor",{"visitor":"VISITOR-A","version":1,"approved":True,"reminder_opted":False},
               "operator",self.path)
        after=invoke("reminder-sheet",{"batch":"REPLAY"},"operator",self.path,"snapshot-test")
        self.assertEqual(before["references"][0]["routing_alias"],"BOX-VISITOR-A")
        self.assertEqual(after["references"],[])

    def test_seed_role_view_does_not_authorize_alias_visibility(self):
        self.book()
        self.reserve_model()
        self.freeze()
        self.send()
        with self.assertRaisesRegex(BusinessError,"Role"):
            invoke("reminder-sheet",{"batch":"HOLD-LIVE"},"viewer",self.path)

    def test_maturity_report_separates_candidate_from_signed_outcome(self):
        self.book()
        waiting=attribution.maturity_report(self.conn,{"window":WINDOW,"as_of":35900})
        self.assertFalse(waiting["eligible_to_seal"])
        self.assertEqual(waiting["possible_delayed"],1)
        ready=attribution.maturity_report(self.conn,{"window":WINDOW,"as_of":36100})
        self.assertTrue(ready["eligible_to_seal"])
        attribution.seal(self.conn,{"window":WINDOW,"as_of":36100,"signature":"LATE-DONE"})
        self.assertTrue(attribution.maturity_report(self.conn,{"window":WINDOW,"as_of":36200})["sealed"])

    def test_version_changes_suppress_reminders_even_after_permission_is_restored(self):
        self.book()
        self.reserve_model()
        self.freeze()
        disabled={"visitor":"VISITOR-A","version":1,"approved":True,"reminder_opted":False}
        visits.set_visitor(self.conn,disabled)
        visits.set_visitor(self.conn,{**disabled,"version":2,"reminder_opted":True,"alias":"BOX-RESTORED"})
        self.send()
        blocked=reminder_release.suppressed_reasons(self.conn,{"batch":"HOLD-LIVE"})
        self.assertEqual(blocked["suppression_reasons"][0]["reasons"],["entitlement_version_changed"])

    def test_expired_bookings_cannot_be_reclassified_by_a_form_after_closure(self):
        self.book()
        attribution.seal(self.conn,{"window":WINDOW,"as_of":36100,"signature":"LATE-DONE"})
        status=visits.preflight(self.conn,{"booking":"BAG-BOOK-A","as_of":32000})
        self.assertIn("booking_expired",status["blockers"])
        self.assertFalse(status["eligible_now"])
