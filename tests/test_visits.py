from domain import kit_ledger, visits
from domain.seed import SITE, WINDOW, booking_form

from tests.support import MuseumCase


class VisitTest(MuseumCase):
    def test_voluntary_opt_in_requires_approved_card(self):
        form={"visitor":"VISITOR-B","version":1,"approved":False,"reminder_opted":True,"alias":"PICKUP"}
        self.reject("active museum card",visits.set_visitor,form)

    def test_absent_entitlement_blocks_real_bag(self):
        visits.set_visitor(self.conn,{"visitor":"VISITOR-A","version":1,"approved":False,"reminder_opted":False})
        self.reject("museum card",visits.allocate,booking_form())

    def test_venue_mismatch_prevents_allocation(self):
        self.conn.execute("INSERT INTO museum_sites VALUES('NORTH-MUSEUM','北馆','NORTH-KIOSK')")
        kit_ledger.create(self.conn,{"site":"NORTH-MUSEUM","kit":"K-N","label":"北馆袋","kind":"pattern","pieces":2})
        self.reject("another venue",visits.allocate,booking_form(kit="K-N"))

    def test_quiet_reception_capacity_overrides_available_inventory(self):
        scope=self.scope("LIMITED",37000,39500,42000,cap=1)
        visits.allocate(self.conn,{**booking_form(),"window":scope["code"]})
        second=booking_form("BOOK-2","VISITOR-B","RELIEF-02")
        self.reject("capacity",visits.allocate,{**second,"window":scope["code"]})

    def test_overlapping_physical_reservations_for_same_bag_rejected(self):
        self.book()
        scope=self.scope("OVERLAP",31500,34000,38500)
        other=booking_form("BOOK-2","VISITOR-B","RELIEF-01")
        self.reject("overlapping",visits.allocate,{**other,"window":scope["code"]})

    def test_bookings_after_open_are_never_silently_accepted(self):
        self.reject("before the pickup",visits.allocate,booking_form(requested=30100))
