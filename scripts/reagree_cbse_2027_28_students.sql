-- Re-agree the 6 existing 2027-28 CBSE students to their corrected class
-- structures. Old agreements are superseded (kept for audit); receipts are
-- untouched and remain matched by student_id + academic_year.

BEGIN;

CREATE TEMP TABLE reagree_map (student_id, structure_code) AS
VALUES
  ('6001@shantiniketan.school',  'I-2728-CBSE'),
  ('ss197@shantiniketan.school', 'NURSERY-2728-CBSE'),
  ('ss198@shantiniketan.school', 'NURSERY-2728-CBSE'),
  ('ss199@shantiniketan.school', 'NURSERY-2728-CBSE'),
  ('ss200@shantiniketan.school', 'LKG-2728-CBSE'),
  ('ss201@shantiniketan.school', 'NURSERY-2728-CBSE');

UPDATE fee_agreements old
SET status = 'superseded', updated_at = now()
FROM reagree_map m
JOIN fee_structures s ON s.institution_id = 'shantiniketan' AND s.code = m.structure_code
WHERE old.institution_id = 'shantiniketan'
  AND old.student_id = m.student_id
  AND old.academic_year = '2027-28'
  AND old.status = 'active'
  AND NOT EXISTS (
    SELECT 1 FROM fee_agreements fresh
    WHERE fresh.institution_id = 'shantiniketan'
      AND fresh.student_id = m.student_id
      AND fresh.academic_year = '2027-28'
      AND fresh.status = 'active'
      AND fresh.id = md5('shantiniketan:reagree:' || m.student_id)
      AND fresh.structure_id = s.id
  );

INSERT INTO fee_agreements
  (id, institution_id, student_id, structure_id, academic_year, status, agreed_total,
   agreed_by, currency_code)
SELECT
  md5('shantiniketan:reagree:' || m.student_id),
  'shantiniketan', m.student_id, s.id, '2027-28', 'active',
  COALESCE((SELECT sum(l.amount) FROM fee_structure_lines l WHERE l.structure_id = s.id), 0),
  'admin@shantiniketan.intelliattend.com', 'INR'
FROM reagree_map m
JOIN fee_structures s ON s.institution_id = 'shantiniketan' AND s.code = m.structure_code
WHERE NOT EXISTS (
  SELECT 1 FROM fee_agreements a
  WHERE a.institution_id = 'shantiniketan'
    AND a.student_id = m.student_id
    AND a.academic_year = '2027-28'
    AND a.status = 'active'
    AND a.structure_id = s.id
);

INSERT INTO fee_agreement_lines (id, institution_id, agreement_id, head_id, agreed_amount, currency_code)
SELECT
  md5('shantiniketan:reagree-line:' || a.student_id || ':' || h.code),
  'shantiniketan', a.id, sl.head_id, sl.amount, 'INR'
FROM fee_agreements a
JOIN reagree_map m ON m.student_id = a.student_id
JOIN fee_structures s ON s.id = a.structure_id AND s.code = m.structure_code
JOIN fee_structure_lines sl ON sl.structure_id = s.id
JOIN fee_heads h ON h.id = sl.head_id
WHERE a.institution_id = 'shantiniketan'
  AND a.academic_year = '2027-28'
  AND a.status = 'active'
  AND a.id = md5('shantiniketan:reagree:' || a.student_id)
ON CONFLICT (id) DO NOTHING;

COMMIT;
