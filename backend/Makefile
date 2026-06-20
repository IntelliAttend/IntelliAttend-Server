# Makefile for IntelliAttend Backend

.PHONY: install run seed test clean

PYTHON=venv/bin/python
PIP=venv/bin/pip
UVICORN=venv/bin/uvicorn

install:
	python3 -m venv venv
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements.txt

run:
	cd .. && ./start.sh

run-local:
	export PYTHONPATH=. && $(UVICORN) main:app --host 0.0.0.0 --port 8000 --reload

seed:
	export PYTHONPATH=. && $(PYTHON) scripts/seeding/seed_mrcet_data.py

test:
	export PYTHONPATH=. && $(PYTHON) scripts/test_smartboard_flow_internal_async.py

fix-faculty:
	export PYTHONPATH=. && $(PYTHON) scripts/fix_faculty_role.py

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
	rm -f *.log
	rm -f nohup.out
