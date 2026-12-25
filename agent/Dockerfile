FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY relay_agent.py model_notes.py diagnosis.py diagnostic_search.py diagnostic_model.py harness.py case_review.py ./
COPY knowledge ./knowledge
CMD ["python", "-m", "uvicorn", "relay_agent:app", "--host", "0.0.0.0", "--port", "8000"]
