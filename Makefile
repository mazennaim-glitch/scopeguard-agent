.PHONY: install lint typecheck test eval eval-live adk-web adk-run tf-init tf-validate tf-plan deploy-agent-engine

install:
	python3 -m pip install -e ".[dev]"

lint:
	ruff check scopeguard tests eval

typecheck:
	mypy scopeguard

test:
	pytest tests/

eval:
	python3 -m eval.run_eval --mode offline

eval-live:
	adk eval scopeguard eval/golden_dataset.evalset.json --config_file_path eval/test_config.json

adk-web:
	adk web .

adk-run:
	adk run scopeguard

tf-init:
	cd terraform && terraform init

tf-validate:
	cd terraform && terraform fmt -check -recursive && terraform init -backend=false && terraform validate

tf-plan:
	cd terraform && terraform plan

deploy-agent-engine:
	@test -n "$(GOOGLE_CLOUD_PROJECT)" || (echo "Set GOOGLE_CLOUD_PROJECT first" && exit 1)
	@test -n "$(STAGING_BUCKET)" || (echo "Set STAGING_BUCKET=gs://... first" && exit 1)
	adk deploy agent_engine \
		--project="$(GOOGLE_CLOUD_PROJECT)" \
		--region="$${GOOGLE_CLOUD_LOCATION:-us-central1}" \
		--staging_bucket="$(STAGING_BUCKET)" \
		--display_name="scopeguard-agent" \
		scopeguard
