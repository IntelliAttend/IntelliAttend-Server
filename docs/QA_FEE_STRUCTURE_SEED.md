# QA fee-structure seed (dev/test only)

The Admissions "Agree fee structure" step needs named fee structures. Run this
script once on the local dev database before exercising the Admissions BPT or
the fee-structure dropdown in the AdminPanel:

```bash
cd /Users/bijjalasrisai/Dev/IntelliAttend-Server/backend
../.venv/bin/python -m scripts.seed_fee_structures
```

It creates, for tenant `mrcet`:

- firm `QA-TUI` (QA Tuition)
- heads `QA-TUITION`, `QA-LAB`, `QA-LIBRARY`
- structures `QA-2026-UG-STD`, `QA-2026-UG-HON`, `QA-2026-PG-STD`

The script is idempotent: existing codes are skipped. It is **not** an Alembic
migration and changes no schema. Do not run it against staging or production.
