# Optional shortcuts. Every target is a plain uv command; see README.md.
.PHONY: setup seed train demo test lint benchmark docker
setup: ; uv sync
seed: ; uv run bankguard seed --reset
train: ; uv run bankguard train
demo: ; uv run bankguard demo
test: ; uv run pytest -q
lint: ; uv run ruff check src tests
benchmark: ; uv run bankguard benchmark
docker: ; docker compose up -d --build
