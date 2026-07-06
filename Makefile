.PHONY: format lint test coverage coverage-html coverage-report check

format:
	uv run ruff format .
	uv run ruff check --fix .

lint:
	uv run ruff check .
	uv run ty check .

test:
	uv run pytest

coverage:
	uv run pytest --cov=orchetto --cov-report=term-missing --cov-report=xml

coverage-html:
	uv run pytest --cov=orchetto --cov-report=html

coverage-report:
	uv run coverage report -m

check: lint coverage
