# Bill Command Center — implementation notes

`Bill Command Center` is the cashier counter at
`/registration-desk/billing/command-center/`. It is built as an actual billing
counter — queue on the left, the selected patient's charge grid in the middle,
tender and collect on the right — not as a dashboard.

A dashboard version (bento KPI ribbon + hero) was built and rejected. It is
gone; nothing in this file describes it.

## Layout

```
┌ header ────────────────────────────────────────────────────────────────┐
│ eyebrow + title        search                 daybar KPIs + date        │
├ filter strip (date range · status · source · sort · apply · reset) ────┤
├─────────┬──────────────────────────────────┬───────────────────────────┤
│ queue   │ active bill                      │ tender                    │
│ 296px   │ fluid                            │ 322px                     │
│         │ patient bar                      │ amount due                │
│ patient │ charge grid  # · head · qty ·    │ method radios             │
│ rows,   │              rate · amount       │ reference                 │
│ expand  │ tfoot: subtotal / discount /     │ receipt lines             │
│ to see  │        bill total                │ collect button            │
│ bills + │ bill footer + slip link          │ payment mix (today)       │
│ lines   │                                  │                           │
├─────────┴──────────────────────────────────┴───────────────────────────┤
│ paid receipts ledger (paginated)                                        │
└─────────────────────────────────────────────────────────────────────────┘
```

The counter is never blank. With no `?patient=`, the view selects the first row
of the queue, and the queue itself is always populated from the database. An
empty counter only happens when there is genuinely nothing pending.

## Queue order

Rows are ordered by `queue_key` in `core/views.py`:

1. bills whose `last_seen` is today, earliest first — the people physically
   waiting get served first, first-come-first-served;
2. older unpaid bills as follow-up;
3. patients with no timestamped bill last.

The initially selected patient is therefore today's earliest arrival, not the
oldest debt.

## Charge grid derivation

`PatientBill` has no `quantity` / `unit_rate`, so line items are derived from
the relations that already exist (`build_command_lines`):

| bill source | lines come from |
|---|---|
| `service` | `ClinicalOrder` rows linked to the bill (`name`, `price`) |
| `pharmacy` | `PharmacyIssueLine` rows of the bill's issue (`medicine_name`, `quantity`, `unit_price`) |
| anything else | one line from `bill.description` at `bill.amount` |

Per-line discounts do not exist in the schema, so each line shows its gross and
the discount is applied once at bill level. The `tfoot` is therefore
`Subtotal − Discount = Bill total`, and `Subtotal` is the sum of line gross.

**Reconciliation guard:** if the derived line sum does not equal `bill.amount`
(e.g. a service bill repriced after the order snapshot), the grid collapses to
one line for `bill.amount`. The grid never displays arithmetic that does not add
up.

## Collecting

`bill_command_collect` (`POST /registration-desk/billing/command-center/collect/`)
collects every pending bill for the patient in one transaction, using the
existing `pay_bills()` helper — no new payment path.

POST fields: `patient`, `payment_method`, `payment_reference`.

- An unknown `payment_method` falls back to `cash` rather than erroring.
- No pending bills → informational message, redirect back to the counter.
- `ValidationError` / `OperationalError` / `IntegrityError` → error message,
  redirect back to the patient's counter view, nothing half-paid.
- Success → redirect to the consolidated visit slip
  (`visit_billing_slip`) when the receipt has a consultation, otherwise to the
  single bill slip (`patient_bill_slip`).
- Only `registration_desk` may collect; other roles are redirected away.

## Removing charges

Each line in the Active Bill grid can be removed before collection, and
**Clear all charges** removes every removable line for the patient:

- `bill_command_remove_line` (`POST .../command-center/remove-line/`) —
  fields `kind` (`service` | `pharmacy` | `bill`), `line_id`, `patient`.
- `bill_command_clear` (`POST .../command-center/clear/`) — field `patient`.

Both are Registration-Desk-only POSTs behind a confirmation prompt, and
both delegate to transactional helpers in `core/operations.py`
(`remove_counter_line`, `clear_patient_pending_charges`). Removal is always
a cancellation with an audit event (`bill_line_removed`), never a hard
delete, and only pending bills are touched:

