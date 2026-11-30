FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY model_agent.py /app/model_agent.py
USER 65532:65532
ENTRYPOINT ["python", "-I", "-B", "/app/model_agent.py"]
