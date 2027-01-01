FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home wayline
COPY dispatch dispatch
COPY manage.py health.py ./
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER wayline
EXPOSE 8000
CMD ["waitress-serve","--listen=0.0.0.0:8000","--url-scheme=https","--threads=8","--max-request-body-size=1048576","dispatch.wsgi:application"]
