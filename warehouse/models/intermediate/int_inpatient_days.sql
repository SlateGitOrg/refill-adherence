-- Inpatient stays merged into disjoint closed intervals per member, clipped to the
-- measurement year. Overlapping or back-to-back stays become one interval.
select
    member_id,
    island_start as stay_start,
    island_end as stay_end
from (
    {{ merge_intervals(
        "(select member_id, "
        ~ "greatest(admit_date, " ~ year_start() ~ ") as s, "
        ~ "least(discharge_date, " ~ year_end() ~ ") as e "
        ~ "from " ~ ref('stg_inpatient_stays') ~ " "
        ~ "where admit_date <= " ~ year_end() ~ " and discharge_date >= " ~ year_start() ~ ")",
        "member_id", "s", "e"
    ) }}
)
