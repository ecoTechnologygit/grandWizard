.PHONY: dev test smoke emulate deploy

dev:
	python3 -m grand_wizard_backend

test:
	python3 -m unittest discover -s tests

smoke:
	python3 -m grand_wizard_backend --smoke

emulate:
	firebase emulators:start --only functions --project demo-grand-wizard

deploy:
	firebase deploy --only functions
