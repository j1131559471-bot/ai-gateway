FROM python:3.13-alpine
RUN apk add --no-cache py3-pillow font-wqy-zenhei
WORKDIR /app
COPY app.py .
CMD ["python3", "app.py"]
