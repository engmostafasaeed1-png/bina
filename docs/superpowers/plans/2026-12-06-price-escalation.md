# Contract Price Escalation Tracker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every project a Price escalation tool that records the contract's FIDIC-style price-adjustment formula, keeps a tenant library of monthly index values, computes the adjustment per payment period with cumulative total and forecast exposure, and warns when a threshold is crossed, an index value is missing or the cap is near.

**Architecture:** A new backend package `app/escalation` (models, a pure calculation module, library, setup/periods, view/warnings/export, AI suggestion, API) on new RLS tables (migration 0041), licensed by a new module key `price_escalation` that is sold alone. Results are computed on read; nothing derived is stored. PMO cost lines are read (never written) for an optional pre-fill when `pmo` is also licensed. CSV uploads are parsed with the standard library `csv` directly in the endpoint (no import wizard). The frontend adds a project tool `escalation` with Results, Setup and Indices tabs, following `frontend/components/escrow/`.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, Postgres RLS, pytest (backend); Next.js 15, next-intl, Tailwind v4, Vitest (frontend).

**Spec:** `docs/specs/2026-12-06-price-escalation-design.md`

## Global Constraints

- Module key is exactly `price_escalation`. It does not require `pmo` or `notices_claims`. The PMO pre-fill endpoint additionally needs `pmo` (403 `module_not_licensed` otherwise); the claims/notice link is returned only when `notices_claims` is readable.
- The tool works on projects of every `contract_role` (`employer`, `contractor`, `employer_agent`). `wording` is `"exposure"` for `employer` and `employer_agent`, `"claimable"` for `contractor`.
- Currency values exactly: `SAR`, `EGP`, `AED`, `QAR`, `USD`. Country values exactly: `SA`, `EG`, `AE`, `QA`, `other`. Index value status exactly: `provisional`, `final`. Threshold mode exactly: `excess`, `full` (set iff `threshold_pct` is set). Period source exactly: `manual`, `csv`, `pmo`.
- Columns: money `Numeric(20, 4)`; index values `Numeric(18, 6)` (> 0); fixed portion and weights `Numeric(7, 4)`; percentages `Numeric(7, 2)`. Months are stored as `date` on the first day of the month (check `extract(day from month) = 1`).
- Formula: `lag_months` 0–12 (default 0); 1–10 items; each weight > 0; fixed portion ≥ 0; **fixed + Σ weights == Decimal("1.0000") exactly, else 422 `weights_not_one`** (nothing stored); a series at most once per formula. Default base month = first day of the month of (`tender_date` − 28 days).
- Calculation: Pn = a + Σ bᵢ·(Iᵢn/Iᵢ0) with ratios unrounded, **Pn quantized to 6 places ROUND_HALF_EVEN**; money quantized to **2 places ROUND_HALF_EVEN**; d = Pn − 1; t = threshold/100; `full`: factor = d if |d| > t else 0; `excess`: factor = sign(d)·(|d| − t) if |d| > t else 0; no threshold: factor = d. **|d| == t → factor 0 and no warning.** Adjustments are symmetrical (negative when indices fall). Cap = contract value × cap%/100 on the absolute cumulative: applied = clamp(cum + raw, −cap, +cap) − cum. A missing value → Pn and adjustment `None`, never 0.
- Warnings exactly: `threshold_crossed` (severity `warn`), `index_missing` (`info`), `cap_near` (`warn`, when |cumulative| ≥ 90% of cap, actual periods only).
- CSV uploads: UTF-8 with or without BOM, header optional, at most 1 MB (413 `file_too_large`) and 2,000 rows; all or nothing — any bad row → 422 `csv_invalid` with `rows: [{row, error}]`. Month as `YYYY-MM` or `YYYY-MM-01`. Index CSV `month,value[,status]` (status default `final`); period CSV `month,amount[,note]`.
- A final index value never becomes provisional again: 409 `already_final`. Replacing a provisional value with a final one keeps the old figure in `provisional_value`. A series used in a formula cannot be deleted: 409 `series_in_use`. Periods and suggestion before setup: 409 `setup_required`.
- AI suggestion: clause text at most 20,000 characters (422 `clause_too_long`); job kind `escalation_suggest`; `_TASK_JOB["escalation_suggest"] = "analysis"`; tests use the fake/scripted backend only; no paid calls.
- Roles: read = `CAN_READ`; change setup, series, values and periods = `CAN_DECIDE`; CSV uploads = `CAN_UPLOAD`.
- Audit events (via `app.audit.record_event`, ids and figures only, no personal data): `escalation.series_saved`, `escalation.series_deleted`, `escalation.values_saved`, `escalation.values_uploaded`, `escalation.contract_saved`, `escalation.periods_saved`, `escalation.periods_uploaded`, `escalation.exported`, `escalation.suggestion_requested`.
- Never state that a law requires a formula, threshold or index; catalogue entries carry `verify_source: true` and no values. No runtime downloads. No new third-party libraries.
- English and Arabic for every string; dates (tender, base, completion) shown with Hijri beside Gregorian (`formatDual`); months shown Gregorian.
- Stage by path only; never `git add -A`. Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Backend tests: `MSYS_NO_PATHCONV=1 docker exec -e BINA_REQUIRE_DB=1 -w //repo/backend bina-e2e-api uv run --no-sync python -m pytest <path> -q`. Lint/types: `uv run --no-sync ruff check app tests`, `ruff format --check`, `mypy` (no path: CI checks tests too).
- Frontend tests: `cd frontend && npx vitest run <path> --maxWorkers=1`; `npx tsc --noEmit -p .`; `npx eslint <paths>`; `npx prettier --check <paths>`.

## Review Focus

