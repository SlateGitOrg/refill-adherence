select
    member_id::varchar as member_id,
    contract_id::varchar as contract_id,
    hospice_flag::boolean as hospice_flag,
    esrd_flag::boolean as esrd_flag
from {{ source('raw', 'members') }}
