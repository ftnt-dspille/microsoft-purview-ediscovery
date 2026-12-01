# Test, seed and live targets for microsoft-purview-ediscovery-v2.
#   make test                                  offline pytest with a coverage gate (no tenant)
#   make seed INSTANCE=<alias>                 idempotent: scratch case, two custodians, two searches
#   make live INSTANCE=<alias>                 probe mail, then the live harness on one box (instance is required)
# Credentials for the app registration load from an envrun file (never printed):
#   make live INSTANCE=<alias> LIVE_ENV=~/path/to/.env.m365
# Setup: see README "Setting up a test environment".

VENV ?= .venv
PY ?= python3
PYTHON := $(VENV)/bin/python
PYFSR ?= pyfsr
COV_MIN ?= 80
INSTANCE ?=
LIVE_ENV ?=
PURVIEW_CONFIG ?= M365 Lab
PURVIEW_PROTECTED_PREFIXES ?=
PURVIEW_PROBE_WAIT ?= 300

ENVRUN := $(if $(LIVE_ENV),envrun $(LIVE_ENV) --,)

.PHONY: setup test seed live

setup: $(VENV)/.installed

$(VENV)/.installed: requirements-dev.txt
	$(PY) -m venv $(VENV)
	$(VENV)/bin/pip install -q -r requirements-dev.txt pytest-cov $(PYFSR)
	@touch $@

test: setup
	$(PYTHON) -m pytest -q --cov=. --cov-config=.coveragerc --cov-report=term --cov-fail-under=$(COV_MIN)

seed: setup
	@test -n "$(INSTANCE)" || { echo "usage: make seed INSTANCE=<pyfsr-alias>" >&2; exit 2; }
	$(ENVRUN) env PYFSR_INSTANCE=$(INSTANCE) PURVIEW_CONFIG="$(PURVIEW_CONFIG)" \
		PURVIEW_PROTECTED_PREFIXES="$(PURVIEW_PROTECTED_PREFIXES)" \
		$(PYTHON) tools/seed_purview.py --instance $(INSTANCE)

live: setup
	@test -n "$(INSTANCE)" || { echo "usage: make live INSTANCE=<pyfsr-alias>" >&2; exit 2; }
	$(ENVRUN) env PURVIEW_PROBE_WAIT=$(PURVIEW_PROBE_WAIT) $(PYTHON) tools/live_probe.py
	$(ENVRUN) env PURVIEW_CONFIG="$(PURVIEW_CONFIG)" $(PYTHON) -m pyfsr.connector_live --instance $(INSTANCE)
