{# Calendar helpers and the gaps-and-islands merge used by every interval model. #}

{% macro year_start() %}make_date({{ var('measurement_year') }}, 1, 1){% endmacro %}

{% macro year_end() %}make_date({{ var('measurement_year') }}, 12, 31){% endmacro %}

{% macro day_number(expr) %}(({{ expr }}) - date '1970-01-01')::bigint{% endmacro %}

{% macro from_day_number(expr) %}(date '1970-01-01' + ({{ expr }})::integer){% endmacro %}

{#
  Merge overlapping or adjacent closed date intervals per key (gaps and islands).
  `source_sql` is a relation or a subquery with the key columns plus `start_col` and `end_col`.
  A row starts a new island when it begins after the largest end seen so far plus one day.
  Returns one row per island: the keys, island_start, island_end. Wrap the call in parentheses.
#}
{% macro merge_intervals(source_sql, keys, start_col, end_col) %}
with ordered as (
    select
        *,
        max({{ end_col }}) over (
            partition by {{ keys }}
            order by {{ start_col }}, {{ end_col }}
            rows between unbounded preceding and 1 preceding
        ) as prev_max_end
    from {{ source_sql }} as src
),
flagged as (
    select
        *,
        case
            when prev_max_end is null or {{ start_col }} > prev_max_end + 1 then 1 else 0
        end as new_island
    from ordered
),
numbered as (
    select
        *,
        sum(new_island) over (
            partition by {{ keys }}
            order by {{ start_col }}, {{ end_col }}
            rows between unbounded preceding and current row
        ) as island_id
    from flagged
)
select
    {{ keys }},
    min({{ start_col }}) as island_start,
    max({{ end_col }}) as island_end
from numbered
group by {{ keys }}, island_id
{% endmacro %}

{# Days shared by two closed intervals, 0 when disjoint. #}
{% macro overlap_days(a_start, a_end, b_start, b_end) %}
greatest(0, (least({{ a_end }}, {{ b_end }}) - greatest({{ a_start }}, {{ b_start }})) + 1)
{% endmacro %}