1. **Threshold boundary:** |Pn − 1| exactly equal to the threshold (Pn `1.050000`, threshold 5) → adjustment `0.00` and no `threshold_crossed`; Pn `1.050333` → `832.50` and the warning. Tests in Tasks 2 and 5.
2. **Missing values:** a period month with no value for a formula series, or no base value → `pn is None`, `adjustment is None`, cumulative unchanged, `index_missing` raised; never 0, never a crash. Tests in Tasks 2 and 5.
3. **Provisional → final:** steel 2025-12 provisional 138.0 then final 139.2 → adjustment `85000.00`, revision `10000.00`; final → provisional refused 409 `already_final`. Tests in Tasks 2 and 3.
4. **Weights:** a + Σb = 0.95 or 1.0001 → 422 `weights_not_one` and no row written or changed. Test in Task 4.
5. **Licence alone:** `{"price_escalation"}` → setup, periods, view work; PMO pre-fill 403 `module_not_licensed`; no claims link. `{"pmo"}` alone → every escalation endpoint 403. Test in Task 4.
6. **Cap sequence:** the cap clamps the running cumulative in month order, both directions; a later negative period can bring a capped cumulative back below the cap. Test in Task 2.

---

## File map

Backend (`backend/`):
- `app/licensing/catalogue.py`, `app/demo/seed.py` (`DEMO_MODULES`) — licence key (Task 1)
- `alembic/versions/0041_price_escalation.py` (Task 1)
- `app/escalation/__init__.py`, `models.py` (Task 1), `calc.py` (Task 2), `catalogue.py` + `library.py` + `csvio.py` (Task 3), `setup.py` + `periods.py` (Task 4), `view.py` + `warnings.py` + `export.py` (Task 5), `prompts.py` + `suggest.py` (Task 6), `schemas.py` + `errors.py` + `api.py` (Tasks 3–6)
- `app/main.py` (include router, Task 3), `app/worker/queue.py` + `app/worker/handlers.py` + `app/ai/jobs.py` + `app/demo/scripted.py` (Task 6), `app/demo/seed.py` + `app/demo/pack.py` (Task 8)
- Tests under `tests/escalation/` (new `conftest.py` re-exporting the `tests/escrow/conftest.py` fixtures).

Frontend (`frontend/`):
- `lib/entitlements.ts` (Task 1); `lib/escalation-api.ts`, `components/escalation/*`, `app/[locale]/(portal)/projects/[id]/escalation/page.tsx`, `lib/nav.ts`, `lib/launchpad.ts`, `components/pmo/ToolHeader.tsx`, `messages/en.json`, `messages/ar.json`, `tests/escalation.test.tsx` (Task 7).

Docs: `docs/operations/release-notes.md`, `docs/operations/licensing.md` (Task 8).

---

### Task 1: Licence key `price_escalation`, tables (migration 0041) and models

**Files:**
- Modify: `backend/app/licensing/catalogue.py` (`ModuleKey` += `"price_escalation"`), `backend/app/demo/seed.py:160` (`DEMO_MODULES` += `"price_escalation"`), `frontend/lib/entitlements.ts:4-11` (`MODULE_KEYS` += `"price_escalation"`)
- Create: `backend/alembic/versions/0041_price_escalation.py` (`revision="0041_price_escalation"`, `down_revision="0040_escrow_money"`), `backend/app/escalation/__init__.py`, `backend/app/escalation/models.py`
- Test: `backend/tests/escalation/__init__.py`, `backend/tests/escalation/conftest.py`, `backend/tests/escalation/test_models.py`, `frontend/tests/entitlements.test.tsx`

**Interfaces (tables; every table has `id uuid pk default gen_random_uuid()`, `tenant_id`, `UniqueConstraint(tenant_id, id)`, `created_at`/`updated_at` timestamptz default now(), composite FKs on `(tenant_id, …)` like `0038_escrow`, and `enable_tenant_rls(table)`):**
- `escalation_series`: `name_en text`, `name_ar text`, `country` check in Global Constraints, `source text not null default ''`, `unit text not null default ''`, `catalogue_key text null`, `created_by text`; unique `(tenant_id, name_en)`.
- `escalation_index_values`: `series_id` FK (on delete cascade), `month date` check day = 1, `value numeric(18,6)` check > 0, `status` check `in ('provisional','final')`, `provisional_value numeric(18,6) null`, `note text null`, `updated_by text`; unique `(tenant_id, series_id, month)`.
- `escalation_contracts`: `project_id` FK projects (unique per tenant+project), `currency` check, `contract_value numeric(20,4)` check > 0, `completion_date date`, `tender_date date null`, `base_month date` check day = 1, `lag_months int not null default 0` check 0–12, `fixed_portion numeric(7,4)` check 0–1, `threshold_pct numeric(7,2) null` check 0–100, `threshold_mode text null` check `in ('excess','full')`, check `(threshold_pct is null) = (threshold_mode is null)`, `cap_pct numeric(7,2) null` check > 0 and ≤ 100, `pmo_party text null`, `clause_text text null`, `suggestion jsonb null`, `suggested_at timestamptz null`, `created_by text`.
- `escalation_formula_items`: `contract_id` FK (cascade), `position int`, `series_id` FK escalation_series (restrict), `weight numeric(7,4)` check > 0 and ≤ 1, `label text null`; unique `(tenant_id, contract_id, series_id)` and `(tenant_id, contract_id, position)`.
- `escalation_periods`: `contract_id` FK (cascade), `month date` check day = 1, `amount numeric(20,4)` check ≥ 0, `source` check `in ('manual','csv','pmo')`, `note text null`; unique `(tenant_id, contract_id, month)`.
- The migration also replaces the `jobs` kind check with the 0039 list plus `"escalation_suggest"` (copy `_set_job_kinds` from `0039_escrow_report_job.py`; downgrade deletes `escalation_suggest` jobs and restores the 0039 list), and drops the tables in reverse order on downgrade.
- Models in `app/escalation/models.py`: `EscalationSeries`, `EscalationIndexValue`, `EscalationContract`, `EscalationFormulaItem`, `EscalationPeriod`.
- `tests/escalation/conftest.py` re-exports the `tests/escrow/conftest.py` fixtures and adds `async def make_project(owner_engine, store, tenant, role: ContractRole = "employer") -> uuid.UUID` (like `developer_project`, any role).

