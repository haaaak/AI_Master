.PHONY: webhook ui ingest help

VENV = .venv/bin/activate

webhook:
	source $(VENV) && uvicorn src.webhook_server:app --host 0.0.0.0 --port 8000 --reload

ui:
	source $(VENV) && streamlit run app.py

ingest:
	source $(VENV) && python src/ingestion.py

help:
	@echo "사용 가능한 명령어:"
	@echo "  make webhook  - Webhook 서버 실행 (FastAPI, port 8000)"
	@echo "  make ui       - Streamlit UI 실행 (port 8501)"
	@echo "  make ingest   - 벡터 DB 데이터 적재"
