FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY pyproject.toml ./
COPY kyb ./kyb
COPY fixtures ./fixtures
# Editable install keeps the code in /app next to fixtures/.
RUN pip install --no-cache-dir -e . \
    && useradd --create-home --uid 10001 app
USER app

# Defaults to offline fixture mode. For real vendors pass KYB_MODE=live and the keys.
ENV KYB_MODE=fixtures
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uvicorn", "kyb.main:app", "--host", "0.0.0.0", "--port", "8000"]