- [ ] **Step 1: Write the failing tests** in `test_models.py`: `test_rls_hides_other_tenants_series` (a series per tenant via `owner_engine`; `tenant_session(t1)` sees only its own); `test_month_must_be_first_day` (`2025-12-15` → `IntegrityError`); `test_one_value_per_series_month`; `test_threshold_mode_needs_threshold` (mode without pct → `IntegrityError`); `test_lag_range` (13 → `IntegrityError`); `test_job_kind_escalation_suggest_accepted` (raw insert into `jobs` with kind `escalation_suggest` succeeds); and in `frontend/tests/entitlements.test.tsx` `MODULE_KEYS contains price_escalation`.
- [ ] **Step 2: Run** → FAIL (no tables, unknown key).
- [ ] **Step 3: Implement** the key, migration and models.
- [ ] **Step 4: Run** `tests/escalation tests/licensing tests/demo/test_wipe.py` → PASS (the wipe test discovers tenant tables itself); frontend test → PASS.
- [ ] **Step 5: Commit** `feat(escalation): price_escalation licence key and escalation tables`.

### Task 2: Calculation engine (pure)

**Files:**
- Create: `backend/app/escalation/calc.py`
- Test: `backend/tests/escalation/test_calc.py` (no database)

**Interfaces:**
```python
Status = Literal["provisional", "final"]
Mode = Literal["excess", "full"]

class FormulaError(ValueError):            # .code: "weights_not_one" | "no_items" | "too_many_items" | "duplicate_series" | "bad_weight"
    code: str

@dataclass(frozen=True)
class IndexPoint:
    value: Decimal
    status: Status
    provisional_value: Decimal | None = None

Values = Mapping[uuid.UUID, Mapping[date, IndexPoint]]   # series_id -> month -> point

@dataclass(frozen=True)
class Formula:
    fixed: Decimal
    weights: Mapping[uuid.UUID, Decimal]     # series_id -> b, insertion order = display order
    base_month: date
    lag_months: int
    threshold_pct: Decimal | None
    threshold_mode: Mode | None
    cap_pct: Decimal | None
    contract_value: Decimal
    completion_date: date

@dataclass(frozen=True)
class PeriodInput:
    month: date
    amount: Decimal

@dataclass(frozen=True)
class PeriodResult:
    month: date
    index_month: date
    amount: Decimal
    pn: Decimal | None
    factor: Decimal | None
    raw: Decimal | None
    adjustment: Decimal | None
    cumulative: Decimal
    provisional: bool
    capped: bool
    revision: Decimal | None
    missing: tuple[uuid.UUID, ...]

@dataclass(frozen=True)
class Forecast:
    remaining_value: Decimal
    months: int
    monthly_amount: Decimal
    pn: Decimal | None
    adjustment: Decimal | None
    provisional: bool
    exposure: Decimal | None                 # cumulative + adjustment; None when pn is None

@dataclass(frozen=True)
class Calculation:
    periods: list[PeriodResult]
    cumulative: Decimal
    cap_amount: Decimal | None
    base_missing: tuple[uuid.UUID, ...]
    forecast: Forecast

def first_of_month(d: date) -> date
def add_months(month: date, n: int) -> date
def default_base_month(tender_date: date) -> date            # first_of_month(tender_date - 28 days)
def check_formula(fixed: Decimal, weights: Sequence[tuple[uuid.UUID, Decimal]]) -> None   # raises FormulaError
def price_factor(formula: Formula, values: Values, month: date, *, use_provisional: bool = False) -> tuple[Decimal | None, bool, tuple[uuid.UUID, ...]]   # (pn, provisional, missing)
def adjustment_factor(pn: Decimal, threshold_pct: Decimal | None, mode: Mode | None) -> Decimal
def calculate(formula: Formula, values: Values, periods: Sequence[PeriodInput], today: date) -> Calculation
```
- Rules: exactly the Global Constraints formulas. `price_factor` looks up `add_months(month, -lag)` for Iᵢn and `base_month` for Iᵢ0; `use_provisional=True` uses `provisional_value` where set (the revision pass). `calculate` sorts periods by month, runs the cap sequence twice (now, and with provisional figures when any used point has `provisional_value`) and sets `revision` = now − then for those periods (else `None`). Forecast per spec §5.4: remaining = max(0, value − Σ amounts); months from `add_months(last_period, 1)` (or `first_of_month(today)` with no periods) to `first_of_month(completion_date)` inclusive, at least 1 when remaining > 0, 0 when remaining is 0; latest point of each series = its greatest month (any status); monthly = (remaining / months) quantized to 2 places, last month takes the remainder; each month priced at the latest Pn with the threshold and the cap continuing from the actual cumulative.

