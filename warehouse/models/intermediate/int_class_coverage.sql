-- Covered and denominator days per member and measure class, by interval arithmetic only.
--   window       = [index date, Dec 31]
--   denominator  = window days - inpatient days inside the window
--   covered      = island days - inpatient days that fall inside an island
-- Inpatient intervals and islands are each disjoint, so their overlap is a sum of pairwise
-- interval intersections. No row is ever created per calendar day.
with class_index as (
    select
        member_id,
        measure_class,
        min(fill_date) as index_date,
        count(distinct fill_date) as n_fill_dates,
        sum(days_supply) as naive_days
    from {{ ref('int_paid_fills') }}
    group by member_id, measure_class
),

island_days as (
    select
        member_id,
        measure_class,
        sum((island_end - island_start) + 1) as gross_covered_days
    from {{ ref('int_coverage_islands') }}
    group by member_id, measure_class
),

ip_in_window as (
    select
        i.member_id,
        i.measure_class,
        sum({{ overlap_days('s.stay_start', 's.stay_end', 'i.index_date', year_end()) }}) as ip_days
    from class_index as i
    inner join {{ ref('int_inpatient_days') }} as s on s.member_id = i.member_id
    group by i.member_id, i.measure_class
),

ip_on_coverage as (
    select
        c.member_id,
        c.measure_class,
        sum({{ overlap_days('s.stay_start', 's.stay_end', 'c.island_start', 'c.island_end') }})
            as ip_covered_days
    from {{ ref('int_coverage_islands') }} as c
    inner join {{ ref('int_inpatient_days') }} as s on s.member_id = c.member_id
    group by c.member_id, c.measure_class
)

select
    i.member_id,
    i.measure_class,
    i.member_id || '|' || i.measure_class as member_class_key,
    i.index_date,
    i.n_fill_dates,
    i.naive_days,
    (({{ year_end() }} - i.index_date) + 1) - coalesce(w.ip_days, 0) as denominator_days,
    d.gross_covered_days - coalesce(o.ip_covered_days, 0) as covered_days
from class_index as i
inner join island_days as d using (member_id, measure_class)
left join ip_in_window as w using (member_id, measure_class)
left join ip_on_coverage as o using (member_id, measure_class)
