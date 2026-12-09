-- Mid-year outreach as of `as_of_date`, using only fills dated on or before it.
--   observed window  = [index date, as-of]; inpatient days are subtracted inside it
--   denominator      = days from index to Dec 31 minus inpatient days seen so far
--   allowable gap    = denominator - ceil(0.8 * denominator), in integers
--   remaining        = allowable - uncovered so far
-- Enrolled means one enrollment row spanning index date to as-of (rows are not merged).
-- Fills are filtered by date, but reversal rows are netted in int_paid_fills whatever their date,
-- so a reversal dated after the as-of date already removes the fill it reverses.
-- Shifting is causal (a fill's shifted end depends only on earlier fills), so dropping later
-- fills from int_fills_shifted gives the as-of schedule.
with params as (
    select
        {{ "'" ~ var('as_of_date') ~ "'::date" }} as as_of,
        {{ year_end() }} as year_end
),

fills as (
    select f.*
    from {{ ref('int_fills_shifted') }} as f
    cross join params
    where f.fill_date <= params.as_of
),

class_index as (
    select member_id, measure_class, min(fill_date) as index_date
    from fills
    group by member_id, measure_class
),

islands as (
    {{ merge_intervals(
        "(select member_id, measure_class, shifted_start as s, shifted_end as e from fills)",
        "member_id, measure_class", "s", "e"
    ) }}
),

in_scope as (
    select
        i.member_id,
        i.measure_class,
        i.index_date,
        m.contract_id
    from class_index as i
    cross join params
    inner join {{ ref('stg_members') }} as m on m.member_id = i.member_id
    where i.index_date <= params.as_of
      and not m.hospice_flag
      and not m.esrd_flag
      and exists (
          select 1 from {{ ref('stg_enrollment') }} as e
          where e.member_id = i.member_id
            and e.start_date <= i.index_date
            and e.end_date >= params.as_of
      )
),

covered_so_far as (
    select
        s.member_id,
        s.measure_class,
        sum({{ overlap_days('n.island_start', 'n.island_end', 's.index_date', 'p.as_of') }})
            as island_days_so_far,
        sum({{ overlap_days('n.island_start', 'n.island_end', "p.as_of + 1", 'p.year_end') }})
            as days_on_hand
    from in_scope as s
    inner join islands as n using (member_id, measure_class)
    cross join params as p
    group by s.member_id, s.measure_class
),

ip_so_far as (
    select
        s.member_id,
        s.measure_class,
        sum({{ overlap_days('t.stay_start', 't.stay_end', 's.index_date', 'p.as_of') }}) as ip_days
    from in_scope as s
    inner join {{ ref('int_inpatient_days') }} as t using (member_id)
    cross join params as p
    group by s.member_id, s.measure_class
),

ip_on_coverage as (
    select
        s.member_id,
        s.measure_class,
        sum(
            {{ overlap_days(
                'greatest(n.island_start, s.index_date)',
                'least(n.island_end, p.as_of)',
                't.stay_start', 't.stay_end'
            ) }}
        ) as ip_covered_days
    from in_scope as s
    inner join islands as n using (member_id, measure_class)
    inner join {{ ref('int_inpatient_days') }} as t using (member_id)
    cross join params as p
    where n.island_start <= p.as_of
    group by s.member_id, s.measure_class
),

measured as (
    select
        s.member_id,
        s.contract_id,
        s.measure_class,
        s.index_date,
        p.as_of as as_of_date,
        (p.year_end - s.index_date) + 1 - coalesce(w.ip_days, 0) as denominator_days,
        (p.as_of - s.index_date) + 1 - coalesce(w.ip_days, 0) as observed_days,
        c.island_days_so_far
            - coalesce(o.ip_covered_days, 0) as covered_so_far,
        c.days_on_hand
    from in_scope as s
    cross join params as p
    inner join covered_so_far as c using (member_id, measure_class)
    left join ip_so_far as w using (member_id, measure_class)
    left join ip_on_coverage as o using (member_id, measure_class)
),

gaps as (
    select
        *,
        observed_days - covered_so_far as uncovered_days,
        denominator_days - ((4 * denominator_days + 4) // 5) as allowable_gap_days
    from measured
),

remaining as (
    select *, allowable_gap_days - uncovered_days as remaining_gap_days from gaps
)

select
    member_id || '|' || measure_class as member_class_key,
    member_id,
    contract_id,
    measure_class,
    as_of_date,
    index_date,
    denominator_days,
    uncovered_days,
    days_on_hand,
    allowable_gap_days,
    remaining_gap_days,
    case
        when remaining_gap_days < 0 then 'unrecoverable'
        when remaining_gap_days <= 14 and days_on_hand <= 7 then 'at_risk'
        else 'on_track'
    end as status
from remaining
order by remaining_gap_days, member_id, measure_class
