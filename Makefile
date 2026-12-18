.DEFAULT_GOAL := help

PORT ?= 8000

.PHONY: help install test black lint docs docs-build docs-clean

help:
	@printf '%s\n' \
		'install     Install the project and dev/docs dependencies' \
		'test        Run the test suite' \
		'black       Format Python files with Ruff (Black-compatible)' \
		'lint        Check Python files with Ruff' \
		'docs        Serve the documentation at http://127.0.0.1:$(PORT)' \
		'docs-build  Build the documentation and check for warnings' \
		'docs-clean  Remove the generated site directory'

install:
	uv sync --group dev --group docs

test:
	uv run --group dev pytest -q

black:
	uv run --group dev ruff format .

lint:
	uv run --group dev ruff check --select E9,F63,F7,F82 src/eu_electricity_forecast tests

docs:
	uv run --group docs mkdocs serve -a 127.0.0.1:$(PORT)

docs-build:
	uv run --group docs mkdocs build --strict

docs-clean:
	rm -rf site
