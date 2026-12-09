-- One row per paid fill dated in the measurement year, after netting out reversals:
-- reversal rows are dropped, and so is every paid claim that a reversal row points at,
-- whatever the reversal's own date (mart_gap_days therefore sees reversals dated after its
-- as-of date).
with claims as (
    select * from {{ ref('stg_pharmacy_claims') }}
),

reversed as (
    select distinct reversal_of_claim_id as claim_id
    from claims
    where claim_status = 'reversal' and reversal_of_claim_id is not null
)

select
    c.claim_id,
    c.member_id,
    d.measure_class,
    d.ingredient,
    c.fill_date,
    c.days_supply
from claims as c
inner join {{ ref('stg_drug_reference') }} as d on d.ndc = c.ndc
left join reversed as r on r.claim_id = c.claim_id
where c.claim_status = 'paid'
  and r.claim_id is null
  and c.fill_date between {{ year_start() }} and {{ year_end() }}
