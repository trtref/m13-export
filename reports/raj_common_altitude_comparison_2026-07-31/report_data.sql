-- Portable-report materialization of reviewed rows from comparison.json.
-- This query does not participate in either trajectory generator.
WITH comparison_rows AS (
    SELECT
        'generator_scalar' AS section,
        'aiming_deg' AS metric,
        0.214874376 AS legacy_value,
        0.21459547523606531 AS modern_value,
        -0.0002789007639346892 AS delta_value,
        'deg' AS unit,
        NULL AS similarity_pct,
        NULL AS correlation_pct,
        NULL AS rmse,
        NULL AS max_abs_difference
    UNION ALL SELECT
        'generator_scalar', 'launcher_elevation_deg', 66.003671908,
        66.03441476428476, 0.03074285628475737, 'deg', NULL, NULL, NULL, NULL
    UNION ALL SELECT
        'generator_scalar', 'teta0_deg', 64.70618171,
        64.69744491013316, -0.00873679986683884, 'deg', NULL, NULL, NULL, NULL
    UNION ALL SELECT
        'generator_scalar', 'launch_acceptance_error_m', 93.45,
        85.77309864421841, -7.676901355781591, 'm', NULL, NULL, NULL, NULL
    UNION ALL SELECT
        'generator_scalar', 'terminal_miss_m', 191.99188856279244,
        214.01787804019145, 22.02598947739901, 'm', NULL, NULL, NULL, NULL
    UNION ALL SELECT
        'generator_scalar', 'terminal_time_s', 402.733904924,
        401.1399999997802, -1.593904924219778, 's', NULL, NULL, NULL, NULL
    UNION ALL SELECT
        'generator_channel', 'tetac', NULL, NULL, 0.051787878787879396,
        'deg', 99.82853277974644, 99.99998938892182,
        0.052551273663313205, 0.061000000000003496
    UNION ALL SELECT
        'generator_channel', 'psic', NULL, NULL, -0.00018939393939465616,
        'deg', 99.28656698378671, 99.97413078314305,
        0.00043519413989010793, 0.0010000000000061349
    UNION ALL SELECT
        'generator_channel', 'zm position', NULL, NULL, 0.23307575757575832,
        'm', 99.93847114940834, 99.99999769669617,
        0.2779738106260009, 0.43899999999996453
    UNION ALL SELECT
        'generator_channel', 'zm velocity', NULL, NULL, 0.005583333333333312,
        'm/s', 99.91216296854415, 99.99993959203972,
        0.006218861827074332, 0.01100000000000012
    UNION ALL SELECT
        'full_simulation', 'launch_elevation_deg', 70.0, 70.0, 0.0,
        'deg', NULL, NULL, NULL, NULL
    UNION ALL SELECT
        'full_simulation', 'miss_m', 15.317052110730595,
        902.4650569315838, 887.1480048208532, 'm', NULL, NULL, NULL, NULL
    UNION ALL SELECT
        'full_simulation', 'terminal_time_s', 399.596712773,
        428.33231027211986, 28.735597499119843, 's', NULL, NULL, NULL, NULL
)
SELECT *
FROM comparison_rows
ORDER BY section, metric;
