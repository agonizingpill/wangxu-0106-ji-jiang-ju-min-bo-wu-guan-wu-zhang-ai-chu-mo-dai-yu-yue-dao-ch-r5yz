"""Route museum desk commands to standard-library transactional domain handlers."""
from domain import attribution, kit_ledger, redemption_model, reminder_release, targeting, visits
from domain.input import code

ANY=("admin","operator","viewer")
STAFF=("admin","operator")
ADMIN=("admin",)


def wrap(target,roles):
    def handler(conn,body,_role):
        return target(conn,body)
    return handler,roles


def forecast_card(conn,body,_role):
    return redemption_model.read(conn,code(body,"forecast"))


OPERATIONS={
    "kit-inventory":wrap(kit_ledger.list_inventory,ANY),"create-kit":wrap(kit_ledger.create,ADMIN),
    "inspect-kit":wrap(kit_ledger.record_inspection,STAFF),"active-hold":wrap(kit_ledger.active_hold,STAFF),
    "reconcile-inventory":wrap(kit_ledger.inventory_reconciliation,STAFF),"set-visitor":wrap(visits.set_visitor,STAFF),
    "entitlement-card":wrap(visits.entitlement_card,STAFF),"create-window":wrap(visits.create_window,ADMIN),
    "book-bag":wrap(visits.allocate,STAFF),"withdraw-booking":wrap(visits.withdraw,STAFF),
    "window-bookings":wrap(visits.listings,ANY),"pickup-preflight":wrap(visits.preflight,STAFF),
    "file-pickup":wrap(attribution.store_pickup,STAFF),"file-return":wrap(attribution.store_return,STAFF),
    "seal-attribution":wrap(attribution.seal,ADMIN),"attribution-summary":wrap(attribution.read,ANY),
    "bag-timeline":wrap(attribution.timeline,STAFF),"maturity-report":wrap(attribution.maturity_report,STAFF),
    "build-forecast":wrap(redemption_model.create,STAFF),"forecast-card":(forecast_card,ANY),
    "validate-forecast":wrap(redemption_model.validation,STAFF),"score-forecast":wrap(redemption_model.scoring,STAFF),
    "forecast-coverage":wrap(redemption_model.coverage,STAFF),"capacity-options":wrap(redemption_model.capacity_options,STAFF),
    "delayed-receipts":wrap(attribution.delayed_receipts,STAFF),"freeze-reminders":wrap(reminder_release.freeze,STAFF),
    "release-reminders":wrap(reminder_release.release,ADMIN),"reminder-sheet":wrap(reminder_release.sheet,STAFF),
    "reminder-summary":wrap(reminder_release.summaries,ANY),"reminder-suppressions":wrap(reminder_release.suppressed_reasons,STAFF),
    "build-target-campaign":wrap(targeting.build_campaign,STAFF),
    "stop-target-reminder":wrap(targeting.stop_reminder,STAFF),
    "evaluate-target-campaign":wrap(targeting.evaluate_campaign,STAFF),
    "target-campaign-plan":(targeting.read_plan,ANY),
    "target-uplift-evidence":wrap(targeting.evidence_report,ANY),
}
NO_REPLAY=frozenset({
    "kit-inventory","active-hold","reconcile-inventory","entitlement-card","window-bookings","pickup-preflight",
    "attribution-summary","bag-timeline","maturity-report","validate-forecast","score-forecast","forecast-coverage",
    "capacity-options","delayed-receipts","reminder-sheet","reminder-summary","reminder-suppressions",
    "target-campaign-plan","target-uplift-evidence",
})
