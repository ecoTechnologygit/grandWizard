.PHONY: dev test smoke web-test emulate emulate-hosting deploy deploy-hosting

dev:
	python3 -m grand_wizard_backend

test:
	python3 -m unittest discover -s tests

smoke:
	python3 -m grand_wizard_backend --smoke

web-test:
	node web/app.test.js

emulate:
	firebase emulators:start --only functions --project demo-grand-wizard

emulate-hosting:
	firebase emulators:start --only functions,hosting --project demo-grand-wizard

deploy:
	firebase deploy --only functions

deploy-hosting:
	firebase deploy --only hosting
