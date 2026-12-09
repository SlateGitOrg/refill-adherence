select
    claim_id::varchar as claim_id,
    member_id::varchar as member_id,
    fill_date::date as fill_date,
    ndc::varchar as ndc,
    days_supply::integer as days_supply,
    claim_status::varchar as claim_status,
    reversal_of_claim_id::varchar as reversal_of_claim_id
from {{ source('raw', 'pharmacy_claims') }}
