FROM python:3.13-slim
# antiword reads old .doc resumes
RUN apt-get update && apt-get install -y --no-install-recommends antiword && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY knowledge knowledge
RUN useradd --no-create-home appuser
USER appuser
# One worker: the AI-call queue lives inside the server on the free plan.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log"]