- **Service:** the order must still be `Ordered` (not started). The order is
  cancelled and its bill cancelled — or reduced by the order price when the
  bill covers further services. Started/completed services stay locked.
- **Medicine:** the issue must still be `awaiting_payment`. The line's batch
  and prescription reservations are released, the bill is repriced from the
  remaining lines, and removing the last line cancels issue + bill.
  Handed-over (dispensed) issues stay locked.
- **Fee bills** (registration/doctor/appointment): the pending bill itself
  is cancelled.
- **Clear all** applies the same rules per line across the patient's pending
  bills: removable lines are removed, blocked lines are kept and reported
  back in a "Kept: …" warning.

Unpriced prescription lines (awaiting pharmacy price) carry no charge yet;
removing one (`kind="unpriced"`) cancels the unissued prescription balance
(`prescription_balance_cancelled` audit event), which is what takes it out
of the counter queue. Balances with stock already reserved stay blocked
until the pharmacy issue is cancelled. Clear-all sweeps these balances too,
including for patients with no pending bills at all.

## Frozen DOM contract

These must survive; tests and deep links depend on them.

1. `<details class="bill-pending-group">` — exactly this attribute string, no
   extra classes. `core/tests_bill_command_center.py` asserts it verbatim.
2. `id="pending-payments"` and `id="past-payments"` anchors —
   `reception_dashboard.html` links to them. The ledger renders whenever
   `filters.status != "pending"`.
3. GET parameter names: `q`, `patient`, `date_from`, `date_to`, `status`,
   `source`, `sort`.
4. Search result links keep the shape `?q=<query>&patient=<pk>`.
5. Bill descriptions, medicine names (`command_lines` for priced lines,
   unpriced prescription names), and `₹` amounts with two decimals must render.

## View context

```python
query                  # str
pending_bills          # list[PatientBill]  (pending, filtered)
pending_groups         # list[dict] {patient, bills, total, subtotal, discount,
                       #                  unpriced_prescriptions, line_count,
                       #                  waiting_days, last_seen, has_unpriced,
                       #                  doctor, visit_token}
paid_bills             # list[PatientBill]  (current page)
patients               # QuerySet[Patient] (only when query is set)
selected_patient       # Patient | None
selected_collect_url   # str ("" when nothing to collect)
post_consultation_count# int
today                  # date
kpi                    # dict
payment_mix            # list[dict]
filters                # dict
source_options         # list[dict]
status_options         # list[dict]
paid_page              # django Page
payment_methods        # list[tuple]  PatientBill.PaymentMethod.choices
active                 # dict      the bill currently loaded in the counter
```

### `active`

```python
{
  "group": dict | None,     # the pending_groups entry being worked on
  "lines": list[dict],      # {name, detail, qty, rate, gross}
  "subtotal": Decimal,      # sum of line gross
  "discount": Decimal,
  "total": Decimal,         # subtotal - discount, what the counter collects
  "unpriced_count": int,
  "bill_count": int,
  "visit_slip_url": str,    # consolidated slip for the active visit, or ""
  "slip_bills": list,       # single-bill slip links when no visit slip applies
}
```

### `kpi`

```python
{
  "pending_total": Decimal,     # sum of amount_due over filtered pending bills
  "pending_count": int,
  "pending_patients": int,      # distinct patients with a filtered pending bill
  "unpriced_count": int,
  "paid_today_amount": Decimal, # all collected today, ignores filters
  "paid_today_count": int,
  "open_bills": int,            # alias of pending_count
}
```

### `payment_mix`

Collected **today**, ignores the filter bar. One entry per method actually used,
ordered `cash, card, upi, credit, other`:

```python
{"method": "cash", "label": "Cash", "count": 3, "total": Decimal("1200.00")}
```

### Filter semantics

| filter | behaviour |
|---|---|
| `status=all` (default) | both sections |
| `status=pending` | pending only, ledger hidden |
| `status=paid` | ledger only, no active bill |
| `date_from` / `date_to` | `YYYY-MM-DD`; pending on `created_at__date`, paid on `paid_at__date` |
| `source` | a `PatientBill.Source` value, or `all` |
| `sort` | `newest`, `oldest`, `amount_high`, `amount_low`; applies to the paid list |

