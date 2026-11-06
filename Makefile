.PHONY: check lint type test demo serve
# relative paths so this works the same on macOS, Linux, WSL and Git Bash on Windows
DEMO ?= .dt-run/demo-repo
DEMO_DB ?= .dt-run/dt-demo.db

check: lint type test

lint:
	ruff check src tests
	ruff format --check src tests

type:
	pyright --pythonpath "$$(python -c 'import sys; print(sys.executable)')"

test:
	pytest -q

demo:
	@mkdir -p .dt-run
	@bash scripts/make_demo_repo.sh $(DEMO) > /dev/null
	@rm -f $(DEMO_DB)
	@dt --db sqlite:///$(DEMO_DB) scan $(DEMO) > /dev/null
	@dt --db sqlite:///$(DEMO_DB) check $(DEMO) --base main --head agent/dependency-cleanup

serve:
	dt serve --port 8000