- [ ] **Step 1: Write the failing tests** using the spec §5.4 worked example as a fixture `example()` (contract value 20,000,000; completion 2026-06-30; base month 2025-01; a 0.20; steel 0.40 / cement 0.25 / diesel 0.15; base 120.0 / 95.0 / 80.0; 2025-12 = 138.0 / 99.75 / 84.0; periods: 2025-11 amount 10,000,000 with values equal to base, 2025-12 amount 2,500,000):
  - `test_default_base_month_28_days_before_tender`: `default_base_month(date(2025, 2, 10)) == date(2025, 1, 1)`; `default_base_month(date(2025, 1, 20)) == date(2024, 12, 1)`.
  - `test_check_formula_sum_must_be_one`: 0.20 + 0.40 + 0.25 + 0.10 → `FormulaError` with `code == "weights_not_one"`; 0.20 + 0.40 + 0.25 + 0.1501 → same; 0.20 + 0.40 + 0.25 + 0.15 → passes; duplicate series → `"duplicate_series"`; 11 items → `"too_many_items"`; weight 0 → `"bad_weight"`.
  - `test_worked_example_pn`: `price_factor(..., date(2025, 12, 1))[0] == Decimal("1.080000")`.
  - `test_worked_example_excess`: threshold 5 excess → 2025-12 `adjustment == Decimal("75000.00")`, 2025-11 `adjustment == Decimal("0.00")`, `cumulative == Decimal("75000.00")`.
  - `test_worked_example_full_and_no_threshold`: full → `Decimal("200000.00")`; no threshold → `Decimal("200000.00")`.
  - `test_threshold_exactly_equal_gives_zero` (Review Focus 1): 2025-12 values 127.5 / 100.9375 / 85.0 → `pn == Decimal("1.050000")`, `adjustment == Decimal("0.00")`.
  - `test_threshold_just_above`: steel 127.6 → `pn == Decimal("1.050333")`, `adjustment == Decimal("832.50")`.
  - `test_negative_move_is_symmetrical`: all 2025-12 ratios 0.90 (108.0 / 85.5 / 72.0), excess 5 → Pn 0.920000, adjustment `Decimal("-75000.00")`.
  - `test_lag_uses_earlier_month`: lag 1 → the 2025-12 period uses 2025-11 values (`index_month == date(2025, 11, 1)`).
  - `test_missing_value_is_none_not_zero` (Review Focus 2): delete cement 2025-12 → that period `pn is None`, `adjustment is None`, `missing == (cement_id,)`, `cumulative == Decimal("0.00")`.
  - `test_missing_base_makes_all_none`: delete steel 2025-01 → every period `pn is None`, `base_missing == (steel_id,)`.
  - `test_provisional_flag`: steel 2025-12 provisional → 2025-12 `provisional is True`, 2025-11 `False`.
  - `test_revision_after_final` (Review Focus 3): steel 2025-12 `IndexPoint(Decimal("139.2"), "final", Decimal("138.0"))` → `adjustment == Decimal("85000.00")`, `revision == Decimal("10000.00")`; 2025-11 `revision is None`.
  - `test_cap_clamps_sequence` (Review Focus 6): cap 0.5 (100,000), full → 2025-12 `raw == Decimal("200000.00")`, `adjustment == Decimal("100000.00")`, `capped is True`, `cumulative == Decimal("100000.00")`; add a 2026-01 period 2,500,000 with all ratios 0.92 (Pn 0.936000, full factor −0.064) → `adjustment == Decimal("-160000.00")`, `capped is False`, `cumulative == Decimal("-60000.00")`.
  - `test_forecast_worked_example`: excess → `remaining_value == Decimal("7500000.00")`, `months == 6`, `monthly_amount == Decimal("1250000.00")`, `adjustment == Decimal("225000.00")`, `exposure == Decimal("300000.00")`; full → `adjustment == Decimal("600000.00")`.
  - `test_forecast_after_completion_is_one_month`: completion 2025-12-31 → `months == 1`, `monthly_amount == Decimal("7500000.00")`.
  - `test_forecast_nothing_remaining`: periods summing to the contract value → `remaining_value == 0`, `months == 0`, `adjustment == Decimal("0.00")`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(escalation): price adjustment calculation with threshold, cap, revision and forecast`.

### Task 3: Index library API (series, values, CSV, catalogue)

**Files:**
- Create: `backend/app/escalation/catalogue.py`, `library.py`, `csvio.py`, `schemas.py`, `errors.py`, `api.py`; Modify: `backend/app/main.py` (include `escalation_router` after the escrow router)
- Test: `backend/tests/escalation/test_library_api.py`, `backend/tests/escalation/test_csvio.py`

**Interfaces:**
- `router = APIRouter(tags=["escalation"], dependencies=[Depends(module_guard("price_escalation"))])`; `EscalationError(status: int, code: str, extra: dict | None)` with an exception handler like `app/escrow/errors.py`.
- `catalogue.py`: `@dataclass(frozen=True) CatalogueEntry(key, name_en, name_ar, country, source, unit, verify_source: bool = True)`; `CATALOGUE: Final[tuple[CatalogueEntry, ...]]` with keys `sa_gastat_steel_rebar`, `sa_gastat_cement`, `sa_gastat_ready_mix`, `sa_gastat_diesel`, `eg_capmas_steel`, `eg_capmas_cement`, `sa_sama_usd`, `eg_cbe_usd`, `ae_construction_materials`, `qa_construction_materials`. Names and source text only; no values; no text saying any law requires them.
- `csvio.py`: `@dataclass RowError(row: int, error: str)`; `def parse_index_csv(data: bytes) -> list[tuple[date, Decimal, Status]]` and `def parse_period_csv(data: bytes) -> list[tuple[date, Decimal, str | None]]` — raise `CsvInvalid(rows: list[RowError])` (errors: `bad_month`, `bad_value`, `bad_status`, `duplicate_month`, `too_many_rows`); header row detected when its first cell is not a month; BOM stripped.
- `library.py`: `async def list_series(session) -> list[SeriesView]` (with latest month/value/status); `async def save_series(session, user, series_id: uuid | None, body: SeriesIn) -> EscalationSeries`; `async def delete_series(session, user, series_id)` (409 `series_in_use`); `async def save_values(session, user, series_id, values: list[ValueIn], *, source: Literal["manual", "csv"]) -> ValuesSaved(created: int, updated: int)` — upsert by month; provisional → final keeps the old value in `provisional_value` (only when the value changes); final → provisional → 409 `already_final` (whole request refused).
- Endpoints: `GET /escalation/catalogue` → `list[CatalogueEntry]`; `GET /escalation/series`; `POST /escalation/series` (201) and `PATCH /escalation/series/{id}` body `SeriesIn(name_en, name_ar, country, source, unit, catalogue_key | None)` (unknown `catalogue_key` → 422); `DELETE /escalation/series/{id}` (204); `GET /escalation/series/{id}/values` → `list[ValueView(month, value, status, provisional_value, note)]` ordered by month; `PUT /escalation/series/{id}/values` body `list[ValueIn(month, value, status, note | None)]` (month not on day 1 → 422); `POST /escalation/series/{id}/values/csv` multipart `file` (CAN_UPLOAD; 413 `file_too_large` over 1 MB). Audits per Global Constraints with `{series_id, created, updated}`.

- [ ] **Step 1: Write the failing tests:**
  - `test_csvio.py`: `test_parse_index_csv_with_header_and_bom` (`"﻿month,value,status\n2025-01,120.0,final\n2025-02-01,121.5,provisional\n"` → two rows, months `date(2025,1,1)`, `date(2025,2,1)`); `test_status_defaults_to_final`; `test_bad_rows_listed` (`2025-13,1` and `2025-03,abc` → `CsvInvalid` with rows `[RowError(1,"bad_month"), RowError(2,"bad_value")]` counted without the header); `test_negative_or_zero_value_refused`; `test_duplicate_month_refused`; `test_2001_rows_refused`.
  - `test_library_api.py`: `test_viewer_reads_cannot_write` (POST series as viewer → 403); `test_series_roundtrip_and_latest_value`; `test_catalogue_names_only` (every entry `verify_source is True`, no entry has a value field); `test_csv_upload_upserts` (upload, then upload again with one changed month → `created == 0`, `updated == 1`); `test_csv_invalid_saves_nothing` (one bad row in three → 422 `csv_invalid`, no value stored); `test_csv_upload_needs_upload_role` (viewer → 403); `test_provisional_replaced_by_final_keeps_old` (138.0 provisional → 139.2 final → `provisional_value == Decimal("138.000000")`); `test_final_cannot_become_provisional` (409 `already_final`, Review Focus 3); `test_delete_series_in_use_409` (insert a formula item directly → 409 `series_in_use`); `test_needs_licence` (licence `{"pmo"}` → GET `/escalation/series` 403 `module_not_licensed`); `test_audit_has_no_personal_data` (the events' `data` keys are only ids and counts).
- [ ] **Step 2–4:** run → FAIL; implement; run `tests/escalation` → PASS.
- [ ] **Step 5: Commit** `feat(escalation): index library with CSV upload and a names-only catalogue`.

### Task 4: Contract setup, periods and the PMO pre-fill

**Files:**
- Create: `backend/app/escalation/setup.py`, `backend/app/escalation/periods.py`; Modify: `backend/app/escalation/api.py`, `schemas.py`
- Test: `backend/tests/escalation/test_setup_api.py`, `backend/tests/escalation/test_periods_api.py`

**Interfaces:**
- `ContractIn(currency, contract_value: Decimal, completion_date: date, tender_date: date | None, base_month: date | None, lag_months: int = 0, fixed_portion: Decimal, items: list[ItemIn(series_id, weight: Decimal, label: str | None)], threshold_pct: Decimal | None, threshold_mode: Mode | None, cap_pct: Decimal | None, pmo_party: str | None)`; `base_month` None → `default_base_month(tender_date)`; both None → 422 `base_month_required`; mode/threshold mismatch → 422 `threshold_mode_mismatch`; `check_formula` failures → 422 with the `FormulaError.code` (Review Focus 4: validated before any write).
- `setup.py`: `async def load_project(session, project_id) -> Project` (404 `project_not_found`); `async def save_contract(session, user, project_id, body: ContractIn) -> EscalationContract` (create or update; replaces items; audit `escalation.contract_saved` with `{contract_id, fixed_portion, weights: {series_id: weight}, threshold_pct, threshold_mode, cap_pct, lag_months, base_month}`); `async def require_contract(session, project_id) -> EscalationContract` (409 `setup_required`).
- `periods.py`: `async def save_periods(session, user, contract, rows: list[PeriodIn(month, amount, source="manual", note=None)]) -> None` (replaces the list); `async def upsert_periods(session, user, contract, rows, *, source: Literal["csv"]) -> ValuesSaved`; `async def pmo_proposal(session, project: Project, contract) -> PmoProposal(rows: list[PeriodIn], skipped_other_currency: int)` — current `CostLine`s (`superseded_at is None`, `flag is None`) of the project, kind `customer_invoice` when `contract_role == "contractor"`, else `supplier_invoice` filtered by `lower(party) == lower(pmo_party)` when `pmo_party` is set; grouped by `first_of_month(posting_date)`, summing `amount_project` where `project_currency == contract.currency` (others counted in `skipped_other_currency`); `source="pmo"`; nothing written.
- Endpoints: `PUT /projects/{p}/escalation` (CAN_DECIDE) → `EscalationView` (define it in `schemas.py` now with the Task 5 fields; until Task 5 `results=None`, `warnings=[]`); `PUT /projects/{p}/escalation/periods` (CAN_DECIDE); `POST /projects/{p}/escalation/periods/csv` (CAN_UPLOAD); `GET /projects/{p}/escalation/pmo-periods` (CAN_READ) — the handler loads `state.load_entitlements` and raises `LicenceDenied("module_not_licensed")` unless `"pmo"` is licensed (router scope stays `price_escalation` for the route-walk test).

- [ ] **Step 1: Write the failing tests:**
  - `test_setup_api.py`: `test_setup_roundtrip_worked_example` (PUT the spec example with `tender_date=2025-02-10`, no `base_month` → stored `base_month == "2025-01-01"`); `test_weights_not_one_422_nothing_stored` (fixed 0.20 + 0.40 + 0.25 + 0.10 → 422 `weights_not_one`; then also on an existing setup: its items and fixed portion are unchanged — Review Focus 4); `test_weights_over_one_422` (sum 1.0001); `test_threshold_mode_mismatch_422`; `test_unknown_currency_422` (`"EUR"`); `test_works_on_every_role` (employer, contractor, employer_agent projects each PUT → 200); `test_viewer_cannot_change_setup` (403); `test_licence_alone_and_pmo_alone` (Review Focus 5: `{"price_escalation"}` → PUT setup 200, PUT periods 200, GET `pmo-periods` 403 `module_not_licensed`; `{"pmo"}` → PUT setup 403 `module_not_licensed`).
  - `test_periods_api.py`: `test_periods_before_setup_409` (`setup_required`); `test_periods_replace_list`; `test_negative_amount_422`; `test_periods_csv_upsert_needs_upload_role`; `test_pmo_proposal_contractor_uses_customer_invoices` (insert cost lines via `owner_engine`: two `customer_invoice` lines in 2025-11 of 1,000,000 and 500,000 SAR, one `supplier_invoice` → rows `[{"month": "2025-11-01", "amount": "1500000.0000", "source": "pmo"}]`); `test_pmo_proposal_employer_filters_party_and_currency` (supplier invoices of two parties and one in USD → only the matching SAR party, `skipped_other_currency == 1`); `test_pmo_proposal_writes_nothing` (no `escalation_periods` rows after the GET).
- [ ] **Step 2–4:** FAIL; implement; PASS (`tests/escalation tests/licensing`).
- [ ] **Step 5: Commit** `feat(escalation): contract formula setup, periods and PMO pre-fill`.

### Task 5: Results view, warnings and CSV export

**Files:**
- Create: `backend/app/escalation/view.py`, `backend/app/escalation/warnings.py`, `backend/app/escalation/export.py`; Modify: `backend/app/escalation/api.py`, `schemas.py`
- Test: `backend/tests/escalation/test_view_api.py`, `backend/tests/escalation/test_warnings.py`, `backend/tests/escalation/test_export.py`

**Interfaces:**
- `view.py`: `async def load_inputs(session, contract) -> tuple[Formula, Values, list[PeriodInput]]`; `async def escalation_view(session, user, project_id, today: date) -> EscalationView` with `EscalationView(contract: ContractView | None, items: list[ItemView(series_id, name_en, name_ar, weight, label, base_value: Decimal | None)], results: ResultsView | None, warnings: list[WarningView], wording: Literal["exposure", "claimable"], pmo_available: bool, claims_link: str | None, suggestion: SuggestionView | None)`; `ResultsView(periods: list[PeriodView], cumulative, cap_amount, cap_used_pct: Decimal | None, forecast: ForecastView, latest_pn: Decimal | None, ratios: list[RatioSeries(series_id, points: list[(month, ratio | None)])])` for the chart. Decimals serialized as strings. `today` = Riyadh date. `claims_link` (only when `notices_claims` is readable and a `threshold_crossed` warning exists): `"contract?tab=claims"` for `employer`, `"deadlines"` for `contractor` and `employer_agent` (the frontend prefixes the project path).
- `warnings.py`: `WarningKind = Literal["threshold_crossed", "index_missing", "cap_near"]`; `@dataclass(frozen=True) Warning(kind, severity: Literal["info", "warn"], month: date | None, figures: dict[str, str])`; `def warnings_for(calc: Calculation, formula: Formula, series_names: Mapping[uuid.UUID, str]) -> list[Warning]`:
  - `threshold_crossed` (warn): the latest period with `pn` not None has `abs(pn − 1) × 100 > threshold_pct` (strict); none when `threshold_pct` is None; figures `{pn, move_pct, threshold_pct}`.
  - `index_missing` (info): one for the base month when `base_missing`, else one per period with `missing`; figures `{series: "Steel, Cement"}`.
  - `cap_near` (warn): `cap_amount` set and `abs(cumulative) >= cap_amount × Decimal("0.9")`; figures `{cumulative, cap_amount, used_pct}`.
- `export.py`: `def export_csv(view: EscalationView, lang: Literal["en", "ar"]) -> bytes` — UTF-8 with BOM; header lines `# base_month`, `# fixed_portion`, one `# <series>: weight, base value` per item; then columns `month, amount, <one per series>, pn, factor, adjustment, cumulative, provisional, capped, revision` (localized headings); not-available cells empty.
- Endpoints: `GET /projects/{p}/escalation` → `EscalationView` (200 with `contract=None` before setup); `GET /projects/{p}/escalation/export.csv?lang=en|ar` → `text/csv` attachment `escalation-{project_code}.csv`, `Cache-Control: no-store`, audit `escalation.exported`.

