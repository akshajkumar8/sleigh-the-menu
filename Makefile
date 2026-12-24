.PHONY: demo test run

demo:
	cd backend && MOCK_LLM=1 MAIL_POLL=0 PYTHONPATH=. .venv/bin/uvicorn app.main:app --port 8000

run:
	cd backend && MAIL_POLL=1 PYTHONPATH=. .venv/bin/uvicorn app.main:app --port 8000

test:
	cd backend && .venv/bin/pytest -q
