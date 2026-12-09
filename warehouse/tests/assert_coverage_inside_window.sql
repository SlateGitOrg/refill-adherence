-- No covered interval may start before the index date, end after Dec 31, or be inverted.
select member_id, measure_class, index_date, island_start, island_end
from {{ ref('int_coverage_islands') }}
where island_start < index_date
   or island_end > {{ year_end() }}
   or island_end < island_start