- [ ] **Step 1: Write the failing tests:**
  - `test_view_api.py`: `test_view_before_setup` (`contract is None`, `results is None`, `warnings == []`); `test_view_worked_example` (library + setup + values + periods via the API; `results.periods[-1].adjustment == "75000.00"`, `results.cumulative == "75000.00"`, `results.forecast.adjustment == "225000.00"`, `results.forecast.exposure == "300000.00"`); `test_view_shows_revision_after_final_value` (`revision == "10000.00"`); `test_wording_by_role` (employer → `"exposure"`, contractor → `"claimable"`, employer_agent → `"exposure"`); `test_claims_link_only_with_notices_licence` (with `{"price_escalation","notices_claims"}` and a crossed threshold → employer `claims_link == "contract?tab=claims"`, contractor `"deadlines"`; with `{"price_escalation"}` → `None`); `test_pmo_available_flag`.
  - `test_warnings.py` (pure, on `calculate` results): `test_threshold_crossed_on_latest` (worked example, threshold 5 → one `threshold_crossed`, severity `warn`); `test_threshold_exactly_equal_no_warning` (Pn 1.050000 → none, Review Focus 1); `test_threshold_crossed_only_latest_counts` (an earlier period above, the latest below → none); `test_no_threshold_no_warning`; `test_index_missing_per_period_and_base` (Review Focus 2); `test_cap_near_boundary` (cap 100,000: cumulative 89,999.99 → none; 90,000.00 → `cap_near`; 100,000.00 → `cap_near`).
  - `test_export.py`: `test_export_rows_and_bom` (starts with `﻿`; one data row per period; the 2025-12 row has `1.080000` and `75000.00`; a missing period has empty `pn` and `adjustment` cells); `test_export_arabic_headings`; `test_export_audited`.
