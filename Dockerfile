# The gate and web page. Keys are passed at run time, never baked into the image:
#   docker build -t aevum-payee-guard .
#   docker run -p 8787:8787 -e SRA_GATE_KEY -e SRA_RECEIPT_KEY -v "$PWD/gate/config.json:/app/gate/config.json" aevum-payee-guard
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY gate gate
COPY web web
EXPOSE 8787
CMD ["uvicorn", "gate.app:app", "--host", "0.0.0.0", "--port", "8787"]
