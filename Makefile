.PHONY: check lint type test demo serve
DEMO ?= /tmp/dt-demo-repo

check: lint type test

lint:
	ruff check src tests
	ruff format --check src tests

type:
	pyright --pythonpath "$$(which python)"

test:
	pytest -q

demo:
	@bash scripts/make_demo_repo.sh $(DEMO) > /dev/null
	@rm -f /tmp/dt-demo.db
	@dt --db sqlite:////tmp/dt-demo.db scan $(DEMO) > /dev/null
	@dt --db sqlite:////tmp/dt-demo.db check $(DEMO) --base main --head agent/dependency-cleanup

serve:
	dt serve --port 8000