- [ ] **Step 2–4:** FAIL; implement; PASS.
- [ ] **Step 5: Commit** `feat(escalation): results view, warnings and CSV export`.

### Task 6: "Suggest from contract" (optional AI)

**Files:**
- Create: `backend/app/escalation/prompts.py`, `backend/app/escalation/suggest.py`; Modify: `backend/app/worker/queue.py` (`JobKind` += `"escalation_suggest"`), `backend/app/licensing/catalogue.py` (`JOB_MODULES["escalation_suggest"] = "price_escalation"`), `backend/app/ai/jobs.py` (`_TASK_JOB["escalation_suggest"] = "analysis"`), `backend/app/worker/handlers.py` (handler + skip handler like `escrow_report`), `backend/app/demo/scripted.py`, `backend/app/escalation/api.py`
- Test: `backend/tests/escalation/test_suggest.py`

**Interfaces:**
- `prompts.py`: `ESCALATION_SUGGEST_TASK: Final = "escalation_suggest"`, `ESCALATION_SUGGEST_PROMPT_VERSION: Final = "1"`, `ESCALATION_SUGGEST_SYSTEM: Final[str]` — use only the clause text; never add a figure not in it; write `none` for anything the clause does not state; reply only in the line format: `fixed_portion: <decimal|none>`, one `item: <description> | <weight decimal>` per index, `base_date_rule: <text|none>`, `lag_months: <int|none>`, `threshold_pct: <decimal|none>`, `threshold_mode: <excess|full|none>`, `cap_pct: <decimal|none>`. Not part of `FEATURE_PROMPTS_SHA256`; pin its own sha256 in the test like `tests/escrow/test_report_ai.py`.
- `suggest.py`: `@dataclass(frozen=True) Suggestion(fixed_portion: Decimal | None, items: list[SuggestedItem(description: str, weight: Decimal)], base_date_rule: str | None, lag_months: int | None, threshold_pct: Decimal | None, threshold_mode: Mode | None, cap_pct: Decimal | None, weights_sum: Decimal | None)` (`weights_sum` = fixed portion + Σ item weights, None when the fixed portion is missing); `def parse_suggestion(text: str) -> Suggestion | None` (None when no recognised line; unknown lines ignored; bad numbers → that field None); `async def escalation_suggest(ctx, job)` — `AskRequest(question=clause_text, documents=[], instructions=..., task=ESCALATION_SUGGEST_TASK)` through `ctx.backends.for_tenant`, following `app/escrow/report.py` (timeout 120 s, `JobStepError`/`JobEndedError`, `NO_AI` → `queue.skip`); stores `suggestion` (JSON of `Suggestion`) and `suggested_at`; unparseable answer → job error `unreadable_answer`, setup unchanged. Never writes `fixed_portion`, items or any formula column.
- Endpoint: `POST /projects/{p}/escalation/suggest` body `{clause_text: str}` (CAN_DECIDE; 409 `setup_required` when no setup row — the Setup screen saves the minimum first; 422 `clause_too_long` over 20,000 chars) → 202 `{job_id}`; stores `clause_text`, clears the old suggestion, audit `escalation.suggestion_requested` with `{contract_id, chars}` (not the text). `EscalationView.suggestion` = `SuggestionView(status: Literal["pending", "ready", "skipped", "failed"], suggestion: Suggestion | None, suggested_at)` from the latest `escalation_suggest` job of the contract.
- Scripted demo backend returns, for task `escalation_suggest`, the fixed answer `fixed_portion: 0.20` / `item: Reinforcing steel | 0.35` / `item: Cement | 0.20` / `item: Ready-mix concrete | 0.15` / `item: Diesel | 0.10` / `base_date_rule: 28 days before the latest date for submission of the Tender` / `lag_months: 0` / `threshold_pct: 5` / `threshold_mode: excess` / `cap_pct: 10`.

