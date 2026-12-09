select member_class_key, covered_days, denominator_days, adherent, naive_days, naive_adherent
from {{ ref('fct_member_pdc') }}
where adherent <> (eligible and 100 * covered_days >= 80 * denominator_days)
   or naive_adherent <> (eligible and 100 * naive_days >= 80 * denominator_days)
