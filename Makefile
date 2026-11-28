.PHONY: test lint

test:
	python3 -m unittest discover -s lab1/tests -v

lint:
	bash -n lab1/lab.sh
	bash -n lab1/provision.sh
	bash -n lab1/install-packages.sh
	node --check lab1/mongo.js
	python3 -c 'import json; from pathlib import Path; [json.loads(p.read_text()) for p in Path("lab1").rglob("*.json")]'
	git diff --check
