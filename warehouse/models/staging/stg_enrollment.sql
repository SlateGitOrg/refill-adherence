select
    member_id::varchar as member_id,
    start_date::date as start_date,
    end_date::date as end_date
from {{ source('raw', 'enrollment') }}
