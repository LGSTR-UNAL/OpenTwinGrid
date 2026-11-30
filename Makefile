#################################################################################
# GLOBALS                                                                       #
#################################################################################

PROJECT_NAME = opensource_transmission_network
PYTHON_VERSION = 3.11
PYTHON_INTERPRETER = python


# -------------------- Environment setup

.PHONY: create_environment
create_environment: ## Set up python interpreter environment
	
	conda create --name $(PROJECT_NAME) python=$(PYTHON_VERSION) -y
	
	@echo ">>> conda env created. Activate with:\nconda activate $(PROJECT_NAME)"

.PHONY: requirements
requirements: ## Install Python Dependencies
	$(PYTHON_INTERPRETER) -m pip install -U pip
	$(PYTHON_INTERPRETER) -m pip install -r requirements.txt

# -------------------- Cleanup, linting, and formatting

.PHONY: clean
clean: ## Delete all compiled Python files
	find . -type f -name "*.py[co]" -delete
	find . -type d -name "__pycache__" -delete

.PHONY: lint
lint: ## Lint using flake8 and black (use `make format` to do formatting)
	flake8 ${PROJECT_NAME}
	isort --check --diff --profile black ${PROJECT_NAME}
	black --check --config pyproject.toml ${PROJECT_NAME}

.PHONY: format
format: ## Format source code with black
	black --config pyproject.toml ${PROJECT_NAME}

# -------------------- Programming commands (dataset, pipelines, etc.)

.PHONY: data
data: requirements egrid eia   ## Prepare public input data [requirements, egrid, eia]

.PHONY: pickle
pickle:   ## (legacy, HIFLD) Make dataset and pickle files
	$(PYTHON_INTERPRETER) ${PROJECT_NAME}/dataset.py hifld-network

.PHONY: csv
csv:      ## (legacy, HIFLD) Create CSV files
	$(PYTHON_INTERPRETER) ${PROJECT_NAME}/dataset.py pkl2csv

.PHONY: egrid
egrid:   ## Get genrators from eGRID dataset
	$(PYTHON_INTERPRETER) ${PROJECT_NAME}/dataset.py egrid

.PHONY: eia
eia:   ## Download historical demand data from EIA & GitHub
	$(PYTHON_INTERPRETER) ${PROJECT_NAME}/api_interface/eia.py histload

.PHONY: nrel-end-use-load-profiles
nrel-end-use-load-profiles:   ## Download load profiles from NREL
	$(PYTHON_INTERPRETER) ${PROJECT_NAME}/api_interface/nrel_end_use_load_profiles.py histload


# -------------------- Tests and validation

.PHONY: test
test:   ## Run the unit tests
	$(PYTHON_INTERPRETER) -m pytest -q tests

.PHONY: validation
validation:   ## Reproduce the DFAX validation and line-parameter sensitivity of the OTG paper
	$(PYTHON_INTERPRETER) validation/sensitivity_line_geometry.py
	$(PYTHON_INTERPRETER) validation/dfax_system_contingency.py
	$(PYTHON_INTERPRETER) validation/dfax_regenerate.py
	$(PYTHON_INTERPRETER) validation/dfax_mc_final.py --samples 1000


# -------------------- Makefile help

.DEFAULT_GOAL := help

help:				## Print help for Makefile list
	@grep -E '(^[a-zA-Z_-]+:.*?##.*$$)|(^# --------------------)' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}{printf "\033[32m %-35s\033[0m %s\n", $$1, $$2}' | sed -e 's/\[32m # --------------------/[33m===============/'
