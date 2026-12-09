-- The closed form must equal the recursive CTE on every fill: same rows, same shifted dates.
select
    coalesce(a.claim_id, b.claim_id) as claim_id,
    a.shifted_start as closed_start,
    b.shifted_start as recursive_start,
    a.shifted_end as closed_end,
    b.shifted_end as recursive_end
from {{ ref('int_fills_shifted') }} as a
full outer join {{ ref('int_fills_shifted_recursive') }} as b using (claim_id)
where a.claim_id is null
   or b.claim_id is null
   or a.shifted_start <> b.shifted_start
   or a.shifted_end <> b.shifted_end
