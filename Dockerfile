FROM python:3.13-alpine
RUN apk add --no-cache font-wqy-zenhei && pip install --no-cache-dir pillow
WORKDIR /app
COPY app.py .
CMD ["python3", "app.py"]
