.PHONY: check lint type test demo serve openapi eval-compile
# relative paths so this works the same on macOS, Linux, WSL and Git Bash on Windows
DEMO ?= .dt-run/demo-repo
DEMO_DB ?= .dt-run/dt-demo.db
# the STALE demo: make demo DEMO_HEAD=deps/bump-botocore
DEMO_HEAD ?= agent/dependency-cleanup

check: lint type test

lint:
	ruff check src tests scripts
	ruff format --check src tests scripts

type:
	pyright --pythonpath "$$(python -c 'import sys; print(sys.executable)')"

# fails under the coverage floor in pyproject.toml ([tool.coverage.report] fail_under)
test:
	pytest -q --cov

demo:
	@mkdir -p .dt-run
	@bash scripts/make_demo_repo.sh $(DEMO) > /dev/null
	@rm -f $(DEMO_DB)
	@dt --db sqlite:///$(DEMO_DB) scan --json $(DEMO) \
		| python -c "import json,sys; print(next(d['id'] for d in json.load(sys.stdin) \
			if d['snippet'] == 'urllib3<2'))" > .dt-run/demo-pin-id
	@dt --db sqlite:///$(DEMO_DB) assume "$$(cat .dt-run/demo-pin-id)" "botocore is below 1.31" \
		--check "dependency:botocore<1.31" --repo $(DEMO) > /dev/null
	@dt --db sqlite:///$(DEMO_DB) check $(DEMO) --base main --head $(DEMO_HEAD)
	@python scripts/demo_pr_reason.py $(DEMO)

serve:
	dt serve --port 8000

# regenerate the frozen API contract (#33) after an approved API change
openapi:
	python -m decision_tracker.openapi

# live LLM assumption compiler over the demo repo (#40); needs ANTHROPIC_API_KEY
eval-compile:
	python scripts/eval_compile.py