- [ ] **Step 1: Write the failing tests:** `test_parse_suggestion_full` (the scripted answer → `fixed_portion == Decimal("0.20")`, 4 items, `weights_sum == Decimal("1.00")`, `threshold_mode == "excess"`, `cap_pct == Decimal("10")`); `test_parse_suggestion_none_fields` (`threshold_pct: none` → `None`); `test_parse_garbage_is_none`; `test_job_stores_suggestion_with_fake_backend_and_leaves_formula` (setup fixed 0.30 before; after the job `suggestion.fixed_portion == "0.20"` and the stored `fixed_portion` is still `0.3000`); `test_job_skipped_without_provider`; `test_clause_too_long_422` (20,001 chars); `test_suggest_needs_setup_409`; `test_audit_has_no_clause_text`; `test_escalation_prompt_hash_pinned`.
- [ ] **Step 2–4:** FAIL; implement; PASS (`tests/escalation tests/ai tests/worker`).
- [ ] **Step 5: Commit** `feat(escalation): optional AI suggestion of the formula from the contract clause`.

### Task 7: Frontend — Price escalation tool (Results, Setup, Indices)

**Files:**
- Create: `frontend/lib/escalation-api.ts`, `frontend/components/escalation/EscalationResults.tsx`, `PeriodsEditor.tsx`, `EscalationSetup.tsx`, `SuggestFromClause.tsx`, `EscalationIndices.tsx`, `useEscalation.ts`, `frontend/app/[locale]/(portal)/projects/[id]/escalation/page.tsx`
- Modify: `frontend/lib/nav.ts` (`"escalation"` in `PROJECT_TOOLS` after `"escrow"`; `TOOLS.escalation = { icon: "trending-up", module: "price_escalation" }` — use an existing icon if `trending-up` is absent), `frontend/components/pmo/ToolHeader.tsx`, `frontend/lib/launchpad.ts` (module tile `escalation` with `module: "price_escalation"` and functions `{ key: "results", tool: "escalation" }`, `{ key: "indices", tool: "escalation", rest: "?tab=indices" }`), `messages/en.json`, `messages/ar.json` (namespace `escalation`, tool name, `home.functions.escalation.*`, guide)
- Test: `frontend/tests/escalation.test.tsx`

