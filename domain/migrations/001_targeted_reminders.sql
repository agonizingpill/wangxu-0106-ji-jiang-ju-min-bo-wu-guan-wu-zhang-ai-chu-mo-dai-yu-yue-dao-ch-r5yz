-- Targeted reminder campaigns: stratified uplift from closed lottery controls.
CREATE TABLE target_campaigns(
  code TEXT PRIMARY KEY,
  window TEXT NOT NULL REFERENCES museum_windows(code),
  reserve_fraction TEXT NOT NULL,
  slots INTEGER NOT NULL CHECK(slots>=1),
  created_at INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'planned' CHECK(state IN ('planned','closed')),
  sealed_ledger TEXT,
  UNIQUE(window)
);
CREATE TABLE target_campaign_members(
  campaign TEXT NOT NULL REFERENCES target_campaigns(code),
  booking TEXT NOT NULL REFERENCES bag_bookings(code),
  visitor TEXT NOT NULL REFERENCES visitor_cards(code),
  stratum_key TEXT NOT NULL,
  day_type TEXT NOT NULL CHECK(day_type IN ('workday','weekend')),
  no_show_band TEXT NOT NULL,
  no_show_count INTEGER NOT NULL CHECK(no_show_count>=0),
  assignment TEXT NOT NULL CHECK(assignment IN ('treatment','control','lottery')),
  evidence_basis TEXT NOT NULL CHECK(evidence_basis IN ('positive_uplift','no_uplift','insufficient_stratum','insufficient_control')),
  uplift REAL,
  lottery_rank INTEGER NOT NULL,
  priority_rank INTEGER,
  -- selected: holds a reminder slot and may be sent; control: reserved lottery
  -- control, never sent; suppressed: consent withdrawn after selection;
  -- unselected: ranked beyond the available reminder slots.
  state TEXT NOT NULL DEFAULT 'selected'
    CHECK(state IN ('selected','control','suppressed','unselected')),
  opted_out INTEGER NOT NULL DEFAULT 0 CHECK(opted_out IN (0,1)),
  PRIMARY KEY(campaign,booking)
);
CREATE INDEX idx_target_member_visitor ON target_campaign_members(visitor);
CREATE INDEX idx_target_campaign_stratum ON target_campaign_members(campaign,stratum_key);