Invalid dates and unknown enum values fall back silently to the default — the
view never raises on bad query input.

## Sidebar focus rail

The counter is the widest screen in the app and the 260px sidebar is its biggest
competitor for width, so the counter collapses the sidebar to a **68px icon
rail** on arrival. This is page-scoped: it is driven by `body.bc-focus`, set by
`{% block body_class %}` in the counter template only. Every other workspace
keeps its normal sidebar.

What changes when collapsed:

- sidebar width `260px → 68px` (180ms transition, disabled under
  `prefers-reduced-motion`);
- `.brand-text`, `.nav-label`, `.nav-subtag`, `.profile-info` and
  `.sidebar-footer` are **clipped, not removed** (1px `clip` box), so each link
  keeps a real accessible name;
- `.nav-item` centres on its `.nav-icon`; the emergency card shrinks to its
  heartbeat tile and keeps its `.rd-intake-label` as the accessible name;
- `.container` loses its width cap. This is the part that actually matters:
  `style.css` caps it at 1220px and `mindbloom.css` at 1520px, so without
  lifting the cap the reclaimed sidebar width would just become page margin.

At `≥1440px` the charge grid gains roughly 190px; at 1920px the counter now
spans the full viewport instead of sitting in a 1220px column.

**Reversibility.** Collapsed is the server-rendered default, so there is no
layout flash on arrival. The topbar toggle (`#bcRailToggle`) writes the
operator's choice to `sessionStorage["hms.bc.sidebar"]`, and a small inline
script in `<head>` removes `bc-focus` before paint when that value is
`expanded`. The choice persists across in-app navigation for the life of the
tab; a new tab starts collapsed again. An explicit expand always wins — the page
does not re-collapse on every visit.

**Below 861px the rail does not apply.** The sidebar is already an overlay
drawer there (`display: none` + `body.reception-nav-open`), and the
`@media (min-width: 861px)` guard keeps the rail from fighting the drawer. The
drawer still opens at its full `min(86vw, 300px)` with labels restored.

## Styling

`static/css/billing_command_center.css`, loaded from the template's
`{% block page_styles %}`, after `style.css` and `mindbloom.css`. Every class is
`bc-`-prefixed; the only non-prefixed selectors are the frozen
`.bill-pending-group` hooks, scoped under `.bc-page`.

MindBloom tokens are reused for the palette (lavender `#9b87f8`, lime `#d4f150`,
canvas `#f5f4fa`) but the layout is a dense workspace, not a bento page. Lime is
reserved for the single primary action: Collect.

Breakpoints:

- `≤1280` — narrower rails, daybar drops to its own row
- `≤1080` — two columns; queue becomes a horizontal strip above bill + tender
- `≤860` — one column: queue, tender, bill
- `≤640` — daybar wraps 2-up, ledger rows become labelled cards

`@media print` hides the sidebar, topbar, search, filters, buttons, tender form,
receipt, payment mix, pager and the whole payment column (it exists only to take
money; the charge table's total already answers "how much"), and shows
`.bc-print-only`.

`core/tests_bill_command_center.py` covers grouping, search, KPIs, filters,
sorting, invalid input, payment mix, the active-bill selection and line
derivation, the reconciliation fallback, the collect endpoint (success,
nothing pending, bad method, wrong role, anonymous), and the focus rail
(collapsed by default, toggle present, restore-before-paint ordering, and
other pages keeping their normal sidebar).

Run:

```sh
.venv/bin/python manage.py collectstatic --noinput   # DEBUG=False uses the manifest
.venv/bin/python manage.py test core.tests_bill_command_center
```

## Known gaps (deliberately not built)

- Typed bill-head entry at the counter needs `PatientBill.Source.COUNTER` and a
  line-item model — a migration, not a UI change.
- No tax column, no prepaid/due deposit ledger, no "party payable".
- Per-line discounts are not supported by the schema; discount is bill level.
- Page-level horizontal overflow at 390px on `.topbar-right` comes from
  `base.html`, not from this page.
