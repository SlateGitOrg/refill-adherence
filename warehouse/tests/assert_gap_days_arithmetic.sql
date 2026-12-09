-- allowable = denominator - ceil(0.8 * denominator), which equals floor(denominator / 5);
-- remaining = allowable - uncovered.
select member_class_key, denominator_days, allowable_gap_days, remaining_gap_days, uncovered_days
from {{ ref('mart_gap_days') }}
where allowable_gap_days <> denominator_days // 5
   or remaining_gap_days <> allowable_gap_days - uncovered_days
   or uncovered_days < 0
   or days_on_hand < 0
