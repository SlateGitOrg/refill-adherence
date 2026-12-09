select
    member_id::varchar as member_id,
    admit_date::date as admit_date,
    discharge_date::date as discharge_date
from {{ source('raw', 'inpatient_stays') }}