**Interfaces:**
- `escalation-api.ts` mirrors Tasks 3–6: `getEscalation(projectId)`, `saveContract`, `savePeriods`, `uploadPeriodsCsv`, `getPmoPeriods`, `exportHref(projectId, lang)`, `requestSuggestion`, `getCatalogue`, `listSeries`, `saveSeries`, `deleteSeries`, `getValues`, `saveValues`, `uploadValuesCsv`; writes go through `written(..., OVERVIEW_PREFIX)` like `escrow-api.ts`. Money and figures stay strings; formatting with the contract currency via the existing number formatter.
- Page: `?tab=results|setup|indices` via `LinkTabs`/`pickTab`; shown when `isReadable(ent, "price_escalation")`; before setup, Results shows `EmptyState` with a link to Setup.
- Results: warnings on top (threshold_crossed with "Start a claim/notice" link to `` `/projects/${id}/${claims_link}` `` only when `claims_link` is set); `SummaryStrip` (cumulative, forecast, exposure — titled by `wording` —, latest Pn, cap used %); `DataTable` of periods (month, amount, Pn, adjustment, cumulative, badges `provisional` / `capped` / `revision ±x`, "not available" for null); `TrendChart` (`components/ui/ChartsMore`) with cumulative adjustment and one ratio series per index; forecast card; "Export CSV"; `PeriodsEditor` (rows add/edit/remove, CSV upload, "Fill from PMO" only when `pmo_available`, the proposal shown in a confirm step with the skipped-currency count before saving).
- Setup: currency select, contract value, completion date and tender date with `formatDual` beside them, base month (pre-filled from tender date − 28 days, editable), lag, fixed portion and items (series picker from the library, weight, label) with a live sum "a + Σb = x.xxxx" that blocks saving unless exactly 1.0000, threshold + mode, cap, PMO party (employer and employer_agent only). `SuggestFromClause`: textarea (20,000 chars counter), "Suggest" (only when AI is configured), pending state, the suggestion beside the form with "Apply to form" (fills a, threshold, mode, cap, lag; lists item descriptions for the user to map to series); nothing saved until "Save".
- Indices: series list (name in the UI language, country, unit, latest value, status pill), "Add from catalogue" (each entry shows "verify the official source"), new series form, values table per series (month, value, status, provisional → final replaced figure shown), CSV upload with the row errors listed on 422.

- [ ] **Step 1: Write the failing tests:** `escalation tool hidden without licence`, `results shows warnings with claim link only when provided`, `results shows not available for missing pn`, `periods table shows provisional, capped and revision badges`, `wording follows role` (`claimable` heading on a contractor project), `setup blocks save unless weights sum to 1.0000` (0.95 → Save disabled and the sum shown in the warning colour), `setup shows Hijri beside the completion date`, `fill from PMO hidden without pmo and asks to confirm before saving`, `suggestion apply fills the form without saving` (no `saveContract` call until Save), `indices csv errors listed`, `escalation words exist in both languages` (key parity like `escrow.test.tsx`).
- [ ] **Step 2–4:** FAIL; implement; PASS plus `npx tsc`, `eslint`, `prettier`.
- [ ] **Step 5: Commit** `feat(escalation): price escalation tool with results, setup and indices`.

### Task 8: Demo stories, release notes and licence docs

**Files:**
- Modify: `backend/app/demo/pack.py` (fixed escalation data), `backend/app/demo/seed.py` (new `_Seeder.escalation()` after `escrow()`, called in `seed()`), `docs/operations/release-notes.md` (new top section "Price escalation"), `docs/operations/licensing.md` (key list + paragraph)
- Test: `backend/tests/demo/test_escalation_demo.py`

**Interfaces:**
- `pack.py`: `ESCALATION_SERIES` (library series named e.g. "Steel rebar (demo values — not official)", EN/AR, country `SA`, source "Demo values for the demo company only"), `def escalation_values(today: date) -> dict[str, list[tuple[date, Decimal, Status, Decimal | None]]]` — deterministic monthly values from the base month (13 months before the first period) to last month; steel and cement rise so AR-P1's |Pn − 1| goes from < 1% in period 1 to > 6% in period 12, periods 11 and 12 above 5%; the latest month's steel value `provisional`; period 11's steel value `final` with a `provisional_value` (a visible, non-zero revision). `ESCALATION_AR_P1` (SAR, contract value 96,000,000, completion today + 10 months, a 0.20, steel 0.35, cement 0.20, ready-mix 0.15, diesel 0.10, threshold 5 excess, cap 10, 12 periods ending last month, amounts from the pack) and `ESCALATION_C2` (SAR, a 0.30, steel 0.40, diesel 0.30, threshold 5 full, no cap, 6 periods, all within the threshold).
- `escalation()` goes through `library.save_series`/`save_values`, `setup.save_contract`, `periods.save_periods` (no direct SQL).
- Release notes: licence key `price_escalation`, sold alone, PMO pre-fill with `pmo`, claim link with `notices_claims`, FIDIC-style formula only, no external feed (values by hand or CSV), catalogue names to be verified against the official source, nothing states legal requirements. `licensing.md`: add `price_escalation` to the key list with one paragraph.

- [ ] **Step 1: Write the failing test** `test_demo_escalation_story` (after `seed(...)`: AR-P1 `GET /escalation` has 12 periods, the first period's `abs(pn − 1) < 0.05`, the latest's `> 0.05`, the latest period `provisional is True`, period 11 has a `revision` other than `"0.00"`, warnings kinds == `["threshold_crossed"]`, `wording == "exposure"`, `claims_link == "contract?tab=claims"`; C2-MARINE has 6 periods, `warnings == []`, `wording == "claimable"`; a second run of `build_demo_pack(today)` gives identical values).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** the pack data, the seeder step and both docs.
- [ ] **Step 4: Run** `tests/demo tests/escalation` → PASS (update counts in `test_seed.py` only where the new data changes them).
- [ ] **Step 5: Commit** `feat(demo): price escalation stories; docs: release notes and licence key`.
