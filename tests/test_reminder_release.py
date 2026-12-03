from domain import kit_ledger, reminder_release, visits
from domain.seed import WINDOW

from tests.support import MuseumCase


class ReminderTest(MuseumCase):
    def setUp(self):
        super().setUp()
        self.book()
        self.book("BAG-BOOK-B","VISITOR-B","RELIEF-02")
        self.reserve_model()

    def test_opted_out_booking_is_not_frozen(self):
        self.assertEqual(self.freeze()["eligible"],1)
        self.assertEqual([row["booking"] for row in reminder_release.members(self.conn,"HOLD-LIVE")],["BAG-BOOK-A"])

    def test_permission_reconsidered_before_any_sheet_export(self):
        self.freeze()
        visits.set_visitor(self.conn,{"visitor":"VISITOR-A","version":1,"approved":True,"reminder_opted":False})
        self.assertEqual(self.send()["suppressed"],1)

    def test_new_opt_in_cannot_join_existing_frozen_membership(self):
        self.freeze()
        visits.set_visitor(self.conn,{"visitor":"VISITOR-B","version":1,"approved":True,"reminder_opted":True,"alias":"BOX-LATE"})
        self.send()
        sheet=reminder_release.sheet(self.conn,{"batch":"HOLD-LIVE"})
        self.assertEqual(len(sheet["references"]),1)
        self.assertEqual(sheet["references"][0]["booking"],"BAG-BOOK-A")

    def test_hygiene_hold_suppresses_even_after_export(self):
        self.freeze()
        self.send()
        kit_ledger.record_inspection(self.conn,{"kit":"RELIEF-01","reference":"HOLD-REF","version":1,
                                              "pieces":4,"result":"held","observed":27600})
        result=reminder_release.sheet(self.conn,{"batch":"HOLD-LIVE"})
        self.assertEqual(result["references"],[])
        self.assertEqual(result["suppressed"],["BAG-BOOK-A"])

    def test_release_deadline_is_not_skipped(self):
        self.freeze()
        with self.assertRaisesRegex(Exception,"ten minutes"):
            self.send(29500)

    def test_release_is_once_only(self):
        self.freeze()
        self.send()
        with self.assertRaisesRegex(Exception,"releases once"):
            self.send()
