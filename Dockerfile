FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PORT=5000

WORKDIR /app

RUN apt-get update && apt-get install -y \
    libpq-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/
ARG DEPENDENCY_REFRESH=1
RUN pip install --no-cache-dir --retries 10 --timeout 120 -r requirements.txt

COPY . /app

EXPOSE 5000

CMD ["python", "manage.py", "runserver", "0.0.0.0:5000"]
