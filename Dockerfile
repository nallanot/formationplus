FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m app
COPY . .
USER app
EXPOSE 8080
CMD ["sh","-c","python app.py init && exec gunicorn -b 0.0.0.0:8080 -w 2 app:app"]
