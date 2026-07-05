.PHONY: format lint test check

format:
	uv run ruff format .

lint:
	uv run ruff check .
	uv run ty check .

test:
	uv run pytest

check: lint test
