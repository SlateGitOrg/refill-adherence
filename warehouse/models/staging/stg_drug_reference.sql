select
    ndc::varchar as ndc,
    ingredient::varchar as ingredient,
    measure_class::varchar as measure_class
from {{ source('raw', 'drug_reference') }}
