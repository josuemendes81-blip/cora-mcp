FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py clips.py ./
ENV MCP_TRANSPORT=http
CMD ["python", "server.py"]
