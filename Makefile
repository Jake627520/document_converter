install:
	python3 -m pip install -e .

test:
	python3 -m pytest -q

coverage:
	pytest --cov=document_converter --cov-report=term-missing --cov-report=html

lint:
	python3 -m compileall document_converter tests

audit:
	# Pillow 13.1.0 fixes GHSA-rr9w-vmjp-9cg9 / CVE-2026-137940 but is not on
	# PyPI yet (scheduled 2027-01-02). Ignore only that unpatched advisory.
	pip-audit --strict --desc --ignore-vuln GHSA-rr9w-vmjp-9cg9 --ignore-vuln CVE-2026-137940
	pip-licenses --fail-on="AGPL;GPLv3"

specs:
	@echo "Validating OpenSpec changes and specs..."
	openspec validate --all

help:
	document-converter --help
