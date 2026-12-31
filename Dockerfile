FROM python:3.12-slim
WORKDIR /app
RUN useradd --create-home --uid 10001 appuser
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY agentforge ./agentforge
RUN mkdir /app/data && chown -R appuser:appuser /app
USER appuser
ENV AGENTFORGE_DB=/app/data/agentforge.db
EXPOSE 8000
CMD ["uvicorn","agentforge.main:app","--host","0.0.0.0","--port","8000"]
