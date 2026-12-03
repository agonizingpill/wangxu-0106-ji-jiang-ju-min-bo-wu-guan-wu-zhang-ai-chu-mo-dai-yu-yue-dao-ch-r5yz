CREATE TABLE museum_sites(
  code TEXT PRIMARY KEY, label TEXT NOT NULL, kiosk TEXT NOT NULL UNIQUE
);
CREATE TABLE touch_kits(
  code TEXT PRIMARY KEY, site TEXT NOT NULL REFERENCES museum_sites(code), label TEXT NOT NULL,
  pieces INTEGER NOT NULL CHECK(pieces BETWEEN 1 AND 30), kind TEXT NOT NULL CHECK(kind IN ('relief','pattern')),
  condition TEXT NOT NULL DEFAULT 'ready' CHECK(condition IN ('ready','held','out')), version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE kit_inspections(
  reference TEXT PRIMARY KEY, kit TEXT NOT NULL REFERENCES touch_kits(code), result TEXT NOT NULL CHECK(result IN ('ready','held')),
  observed_at INTEGER NOT NULL, pieces_counted INTEGER NOT NULL CHECK(pieces_counted>=0)
);
CREATE TABLE visitor_cards(
  code TEXT PRIMARY KEY, approved INTEGER NOT NULL CHECK(approved IN (0,1)),
  reminder_opted INTEGER NOT NULL CHECK(reminder_opted IN (0,1)), reminder_alias TEXT, version INTEGER NOT NULL DEFAULT 1,
  CHECK(reminder_opted=0 OR (approved=1 AND reminder_alias IS NOT NULL))
);
CREATE TABLE museum_windows(
  code TEXT PRIMARY KEY, site TEXT NOT NULL REFERENCES museum_sites(code),
  day_type TEXT NOT NULL CHECK(day_type IN ('workday','weekend')),
  opens INTEGER NOT NULL, ends INTEGER NOT NULL, attribution_cutoff INTEGER NOT NULL,
  quiet_capacity INTEGER NOT NULL CHECK(quiet_capacity BETWEEN 1 AND 100),
  CHECK(opens<ends AND ends<attribution_cutoff)
);
CREATE TABLE bag_bookings(
  code TEXT PRIMARY KEY, visitor TEXT NOT NULL REFERENCES visitor_cards(code),
  window TEXT NOT NULL REFERENCES museum_windows(code), kit TEXT NOT NULL REFERENCES touch_kits(code),
  entitled INTEGER NOT NULL CHECK(entitled IN (0,1)), requested INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'booked' CHECK(state IN ('booked','withdrawn','held','picked_up','returned','expired')),
  UNIQUE(visitor,window), UNIQUE(kit,window)
);
CREATE TABLE kit_pickups(
  booking TEXT PRIMARY KEY REFERENCES bag_bookings(code), receipt TEXT NOT NULL UNIQUE,
  occurred_at INTEGER NOT NULL, filed_at INTEGER NOT NULL CHECK(filed_at>=occurred_at), pieces INTEGER NOT NULL CHECK(pieces>0)
);
CREATE TABLE kit_returns(
 booking TEXT PRIMARY KEY REFERENCES kit_pickups(booking), receipt TEXT NOT NULL UNIQUE,
 returned_at INTEGER NOT NULL, pieces INTEGER NOT NULL CHECK(pieces>=0), condition TEXT NOT NULL CHECK(condition IN ('ready','held'))
);
CREATE TABLE attribution_ledgers(
  window TEXT PRIMARY KEY REFERENCES museum_windows(code), sealed_at INTEGER NOT NULL,
  signature TEXT NOT NULL UNIQUE, booked_count INTEGER NOT NULL CHECK(booked_count>=0),
  collected_count INTEGER NOT NULL CHECK(collected_count BETWEEN 0 AND booked_count),
  excluded_count INTEGER NOT NULL CHECK(excluded_count>=0)
);
CREATE TABLE attribution_outcomes(
  booking TEXT PRIMARY KEY REFERENCES bag_bookings(code), ledger TEXT NOT NULL REFERENCES attribution_ledgers(window),
  outcome TEXT NOT NULL CHECK(outcome IN ('picked_up','missed','excluded'))
);
CREATE TABLE forecast_cards(
  code TEXT PRIMARY KEY, window TEXT NOT NULL REFERENCES museum_windows(code), as_of INTEGER NOT NULL,
  history TEXT NOT NULL, result TEXT NOT NULL
);
CREATE TABLE reminder_batches(
  code TEXT PRIMARY KEY, window TEXT NOT NULL REFERENCES museum_windows(code), forecast TEXT NOT NULL REFERENCES forecast_cards(code),
  frozen_at INTEGER NOT NULL, released_at INTEGER, export_reference TEXT UNIQUE
);
CREATE TABLE reminder_holds(
  batch TEXT NOT NULL REFERENCES reminder_batches(code), booking TEXT NOT NULL REFERENCES bag_bookings(code),
  visitor_version INTEGER NOT NULL, kit_version INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'frozen' CHECK(state IN ('frozen','released','suppressed')),
  PRIMARY KEY(batch,booking)
);
CREATE TABLE museum_desk_events(
  id INTEGER PRIMARY KEY, subject TEXT NOT NULL, transition TEXT NOT NULL, detail TEXT NOT NULL
);
