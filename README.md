# refill-adherence

[![CI](https://github.com/SlateGitOrg/refill-adherence/actions/workflows/ci.yml/badge.svg)](https://github.com/SlateGitOrg/refill-adherence/actions/workflows/ci.yml)

![refill-adherence](assets/hero.png)

refill-adherence computes Medicare Part D medication adherence, the proportion of days covered (PDC), in a dbt-duckdb project. Overlapping refills of one drug are pushed forward with a closed-form running maximum, so the shift is one window query instead of a loop. The same shift is also written as a recursive CTE, and a Python day-grid oracle recomputes every member's covered days from scratch; the build fails if any of them disagree. Next to the corrected adherence rate per contract and drug class it reports the naive sum-of-supply rate with the members that rule misclassifies, and a mid-year list of members with only a few gap days left. All data is synthetic.

## The problem

A Part D plan's Star Ratings team reports three PQA-style measures: oral diabetes medications, RAS antagonists and statins. A member is adherent when PDC from the first fill of the year to December 31 is at least 80%. A common shortcut sums days' supply and divides by the days in the period. That shortcut:

- counts an early refill twice, because the overlapping days are paid for but cannot be used twice;
- credits supply that runs past December 31;
- treats a switch from one statin to another as one drug, which pushes the second statin's start date out when the two should overlap.

The plan's rate comes out too high. The mid-year outreach list built the same way calls members who can no longer reach 80% and skips members who still can.

## How it works

```mermaid
flowchart TD
    A["Parquet sources<br/>members, enrollment, pharmacy_claims,<br/>inpatient_stays, drug_reference"] --> B["Staging views<br/>typed, tested"]
    B --> C["int_paid_fills<br/>reversal netting, year filter"]
    C --> D["int_fills_shifted<br/>closed form: running max and sum"]
    C --> E["int_fills_shifted_recursive<br/>recursive CTE, one fill at a time"]
    D <-->|"singular test: identical"| E
    D --> F["int_coverage_islands<br/>union across ingredients,<br/>gaps and islands, clip to index..Dec 31"]
    B -->|"inpatient_stays"| G["int_inpatient_days<br/>merged stays"]
    F --> H["int_class_coverage<br/>covered and denominator days<br/>interval arithmetic"]
    G --> H
    H --> I["fct_member_pdc<br/>eligibility, PDC, adherent, naive PDC"]
    B -->|"enrollment, hospice, ESRD:<br/>eligibility"| I
    I --> J["mart_measure_rates<br/>contract x class"]
    B -->|"enrollment, members:<br/>as-of population"| K
    D --> K["mart_gap_days<br/>as-of gap days and outreach status"]
    G --> K
    O["oracle.py<br/>day-grid, set of covered dates"] -. "checks shifted ends,<br/>covered and gap days" .-> D
    O -. checks .-> H
    O -. checks .-> K
```

**Reversals.** `int_paid_fills` drops reversal rows and the paid claims they point at, keeps fills dated in the measurement year and attaches ingredient and class from the drug reference.

**The shift.** Fills of one ingredient for one member are ordered by `(fill_date, claim_id)`. Sequentially, fill *i* starts at `max(fill_date_i, end_(i-1) + 1)`. Let `C_i` be the running days' supply through fill *i* (`C_0 = 0`) and `d_i` the fill date as a day number. Unrolling the recurrence gives

```
end_i = max over j <= i of (d_j - C_(j-1)) + C_i - 1
```

which is `max(...) over (...)` plus `sum(...) over (...)` in `int_fills_shifted`. `int_fills_shifted_recursive` computes the same dates with a recursive CTE, and `tests/assert_shift_methods_agree.sql` fails the build unless the two models have identical rows.

**Coverage.** `int_coverage_islands` takes the shifted intervals of every ingredient in a class (different ingredients overlap without shifting), merges them with gaps-and-islands and clips them to `[index date, Dec 31]`. The index date is the first paid fill of the class in the year. `int_class_coverage` subtracts inpatient days from the denominator and from the covered days by summing pairwise interval overlaps. No table has a row per calendar day.

**Eligibility.** A member-class is eligible with at least two paid fills on distinct dates, enrollment from the index date to December 31 (one enrollment row has to span the whole period; rows are not merged, so two abutting rows would count as disenrolled), and no hospice or ESRD flag. Ineligible rows stay in `fct_member_pdc` with an `exclusion_reason` (`hospice`, `esrd`, `disenrolled`, `fewer_than_two_fills`).

**Adherence.** `adherent` is `100 * covered_days >= 80 * denominator_days`, an integer comparison. `naive_pdc` is total days' supply over the same denominator, uncapped, so it is at least the true PDC for every member.

**Outreach.** `mart_gap_days` uses only fills dated on or before `as_of_date`, but reversals are netted in `int_paid_fills` whatever their date, so a reversal dated after the as-of date already removes the fill it reverses (the list is not strictly what was known on that day). Shifting is causal, so dropping later fills from the shifted table gives the as-of schedule. Allowable gap days are `denominator - ceil(0.8 * denominator)`, remaining is allowable minus uncovered days so far, and status is `unrecoverable` (remaining below 0), `at_risk` (0 to 14 remaining and at most 7 days on hand) or `on_track`. The population is members with a fill by the as-of date who are not hospice or ESRD and are still enrolled on that date.

**The data.** `refill_adherence.synth` (seed 2025) writes 2,500 members in three fictional contracts and 17,926 claim rows (17,428 paid, 498 reversal rows). Each member is on 1 to 3 classes with 30- or 90-day fills; refill timing follows a per-member propensity whose mean is highest for H1111 and lowest for H3333. About 3% of paid claims are reversed, 5% of members have inpatient stays of 3 to 12 days, 2% are hospice, 1% ESRD and 4% disenroll before December 31. It plants four patterns and lists them in `truth.json`: 60 catch-up members (gaps in Q1 to Q3, then 90-day fills in October to December, naive PDC at least 0.80 and true PDC below it), 40 statin switchers whose atorvastatin and rosuvastatin supply overlaps by 10 to 20 days, 15 members whose second fill is reversed, and 25 early refillers whose covered days equal their denominator.

## Quick start

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

refill-adherence generate                 # data/*.parquet and data/truth.json
refill-adherence build                    # dbt build into work/ (models and tests)
refill-adherence rates --naive
refill-adherence outreach --as-of 2025-09-30 --top 20
refill-adherence member M00864
```

`generate` takes `--seed`, `--members` and `--out`. `build` takes `--data`, `--work`, `--year` and `--as-of`. `outreach` re-runs only `mart_gap_days` when you ask for an as-of date other than the one the warehouse was built with; it reads the Parquet files from the directory `build` recorded in the work directory unless you pass `--data`. dbt runs in-process; its profile, target directory, logs and DuckDB file all live in the work directory, with `DO_NOT_TRACK=1`, `--no-version-check` and `send_anonymous_usage_stats: false`.

## Example output

```
$ refill-adherence build
models built: 14
tests passed: 76

$ refill-adherence rates --naive
contract  class     eligible  adherent   rate  naive rate  misclassified
--------  --------  --------  --------  -----  ----------  -------------
H1111     diabetes       356       332  93.3%       95.2%              7
H2222     diabetes       329       252  76.6%       82.1%             18
H3333     diabetes       294       194  66.0%       73.8%             23
H1111     ras            341       317  93.0%       95.9%             10
H2222     ras            332       264  79.5%       84.6%             17
H3333     ras            274       171  62.4%       71.9%             26
H1111     statin         361       318  88.1%       95.8%             28
H2222     statin         388       293  75.5%       86.9%             44
H3333     statin         324       211  65.1%       75.9%             35

$ refill-adherence outreach --as-of 2025-09-30 --top 10
as of 2025-09-30: at_risk 77, on_track 2610, unrecoverable 435
member  contract  class          index  uncovered  allowed  remaining  on hand
------  --------  --------  ----------  ---------  -------  ---------  -------
M00864  H3333     diabetes  2025-01-26         68       68          0        0
M00176  H2222     diabetes  2025-05-20         44       45          1        0
M00501  H1111     diabetes  2025-03-07         59       60          1        1
M01779  H3333     ras       2025-05-20         44       45          1        0
M02198  H3333     statin    2025-01-28         66       67          1        0
M02301  H2222     statin    2025-02-06         64       65          1        7
M00109  H2222     diabetes  2025-03-08         57       59          2        0
M01521  H3333     ras       2025-05-21         43       45          2        0
M02157  H3333     statin    2025-02-05         64       66          2        0
M00127  H2222     ras       2025-06-29         34       37          3        0

$ refill-adherence member M00864
member M00864: paid fills and shifted dates
class     ingredient    claim           fill  days  shifted start  shifted end
--------  ------------  --------  ----------  ----  -------------  -----------
diabetes  pioglitazone  C0005800  2025-01-26    30  2025-01-26     2025-02-24
diabetes  pioglitazone  C0005801  2025-02-20    30  2025-02-25     2025-03-26
diabetes  pioglitazone  C0005802  2025-03-18    30  2025-03-27     2025-04-25
diabetes  pioglitazone  C0005803  2025-04-17    30  2025-04-26     2025-05-25
diabetes  pioglitazone  C0005804  2025-05-20    30  2025-05-26     2025-06-24
diabetes  pioglitazone  C0005805  2025-07-12    30  2025-07-12     2025-08-10
diabetes  pioglitazone  C0005806  2025-10-19    30  2025-10-19     2025-11-17
diabetes  pioglitazone  C0005807  2025-11-14    30  2025-11-18     2025-12-17
diabetes  pioglitazone  C0005808  2025-12-13    30  2025-12-18     2026-01-16

class     index       eligible  reason  denominator  covered    pdc  naive pdc
--------  ----------  --------  ------  -----------  -------  -----  ---------
diabetes  2025-01-26  yes       -               340      254  74.7%      79.4%
```

Member M00864 refilled early four times, so the fills dated 02-20, 03-18, 04-17 and 05-20 start 5 to 9 days after their fill date; coverage then breaks for 17 days (06-25 to 07-11) and for 69 days (08-11 to 10-18). The shifted dates and covered days are what the corrected PDC uses.

## Design decisions

1. **A closed form instead of a recursive CTE.** The recurrence looks inherently sequential, but it reduces to a running maximum and a running sum, so `int_fills_shifted` is a single sort and two window passes per member and ingredient. The cost is that the formula is easy to get wrong by one day, so the recursive version stays in the project as a test oracle and a singular test requires identical output. The recursive model is the clearer one to read and the slower one to run.
2. **Interval arithmetic in SQL, a day grid only in the oracle.** Islands and pairwise overlaps keep the warehouse tables at about one row per fill or per gap instead of one per member-day. The oracle does the opposite on purpose: it keeps a Python set of covered dates per class, so a bug in island merging or in clipping cannot also be in the check. The price is that the SQL is harder to read than a calendar join.
3. **Integer adherence.** `100 * covered >= 80 * denominator` never goes through a floating-point ratio. The test suite has members at exactly 292 of 365 days (adherent) and 291 of 365 (not). `pdc` is still a double for display.
4. **The naive rate shares the corrected denominator.** `naive_pdc` divides total days' supply by the same denominator as `pdc`, so naive is at least true for every member by construction and the difference is the effect of double counting, supply past year end and treating a switch as one drug, not of a different period. Naive PDC is uncapped (the early refillers show values above 1). The naive rate is a clean upper bound, not a reproduction of any one plan's spreadsheet.
5. **A looser population for outreach than for measurement.** `mart_gap_days` cannot know whether a member will make a second fill or disenroll later, so it does not apply the two-fill rule and only drops members who are hospice, ESRD or not enrolled on the as-of date. Inpatient days after the as-of date are unknown and are not subtracted, so the denominator can be slightly larger than the final one.
6. **Inpatient days are subtracted, not added to supply.** The brief's measure removes inpatient days from the denominator and from covered days. Some adherence specifications instead extend the supply across a stay; that would change the interval model and is not implemented. Supply carried in from before the measurement year is also not modelled; only fills dated in the year count.

Exact counts in this README (17,926 claims, 3,397 member-classes and so on) come from the locked dependency set in `uv.lock`; the generator draws from NumPy's `Generator`, whose stream is stable within a release line but is not promised across versions, and CI installs without the lock. A fresh resolve can shift these numbers slightly; the tests assert bounds, orderings and agreements rather than the exact counts.

## Testing

```bash
pytest -q
```

79 tests pass, with no warnings (`GITHUB_ACTIONS=true CI=true COLUMNS=80 pytest -q` is the CI-equivalent run). Two session-scoped fixtures run `dbt build` once each, offline: one on the seed-2025 dataset, one on 20 hand-built members. The suite covers:

- hand-computed shifted dates and covered days (the 01-01, 01-20, 03-15 fixture gives 90 of 365 days, PDC 0.2466), two ingredients that must not shift, the 12-15 fill that adds exactly 17 days, an inpatient stay in coverage and in a gap, and the 292 / 291 boundary;
- eligibility and exclusion reasons for reversed, same-day, hospice, ESRD and disenrolled members;
- the gap-day fixture (denominator 365, allowable 73, 60 uncovered gives remaining 13, `at_risk` with 7 days on hand and `on_track` with 57) and the `remaining` boundaries at 0 and -1;
- on the seeded data: closed form, recursive CTE and oracle agree on all 16,930 shifted end dates, the oracle matches every member-class's covered and denominator days (3,397 rows) and the as-of figures of `mart_gap_days`, all 60 catch-up members are misclassified by the naive rule, the 40 switchers overlap without shifting, contract rates are ordered H1111 > H2222 > H3333 by at least 6 points in every class, and the 76 dbt tests (unique, not_null, accepted_values, relationships and the five singular tests) all pass;
- the generator (determinism, scale, reversal share, flag rates, every planted group recovered for other seeds and sizes) and the CLI (output columns, ordering, error exits, re-running the outreach mart for another date).

## Project layout

```
warehouse/                dbt project
  dbt_project.yml
  macros/intervals.sql    gaps-and-islands merge, overlap and day-number helpers
  models/staging/         typed views over the Parquet sources
  models/intermediate/    int_paid_fills, int_fills_shifted, int_fills_shifted_recursive,
                          int_inpatient_days, int_coverage_islands, int_class_coverage
  models/marts/           fct_member_pdc, mart_measure_rates, mart_gap_days
  tests/                  singular tests
src/refill_adherence/
  synth.py                seeded generator and planted patterns
  oracle.py               day-grid oracle
  runner.py               dbtRunner wrapper
  cli.py                  Typer CLI
tests/                    pytest suite
.github/workflows/ci.yml
```

## License

MIT. See [LICENSE](LICENSE).
