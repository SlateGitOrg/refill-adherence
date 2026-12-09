select member_class_key, covered_days, denominator_days
from {{ ref('fct_member_pdc') }}
where covered_days > denominator_days or covered_days < 0 or denominator_days < 0
