-- Same-ingredient overlap shifting in one window query.
--
-- Shifting is sequential: fill i starts at max(fill date, previous shifted end + 1). Unrolling
-- that recurrence gives a closed form. With C_i the running days' supply through fill i
-- (C_0 = 0) and d_i the fill date as a day number,
--     shifted_end_i = max_{j <= i} (d_j - C_{j-1}) + C_i - 1
-- so a running maximum and a running sum replace the loop. Fills are ordered by
-- (fill_date, claim_id), which is a total order within a member and ingredient.
with running as (
    select
        claim_id,
        member_id,
        measure_class,
        ingredient,
        fill_date,
        days_supply,
        sum(days_supply) over w as supply_through,
        sum(days_supply) over w - days_supply as supply_before
    from {{ ref('int_paid_fills') }}
    window w as (
        partition by member_id, ingredient
        order by fill_date, claim_id
        rows between unbounded preceding and current row
    )
),

offsets as (
    select
        *,
        {{ day_number('fill_date') }} - supply_before as fill_offset
    from running
),

closed as (
    select
        *,
        max(fill_offset) over (
            partition by member_id, ingredient
            order by fill_date, claim_id
            rows between unbounded preceding and current row
        ) + supply_through - 1 as end_number
    from offsets
)

select
    claim_id,
    member_id,
    measure_class,
    ingredient,
    fill_date,
    days_supply,
    {{ from_day_number('end_number - days_supply + 1') }} as shifted_start,
    {{ from_day_number('end_number') }} as shifted_end
from closed
