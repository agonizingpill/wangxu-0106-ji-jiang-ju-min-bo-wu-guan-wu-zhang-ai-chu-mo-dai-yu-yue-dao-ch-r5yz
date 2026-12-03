from domain import attribution, kit_ledger
from domain.seed import SITE, WINDOW

from tests.support import MuseumCase


class StockTest(MuseumCase):
    def test_inventory_identifies_latest_clean_piece_count(self):
        snapshot=kit_ledger.list_inventory(self.conn,{"site":SITE})
        self.assertEqual(snapshot["inventory"][0]["inspection"]["pieces_counted"],6)

    def test_incomplete_bag_cannot_be_marked_ready(self):
        update={"kit":"RELIEF-01","reference":"HYGIENE-1","result":"ready","version":1,"pieces":5,"observed":24000}
        self.reject("complete tactile",kit_ledger.record_inspection,update)

    def test_condition_hold_changes_bookings_and_timeline(self):
        self.book()
        inspection={"kit":"RELIEF-01","reference":"HYGIENE-1","result":"held","version":1,"pieces":5,"observed":26100}
        modified=kit_ledger.record_inspection(self.conn,inspection)
        self.assertEqual(modified["affected_bookings"],1)
        self.assertEqual(kit_ledger.active_hold(self.conn,{"kit":"RELIEF-01"})["reservations"][0]["state"],"held")

    def test_checked_out_kit_is_not_available_for_clean_recheck(self):
        self.book()
        self.pick()
        update={"kit":"RELIEF-01","reference":"WASH","result":"ready","version":2,"pieces":6,"observed":34500}
        self.reject("physically returned",kit_ledger.record_inspection,update)

    def test_lost_piece_after_return_holds_physical_kit(self):
        self.book()
        self.pick()
        note=attribution.store_return(self.conn,{"booking":"BAG-BOOK-A","kit":"RELIEF-01","receipt":"LOSS-01",
                                               "pieces":5,"at":34500})
        self.assertEqual(note["condition"],"held")
        result=kit_ledger.inventory_reconciliation(self.conn,{"window":WINDOW})
        self.assertEqual(result["exceptions"][0]["reason"],"condition_hold")

    def test_clean_recheck_clock_does_not_reorder_inspections(self):
        update={"kit":"RELIEF-01","reference":"WASH","result":"ready","version":1,"pieces":6,"observed":2}
        self.reject("later than",kit_ledger.record_inspection,update)
