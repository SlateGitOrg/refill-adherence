-- Contract x measure class. `rate` uses the corrected PDC; `naive_rate` sums days' supply
-- instead. `misclassified` counts eligible members the naive rule calls adherent and the
-- corrected rule does not.
select
    contract_id,
    measure_class,
    count(*) as eligible,
    count(*) filter (where adherent) as adherent,
    round(count(*) filter (where adherent)::double / count(*), 4) as rate,
    round(count(*) filter (where naive_adherent)::double / count(*), 4) as naive_rate,
    count(*) filter (where naive_adherent and not adherent) as misclassified
from {{ ref('fct_member_pdc') }}
where eligible
group by contract_id, measure_class
