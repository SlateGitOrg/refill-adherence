-- Per member and measure class: the union of the shifted intervals of every ingredient in the
-- class (different ingredients overlap without shifting), merged into islands and clipped to
-- [index date, Dec 31]. The index date is the first paid fill of the class in the year.
with class_index as (
    select member_id, measure_class, min(fill_date) as index_date
    from {{ ref('int_paid_fills') }}
    group by member_id, measure_class
),

merged as (
    {{ merge_intervals(
        "(select member_id, measure_class, shifted_start as s, shifted_end as e "
        ~ "from " ~ ref('int_fills_shifted') ~ ")",
        "member_id, measure_class", "s", "e"
    ) }}
)

select
    m.member_id,
    m.measure_class,
    i.index_date,
    greatest(m.island_start, i.index_date) as island_start,
    least(m.island_end, {{ year_end() }}) as island_end
from merged as m
inner join class_index as i using (member_id, measure_class)
where m.island_start <= {{ year_end() }}
