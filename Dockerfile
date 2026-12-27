FROM python:3.12-slim
WORKDIR /app
COPY packages/core-api/requirements.txt packages/core-api/requirements.txt
RUN pip install --no-cache-dir -r packages/core-api/requirements.txt
COPY . .
ENV LLM_PROVIDER=mock
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--app-dir", "packages/core-api", "--host", "0.0.0.0", "--port", "8000"]
