from domain import attribution, redemption_model
from domain.seed import WINDOW

from tests.support import MuseumCase


class RedemptionModelTest(MuseumCase):
    def test_beta_binomial_distribution_sums_to_one(self):
        curve=redemption_model.probability_curve(20,5,4)
        self.assertEqual(len(curve),21)
        self.assertAlmostEqual(sum(curve),1)

    def test_target_uses_matured_day_only_when_supported(self):
        self.book()
        report=self.reserve_model()
        self.assertEqual(report["prior_scope"],"venue_day")
        self.assertEqual(report["history_windows"],4)

    def test_before_maturity_history_cannot_leak(self):
        earlier=self.reserve_model("EARLY-FORECAST",moment=5100)
        self.assertEqual(earlier["prior_scope"],"cold_prior")
        self.assertEqual(earlier["pickup_probability"],.5)
        self.assertLess(earlier["known_bookings"],self.reserve_model()["known_bookings"])

    def test_change_in_live_stock_keeps_estimate_and_recomputes_open_bag_count(self):
        origin=self.reserve_model()
        self.book()
        review=redemption_model.validation(self.conn,{"forecast":"EST-LIVE","as_of":26500})
        self.assertEqual(origin["booked"],0)
        self.assertEqual(review["current_booking_count"],1)
        self.assertTrue(review["history_current"])

    def test_real_maturity_is_required_for_prediction_scoring(self):
        self.reserve_model()
        self.reject("actually matures",redemption_model.scoring,{"forecast":"EST-LIVE"})

    def test_brier_uses_completed_window_and_excludes_pending(self):
        self.book()
        self.reserve_model()
        self.pick()
        attribution.seal(self.conn,{"window":WINDOW,"as_of":36515,"signature":"FINAL"})
        score=redemption_model.scoring(self.conn,{"forecast":"EST-LIVE"})
        self.assertEqual(score["actual_pickup"],1)
        self.assertAlmostEqual(score["brier"],(1-score["forecast_probability"])**2,places=6)
