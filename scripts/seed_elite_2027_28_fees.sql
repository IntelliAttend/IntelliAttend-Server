-- ELITE (A/C Block, Kranthi Nagar) 2027-28 fee catalogue for Shantiniketan.
-- Source: "DAYSCHOLAR FEE PARTICULARS - A/C BLOCK" circular (printed 2026-2027).
-- Academic (tuition), store (books) and transport (bus) are separate fee firms
-- with service_domain on each head so receipts route to the right domain.
-- Idempotent: safe to re-run; never mutates existing fee agreement snapshots.

BEGIN;

-- 1. Class programmes (only the ones missing; NURSERY, LKG, I exist).
INSERT INTO programs (id, institution_id, department_id, name, code, duration_years)
VALUES
  ('shantiniketan:UKG',   'shantiniketan', 'shantiniket:3e59d1d8', 'UKG', 'UKG', 1),
  ('shantiniketan:II',    'shantiniketan', 'shantiniket:3e59d1d8', 'II',  'II',  1),
  ('shantiniketan:III',   'shantiniketan', 'shantiniket:3e59d1d8', 'III', 'III', 1),
  ('shantiniketan:IV',    'shantiniketan', 'shantiniket:3e59d1d8', 'IV',  'IV',  1),
  ('shantiniketan:V',     'shantiniketan', 'shantiniket:3e59d1d8', 'V',   'V',   1),
  ('shantiniketan:VI',    'shantiniketan', 'shantiniket:3e59d1d8', 'VI',  'VI',  1),
  ('shantiniketan:VII',   'shantiniketan', 'shantiniket:3e59d1d8', 'VII', 'VII', 1),
  ('shantiniketan:VIII',  'shantiniketan', 'shantiniket:3e59d1d8', 'VIII','VIII',1),
  ('shantiniketan:IX',    'shantiniketan', 'shantiniket:3e59d1d8', 'IX',  'IX',  1)
ON CONFLICT (id) DO NOTHING;

-- 2. Billing firms by domain (SHANTINIKETAN = academic, already exists).
INSERT INTO fee_firms (id, institution_id, code, name, description, sort_order)
SELECT md5('shantiniketan:firm:' || v.code), 'shantiniketan', v.code, v.name, v.description, 1
FROM (VALUES
  ('STORE',     'Store - Books',     'Normal books and Olympiad books'),
  ('TRANSPORT', 'Transport - Bus',   'Bus route fee per route')
) AS v(code, name, description)
WHERE NOT EXISTS (
  SELECT 1 FROM fee_firms f WHERE f.institution_id = 'shantiniketan' AND f.code = v.code
)
ON CONFLICT (id) DO NOTHING;

-- 3. Fee heads. Optional add-ons (Olympiad, bus) are is_mandatory = false.
INSERT INTO fee_heads
  (id, institution_id, firm_id, code, name, recurrence, is_mandatory, is_active, sort_order, service_domain)
SELECT
  md5('shantiniketan:head:' || v.code),
  'shantiniketan',
  f.id,
  v.code, v.name, 'once', v.is_mandatory, true, 10, v.service_domain
FROM (VALUES
  ('music_dance',         'SHANTINIKETAN', 'Music & Dance Fee', true,  'tuition'),
  ('computer',            'SHANTINIKETAN', 'Computer Fee', true,  'tuition'),
  ('olympiad',            'SHANTINIKETAN', 'Olympiad Fee (Classes VII, VIII)', false, 'tuition'),
  ('books',               'STORE',         'Normal Books Fee', true,  'stores'),
  ('olympiad_books',      'STORE',         'Olympiad Books Fee', false, 'stores'),
  ('bus_local',           'TRANSPORT',     'Bus Fee: Local', false, 'transport'),
  ('bus_8000',            'TRANSPORT',     'Bus Fee: Chapirevula, Venkateswarapuram, Togarch Edu, Udumalpuram, Raithunagar, Shilpa Nagar', false, 'transport'),
  ('bus_11000_kouluru',   'TRANSPORT',     'Bus Fee: Kouluru, Madhur, Brahmanapalle, Anupur, Bhupanapadu, Mitnal, Pusuluru', false, 'transport'),
  ('bus_11000_gopavaram', 'TRANSPORT',     'Bus Fee: Gopavaram, Gaggutur, Gundupapala, Kuluru, Lingala, Ontivelagala, Rayapadu, Tellapuri', false, 'transport'),
  ('bus_kalugotlla',      'TRANSPORT',     'Bus Fee: Kalugotlla', false, 'transport')
) AS v(code, firm_code, name, is_mandatory, service_domain)
JOIN fee_firms f ON f.institution_id = 'shantiniketan' AND f.code = v.firm_code
WHERE NOT EXISTS (
  SELECT 1 FROM fee_heads h WHERE h.institution_id = 'shantiniketan' AND h.code = v.code
)
ON CONFLICT (id) DO NOTHING;

