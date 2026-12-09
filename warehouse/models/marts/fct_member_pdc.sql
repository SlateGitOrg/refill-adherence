-- One row per member and measure class with at least one paid fill in the year.
-- Eligible: at least 2 paid fills on distinct dates in the class, enrolled from the index date
-- to Dec 31, and neither hospice nor ESRD. "Enrolled" means one enrollment row that spans
-- index date to Dec 31; enrollment rows are not merged, so two abutting rows would read as
-- disenrolled (the source carries one row per member). Adherence is decided in integers
-- (100 * covered >= 80 * denominator), so no member flips on floating-point rounding.
with coverage as (
    select * from {{ ref('int_class_coverage') }}
),

enrolled as (
    select distinct c.member_class_key
    from coverage as c
    inner join {{ ref('stg_enrollment') }} as e
        on e.member_id = c.member_id
        and e.start_date <= c.index_date
        and e.end_date >= {{ year_end() }}
),

joined as (
    select
        c.*,
        m.contract_id,
        m.hospice_flag,
        m.esrd_flag,
        en.member_class_key is not null as is_enrolled
    from coverage as c
    inner join {{ ref('stg_members') }} as m using (member_id)
    left join enrolled as en using (member_class_key)
),

reasoned as (
    select
        *,
        case
            when hospice_flag then 'hospice'
            when esrd_flag then 'esrd'
            when not is_enrolled then 'disenrolled'
            when n_fill_dates < 2 then 'fewer_than_two_fills'
        end as exclusion_reason
    from joined
)

select
    member_class_key,
    member_id,
    contract_id,
    measure_class,
    index_date,
    exclusion_reason is null as eligible,
    exclusion_reason,
    denominator_days,
    covered_days,
    covered_days::double / nullif(denominator_days, 0) as pdc,
    exclusion_reason is null and 100 * covered_days >= 80 * denominator_days as adherent,
    naive_days,
    naive_days::double / nullif(denominator_days, 0) as naive_pdc,
    exclusion_reason is null and 100 * naive_days >= 80 * denominator_days as naive_adherent
from reasoned
