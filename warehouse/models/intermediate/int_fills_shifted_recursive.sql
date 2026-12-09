-- The same shift, one fill at a time: each fill starts the day after the previous shifted end,
-- or on its own fill date if that is later. Kept only to prove the closed form in
-- int_fills_shifted; a singular test requires the two models to be identical.
with recursive numbered as (
    select
        *,
        row_number() over (
            partition by member_id, ingredient order by fill_date, claim_id
        ) as seq
    from {{ ref('int_paid_fills') }}
),

walk as (
    select
        claim_id,
        member_id,
        measure_class,
        ingredient,
        fill_date,
        days_supply,
        seq,
        fill_date as shifted_start,
        fill_date + days_supply - 1 as shifted_end
    from numbered
    where seq = 1

    union all

    select
        n.claim_id,
        n.member_id,
        n.measure_class,
        n.ingredient,
        n.fill_date,
        n.days_supply,
        n.seq,
        greatest(n.fill_date, w.shifted_end + 1) as shifted_start,
        greatest(n.fill_date, w.shifted_end + 1) + n.days_supply - 1 as shifted_end
    from walk as w
    inner join numbered as n
        on n.member_id = w.member_id
        and n.ingredient = w.ingredient
        and n.seq = w.seq + 1
)

select
    claim_id,
    member_id,
    measure_class,
    ingredient,
    fill_date,
    days_supply,
    shifted_start,
    shifted_end
from walk
