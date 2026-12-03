from domain import attribution
from domain.seed import WINDOW, pickup_form

from tests.support import MuseumCase


class AttributionTest(MuseumCase):
    def setUp(self):
        super().setUp()
        self.book()

    def test_delayed_filing_preserves_earlier_occurrence(self):
        result=self.pick()
        self.assertLess(result["occurred_at"],33000)
        self.assertGreater(result["filed_at"],33000)

    def test_duplicate_scan_is_not_second_pickup(self):
        first=self.pick()
        repeated=self.pick()
        self.assertFalse(first["replayed"])
        self.assertTrue(repeated["replayed"])
        self.reject("different actual",attribution.store_pickup,pickup_form(receipt="OTHER-SCAN"))

    def test_early_no_show_attribution_is_refused(self):
        self.reject("delayed pickup",attribution.seal,{"window":WINDOW,"as_of":35999,"signature":"EARLY"})

    def test_late_entry_and_wrong_physical_kit_both_reject(self):
        self.reject("attribution period",attribution.store_pickup,pickup_form(filed=36005))
        self.reject("serial",attribution.store_pickup,pickup_form(kit="RELIEF-02"))

    def test_sealed_ledger_cannot_be_rewritten(self):
        attribution.seal(self.conn,{"window":WINDOW,"as_of":36300,"signature":"FINAL"})
        self.reject("ledger closed",attribution.store_pickup,pickup_form())
        self.assertEqual(attribution.read(self.conn,{"window":WINDOW})["outcomes"][0]["outcome"],"missed")

    def test_historical_projection_counts_pickup_not_just_booking(self):
        self.pick()
        stage=attribution.seal(self.conn,{"window":WINDOW,"as_of":36515,"signature":"FINAL"})
        self.assertEqual(stage["outcomes"],{"picked_up":1,"missed":0,"excluded":0})
