.PHONY: help selftest

help: ## list the commands
	@./dev --help

selftest: ## test this tool itself, no router or build needed
	@python3 -m unittest discover -s selftests -t .