-- 4. Structure lines: core (terms + academic extras + normal books) and add-ons.
CREATE TEMP TABLE elite_classes (code, programme_id, term1, term2, term3, books) AS
VALUES
  ('NURSERY', 'NURSERY',           14000, 12000, 8000, 3200),
  ('LKG',     'shantiniketan:LKG', 15000, 13000, 8000, 3500),
  ('UKG',     'shantiniketan:UKG', 15000, 13000, 8000, 4000),
  ('I',       'shantiniketan:I',   17000, 15000, 8000, 7500),
  ('II',      'shantiniketan:II',  17000, 15000, 8000, 7500),
  ('III',     'shantiniketan:III', 17000, 15000, 10000, 8300),
  ('IV',      'shantiniketan:IV',  17000, 15000, 10000, 8300),
  ('V',       'shantiniketan:V',   18000, 16000, 11000, 8300),
  ('VI',      'shantiniketan:VI',  20000, 17000, 11000, 8500),
  ('VII',     'shantiniketan:VII', 20000, 17000, 13000, 8500),
  ('VIII',    'shantiniketan:VIII',20000, 18000, 12000, 8500),
  ('IX',      'shantiniketan:IX',  23000, 22000, 15000, 9500);

CREATE TEMP TABLE elite_lines (struct_code, struct_name, programme_id, head_code, amount) AS
SELECT c.code || '-2728-ELITE', c.code || ' 2027-28 ELITE', c.programme_id, v.head_code, v.amount::numeric
FROM elite_classes c
CROSS JOIN LATERAL (VALUES
  ('term1',       c.term1::text),
  ('term2',       c.term2::text),
  ('term3',       c.term3::text),
  ('adm',         '5000'),
  ('sp',          '1500'),
  ('music_dance', '1000'),
  ('computer',    '1500'),
  ('books',       c.books::text)
) AS v(head_code, amount)
UNION ALL
SELECT * FROM (VALUES
  ('VI-2728-ELITE-OLYMPBOOKS',   'Olympiad Books VI 2027-28 ELITE',   'shantiniketan:VI',   'olympiad_books', 7000::numeric),
  ('VII-2728-ELITE-OLYMPBOOKS',  'Olympiad Books VII 2027-28 ELITE',  'shantiniketan:VII',  'olympiad_books', 7000::numeric),
  ('VIII-2728-ELITE-OLYMPBOOKS', 'Olympiad Books VIII 2027-28 ELITE', 'shantiniketan:VIII', 'olympiad_books', 8000::numeric),
  ('IX-2728-ELITE-OLYMPBOOKS',   'Olympiad Books IX 2027-28 ELITE',   'shantiniketan:IX',   'olympiad_books', 8000::numeric),
  ('VII-2728-ELITE-OLYMPIAD',    'Olympiad Fee VII 2027-28 ELITE',    'shantiniketan:VII',  'olympiad',       20000::numeric),
  ('VIII-2728-ELITE-OLYMPIAD',   'Olympiad Fee VIII 2027-28 ELITE',   'shantiniketan:VIII', 'olympiad',       20000::numeric),
  ('ADDON-ELITE-2728-BUS-LOCAL', 'Bus Local 2027-28 ELITE',           NULL,                 'bus_local',          6000::numeric),
  ('ADDON-ELITE-2728-BUS-8000',  'Bus Zone 8000 2027-28 ELITE',       NULL,                 'bus_8000',           8000::numeric),
  ('ADDON-ELITE-2728-BUS-11000-KOULURU',   'Bus Kouluru Zone 2027-28 ELITE',   NULL, 'bus_11000_kouluru',  11000::numeric),
  ('ADDON-ELITE-2728-BUS-11000-GOPAVARAM', 'Bus Gopavaram Zone 2027-28 ELITE', NULL, 'bus_11000_gopavaram',11000::numeric),
  ('ADDON-ELITE-2728-BUS-KALUGOTLLA',      'Bus Kalugotlla 2027-28 ELITE',     NULL, 'bus_kalugotlla',     12000::numeric)
) AS t(struct_code, struct_name, programme_id, head_code, amount);

INSERT INTO fee_structures
  (id, institution_id, code, name, programme_id, campus_id, academic_year, is_active, version)
SELECT DISTINCT
  md5('shantiniketan:struct:' || el.struct_code),
  'shantiniketan', el.struct_code, el.struct_name, el.programme_id,
  'shantiniketan:ELITE', '2027-28', true, 1
FROM elite_lines el
WHERE NOT EXISTS (
  SELECT 1 FROM fee_structures s
  WHERE s.institution_id = 'shantiniketan' AND s.code = el.struct_code
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO fee_structure_lines (id, institution_id, structure_id, head_id, amount, currency_code)
SELECT
  md5('shantiniketan:line:' || el.struct_code || ':' || el.head_code),
  'shantiniketan',
  s.id,
  h.id,
  el.amount,
  'INR'
FROM elite_lines el
JOIN fee_structures s ON s.institution_id = 'shantiniketan' AND s.code = el.struct_code
JOIN fee_heads h ON h.institution_id = 'shantiniketan' AND h.code = el.head_code
ON CONFLICT (structure_id, head_id) DO NOTHING;

COMMIT;
