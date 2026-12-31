FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY static static
COPY samples samples
ENV DB_PATH=/tmp/invosync.db PORT=7860 PYTHONUNBUFFERED=1
EXPOSE 7860
# One worker on purpose: invoices are decided one at a time.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1"]
