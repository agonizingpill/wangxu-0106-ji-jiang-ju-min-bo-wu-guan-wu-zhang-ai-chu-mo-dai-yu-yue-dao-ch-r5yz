from concurrent.futures import ThreadPoolExecutor

from domain import attribution, redemption_model
from domain.seed import SITE, WINDOW, booking_form, demo, pickup_form, seed
from runtime.dispatch import invoke
from runtime.errors import BusinessError
from runtime.storage import connect

from tests.support import MuseumCase


class MuseumWorkflowTest(MuseumCase):
    def test_entitlement_kit_condition_and_attribution_flow(self):
        replay=demo(self.conn)
        self.assertEqual(replay["reminders"]["eligible"],2)
        self.assertEqual(replay["released"]["suppressed"],1)
        self.assertEqual(replay["attribution"]["outcomes"],{"excluded":1,"missed":1,"picked_up":1})
        self.assertGreater(replay["delayed_pickup"]["filed_at"],33000)

    def test_two_readers_cannot_create_two_pickup_occurrences(self):
        invoke("book-bag",booking_form(),"operator",self.path)

        def receipt(ref):
            try:
                value=invoke("file-pickup",pickup_form(receipt=ref),"operator",self.path)
            except BusinessError as error:
                return str(error)
            return value["receipt"]

        with ThreadPoolExecutor(max_workers=2) as machines:
            answered=list(machines.map(receipt,["COUNTER-A","COUNTER-B"]))
        self.assertEqual(sum("different actual pickup" in item for item in answered),1)
        with connect(self.path) as live:
            self.assertEqual(live.execute("SELECT COUNT(*) FROM kit_pickups").fetchone()[0],1)

    def test_matured_current_window_feeds_next_window_only_after_sealing(self):
        self.book()
        self.pick()
        before=redemption_model.coverage(self.conn,{"window":"WILLOW-NEXT","as_of":37000})
        attribution.seal(self.conn,{"window":WINDOW,"as_of":36500,"signature":"MATURITY"})
        after=redemption_model.coverage(self.conn,{"window":"WILLOW-NEXT","as_of":37000})
        self.assertEqual(after["posterior_count"],before["posterior_count"]+1)

    def test_restarting_and_seeding_does_not_undo_real_holds(self):
        record={"kit":"RELIEF-01","reference":"REPAIR","version":1,"pieces":4,"result":"held","observed":26000}
        invoke("inspect-kit",record,"operator",self.path)
        with connect(self.path) as live:
            seed(live)
            status=live.execute("SELECT condition,version FROM touch_kits WHERE code='RELIEF-01'").fetchone()
        self.assertEqual(tuple(status),("held",2))

    def test_viewer_cannot_release_a_reminder_sheet(self):
        with self.assertRaisesRegex(BusinessError,"Role"):
            invoke("release-reminders",{},"viewer",self.path)

    def test_public_bookings_do_not_leak_routing_alias(self):
        invoke("book-bag",booking_form(),"operator",self.path)
        info=invoke("window-bookings",{"window":WINDOW},"viewer",self.path)
        self.assertNotIn("VISITOR-A",str(info))
        self.assertEqual(info["counts"],{"booked":1})
