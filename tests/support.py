"""Set up isolated persistent museum records with a real SQLite foreign-key store."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from domain import attribution, redemption_model, reminder_release, visits
from domain.seed import SITE, WINDOW, booking_form, pickup_form, seed
from runtime.errors import BusinessError
from runtime.storage import connect


class MuseumCase(TestCase):
    def setUp(self):
        self.folder=TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path=Path(self.folder.name)/"museum.sqlite"
        self.conn=connect(self.path)
        self.addCleanup(self.conn.close)
        seed(self.conn)
        self.conn.commit()

    def reject(self,pattern,action,data):
        with self.assertRaisesRegex(BusinessError,pattern):
            action(self.conn,data)

    def book(self,name="BAG-BOOK-A",visitor="VISITOR-A",kit="RELIEF-01",time=24000):
        return visits.allocate(self.conn,booking_form(name,visitor,kit,time))

    def pick(self,**changes):
        return attribution.store_pickup(self.conn,{**pickup_form(),**changes})

    def reserve_model(self,identifier="EST-LIVE",moment=26000):
        return redemption_model.create(self.conn,{"forecast":identifier,"window":WINDOW,"as_of":moment})

    def freeze(self,identifier="HOLD-LIVE",forecast="EST-LIVE",moment=27000):
        return reminder_release.freeze(self.conn,{"batch":identifier,"window":WINDOW,"forecast":forecast,"as_of":moment})

    def send(self,moment=27200):
        return reminder_release.release(self.conn,{"batch":"HOLD-LIVE","as_of":moment,"reference":"DESK-QUEUE"})

    def scope(self,name,opens,ends,cutoff,cap=2):
        return visits.create_window(self.conn,{"window":name,"site":SITE,"day_type":"workday","opens":opens,
                                               "ends":ends,"attribution_cutoff":cutoff,"quiet_capacity":cap})
