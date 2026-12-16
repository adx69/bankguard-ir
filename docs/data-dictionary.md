# Data dictionary

All identifiers are fictional. Money is integer paise (`4999900` is ₹49,999.00). Times are stored in UTC as fixed-width text (`2026-03-18T20:43:00.000Z`), so string order equals time order; each record keeps its source timezone, and screens show local time with the zone.

## Source feeds (NDJSON, one object per line)

Unknown fields are rejected, so a label or generator flag cannot ride along. A bad line is quarantined with a reason code (`invalid_json`, `schema_error`, `bad_timestamp`, `clock_skew`, `bad_amount`, `unsupported_currency`, `conflicting_record_id`) and its raw text is kept. Re-importing an identical line is counted as a duplicate and changes nothing.

### `auth.ndjson`
| Field | Meaning |
|---|---|
| `rid` | Source record ID |
| `collected_at` | When the collector received it (becomes `ingested_at`) |
| `ts`, `tz` | When it happened, with offset; IANA zone of the source |
| `evt`, `outcome` | `LOGIN`, `LOGOUT` or `PWD_RESET`; `SUCCESS` or `FAILURE` |
| `cust`, `sess`, `dev`, `ip`, `host` | Customer, session, device, address, server |
| `method` | `password`, `password_otp` or `biometric` |

### `device.ndjson`
| Field | Meaning |
|---|---|
| `id`, `received`, `at_ms`, `zone` | Record ID, receipt time, event time in epoch milliseconds, zone |
| `action` | `ENROLL` or `REMOVE` |
| `customer_id`, `device_id`, `session_id`, `ip` | Who, which device, in which session, from where |
| `platform` | `android`, `ios` or `web` |
| `verification` | `old_device_approval` or `branch_kyc` (strong), `sms_otp` (weak) |

### `payment.ndjson`
| Field | Meaning |
|---|---|
| `entry_id`, `recorded_at`, `event_at`, `tz` | Record ID, receipt time, event time, zone |
| `state` | `INITIATED`, `AUTHORIZED`, `SETTLED`, `FAILED`, `REVERSED` or `CONFIRMATION` |
| `payment_ref`, `order_ref` | Payment and order identifiers; one order may carry more than one payment |
| `amount`, `currency` | Decimal rupees as text; only `INR` is accepted |
| `customer`, `payee`, `session`, `device`, `ip` | Parties and context |
| `processor_ref` | Processor reference on settlements; two distinct references for one order is a double charge |
| `confirmation` | On `CONFIRMATION` only: `response` (`approved`/`denied`) and `channel` (`callback`/`in_app`) |

### `dispute.ndjson` and the dispute form
| Field | Meaning |
|---|---|
| `dispute_id`, `received_at`, `filed_at`, `tz` | Record ID, receipt time, filing time, zone |
| `payment_ref`, `customer` | The disputed payment and who disputes it |
| `reason` | `not_recognised`, `duplicate_charge` or `wrong_amount` |
| `statement` | Customer's own words, up to 2000 characters. Untrusted: escaped on screen, never put in a prompt |

`periods.json` holds the reference, validation and test boundaries. They are operational dates, not labels, so the app may read them.

## Stored tables (SQLite, `var/bankguard.db`)

| Table | Kind | Contents |
|---|---|---|
| `imports` | append | One row per import: lines, accepted, duplicates, quarantined |
| `raw_records` | append | Every accepted line exactly as received, with SHA-256 |
| `quarantine` | append | Rejected lines with reason code and text |
| `events` | append | Normalised records: `event_id` (stable hash of source and record ID), `source`, `type`, `occurred_at`, `ingested_at`, `source_tz`, `user_id`, `session_id`, `device_id`, `ip`, `host`, `payment_id`, `order_id`, `payee_id`, `amount_paise`, `attrs` (JSON) |
| `alerts` | derived | One per rule firing, with rule version and evidence event IDs |
| `alert_groups` | derived | Repeats of one rule on one entity in a window, keeping every alert ID |
| `links` | derived | Candidate joins with weight, reasons and status `joined`, `weak` or `blocked` (with the guard that blocked it) |
| `incidents` | derived | Title, time span, customers, disputed payment, amount, score and its full breakdown (`score_body`) |
| `runs` | append | Each investigation as JSON: outcome, findings, unknowns, conflicts, trace, query log, counters, versions |
| `decisions` | append | Analyst action (`approve`, `override`, `request_more_evidence`), outcome for overrides, reason, analyst, time |
| `meta` | state | Data cut-off (`as_of`) and model status |

Derived tables are rebuilt from events; append-only tables are never touched by a rebuild.

## Event types

`login_success`, `login_failure`, `logout`, `password_reset`, `device_enrolled`, `device_removed`, `payment_initiated`, `payment_authorized`, `payment_settled`, `payment_failed`, `payment_reversed`, `customer_confirmation`, `dispute_opened`.

## Rules (`config/rules.toml`, `rules-1.0.0`)

`auth.failed_burst`, `auth.new_device_login`, `auth.unusual_hour`, `device.enrolled_before_payment`, `payment.amount_outlier`, `payment.velocity`, `payment.duplicate_settlement`, `dispute.opened`.

## Model features (`features-1.0.0`)

Computed only from records that occurred before the payment and had arrived by then: login hour rarity, device novelty, recent payment count and robust amount deviation, plus missingness flags. A customer with too little history is a cold start and is not scored.

## Evidence pack (`pack-1.0.0`)

| File | Contents |
|---|---|
| `timeline.json` | Every record in the incident and every record the run cited, in time order, with local time and the raw source line. Replay records are marked `hypothetical_replay_record` and have no raw line |
| `findings.json` | Outcome, the three explanations with filled and open slots, findings with cited event IDs, contradictions, unknowns |
| `entities.json` | Customers, sessions, devices, addresses, payments, orders, payees; alert groups; links with reasons; score breakdown |
| `audit.json` | Mode requested and actual with reason, counters, trace, query log with redacted parameters, scope, analyst decisions, model metadata |
| `playbook.md`, `playbook.json` | Steps from the policy, each with its policy section and findings or named unknowns |
| `manifest.json` | Pack, app, contracts, rules, scoring, policy and template versions; SHA-256 and size of each file; a note that checksums are not a signature |
