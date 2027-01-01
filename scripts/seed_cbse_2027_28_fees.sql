-- CBSE (normal course, Kranthi Nagar) 2027-28 fee catalogue for Shantiniketan,
-- plus alignment of the ELITE templates: activity head == Music & Dance fee.
-- Idempotent; existing student fee agreements/receipts are snapshots and untouched.

BEGIN;

-- 1. Align ELITE: drop the duplicate music_dance lines/head, use activity=1000.
DELETE FROM fee_structure_lines
WHERE head_id = md5('shantiniketan:head:music_dance')
  AND structure_id IN (
    SELECT id FROM fee_structures
    WHERE institution_id = 'shantiniketan' AND campus_id = 'shantiniketan:ELITE'
  );

INSERT INTO fee_structure_lines (id, institution_id, structure_id, head_id, amount, currency_code)
SELECT
  md5('shantiniketan:line:' || s.code || ':activity'),
  'shantiniketan', s.id, h.id, 1000, 'INR'
FROM fee_structures s
JOIN fee_heads h ON h.institution_id = 'shantiniketan' AND h.code = 'activity'
WHERE s.institution_id = 'shantiniketan'
  AND s.campus_id = 'shantiniketan:ELITE'
  AND s.code LIKE '%-2728-ELITE'
ON CONFLICT (structure_id, head_id) DO UPDATE SET amount = EXCLUDED.amount;

DELETE FROM fee_heads
WHERE id = md5('shantiniketan:head:music_dance')
  AND NOT EXISTS (SELECT 1 FROM fee_structure_lines WHERE head_id = md5('shantiniketan:head:music_dance'));

-- 2. Class X programme (UKG and II-IX were created by the ELITE seed).
INSERT INTO programs (id, institution_id, department_id, name, code, duration_years)
VALUES ('shantiniketan:X', 'shantiniketan', 'shantiniket:3e59d1d8', 'X', 'X', 1)
ON CONFLICT (id) DO NOTHING;

-- 3. CBSE structures: core (terms + adm + sp + activity + computer + books) and add-ons.
CREATE TEMP TABLE cbse_classes (code, programme_id, term1, term2, term3, adm, books) AS
VALUES
  ('NURSERY', 'NURSERY',           10000, 10000, 6000,  3000, 3200),
  ('LKG',     'shantiniketan:LKG', 12000, 10000, 6000,  3000, 3500),
  ('UKG',     'shantiniketan:UKG', 12000, 11000, 6000,  3000, 4000),
  ('I',       'shantiniketan:I',   13000, 12000, 6000,  3000, 7500),
  ('II',      'shantiniketan:II',  14000, 13000, 7000,  3000, 7500),
  ('III',     'shantiniketan:III', 14000, 13000, 7000,  3000, 8300),
  ('IV',      'shantiniketan:IV',  14000, 13000, 7000,  3000, 8300),
  ('V',       'shantiniketan:V',   14000, 13000, 8000,  3000, 8300),
  ('VI',      'shantiniketan:VI',  15000, 14000, 9000,  4000, 8500),
  ('VII',     'shantiniketan:VII', 16000, 15000, 10000, 4000, 8500),
  ('VIII',    'shantiniketan:VIII',17000, 16000, 11000, 4000, 8500),
  ('IX',      'shantiniketan:IX',  19000, 18000, 13000, 4000, 9500),
  ('X',       'shantiniketan:X',   21000, 20000, 14000, 4000, 13000);

CREATE TEMP TABLE cbse_lines (struct_code, struct_name, programme_id, head_code, amount) AS
SELECT c.code || '-2728-CBSE', c.code || ' 2027-28 CBSE', c.programme_id, v.head_code, v.amount::numeric
FROM cbse_classes c
CROSS JOIN LATERAL (VALUES
  ('term1',    c.term1::text),
  ('term2',    c.term2::text),
  ('term3',    c.term3::text),
  ('adm',      c.adm::text),
  ('sp',       '1500'),
  ('activity', '1000'),
  ('computer', '1500'),
  ('books',    c.books::text)
) AS v(head_code, amount)
UNION ALL
SELECT * FROM (VALUES
  ('VI-2728-CBSE-OLYMPBOOKS',   'Olympiad with Books VI 2027-28 CBSE',   'shantiniketan:VI',   'olympiad_books', 7000::numeric),
  ('VII-2728-CBSE-OLYMPBOOKS',  'Olympiad with Books VII 2027-28 CBSE',  'shantiniketan:VII',  'olympiad_books', 7000::numeric),
  ('VIII-2728-CBSE-OLYMPBOOKS', 'Olympiad with Books VIII 2027-28 CBSE', 'shantiniketan:VIII', 'olympiad_books', 8000::numeric),
  ('IX-2728-CBSE-OLYMPBOOKS',   'Olympiad with Books IX 2027-28 CBSE',   'shantiniketan:IX',   'olympiad_books', 8000::numeric),
  ('ADDON-CBSE-2728-BUS-LOCAL', 'Bus Local 2027-28 CBSE',                NULL,                 'bus_local',          6000::numeric),
  ('ADDON-CBSE-2728-BUS-8000',  'Bus Zone 8000 2027-28 CBSE',            NULL,                 'bus_8000',           8000::numeric),
  ('ADDON-CBSE-2728-BUS-11000-KOULURU',   'Bus Kouluru Zone 2027-28 CBSE',   NULL, 'bus_11000_kouluru',  11000::numeric),
  ('ADDON-CBSE-2728-BUS-11000-GOPAVARAM', 'Bus Gopavaram Zone 2027-28 CBSE', NULL, 'bus_11000_gopavaram',11000::numeric),
  ('ADDON-CBSE-2728-BUS-KALUGOTLLA',      'Bus Kalugotlla 2027-28 CBSE',     NULL, 'bus_kalugotlla',     12000::numeric)
) AS t(struct_code, struct_name, programme_id, head_code, amount);

INSERT INTO fee_structures
  (id, institution_id, code, name, programme_id, campus_id, academic_year, is_active, version)
SELECT DISTINCT
  md5('shantiniketan:struct:' || el.struct_code),
  'shantiniketan', el.struct_code, el.struct_name, el.programme_id,
  'shantiniketan:CBSE', '2027-28', true, 1
FROM cbse_lines el
WHERE NOT EXISTS (
  SELECT 1 FROM fee_structures s
  WHERE s.institution_id = 'shantiniketan' AND s.code = el.struct_code
)
ON CONFLICT (id) DO NOTHING;

-- ON CONFLICT DO UPDATE repairs the two placeholder templates (LKG, I) in place.
INSERT INTO fee_structure_lines (id, institution_id, structure_id, head_id, amount, currency_code)
SELECT
  md5('shantiniketan:line:' || el.struct_code || ':' || el.head_code),
  'shantiniketan', s.id, h.id, el.amount, 'INR'
FROM cbse_lines el
JOIN fee_structures s ON s.institution_id = 'shantiniketan' AND s.code = el.struct_code
JOIN fee_heads h ON h.institution_id = 'shantiniketan' AND h.code = el.head_code
ON CONFLICT (structure_id, head_id) DO UPDATE SET amount = EXCLUDED.amount;

COMMIT;
