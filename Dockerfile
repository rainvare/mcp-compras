FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY mcp_compras ./mcp_compras
RUN pip install --no-cache-dir .
EXPOSE 8000
CMD ["mcp-compras", "--http", "--host", "0.0.0.0", "--port", "8000"]
