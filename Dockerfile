FROM python:3.12-slim

# Set working directory in container
WORKDIR /app

# Copy and install python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source code files
COPY src/ ./src/

RUN mkdir -p /data

# Configure PYTHONPATH so python can locate the src module
ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1
ENV DATA_DIR=/data

# Set default environment variables
ENV HELP_CENTER_API_URL="https://support.optisigns.com/api/v2/help_center"
ENV HELP_CENTER_PAGE_URL="https://support.optisigns.com"

# Set script execution entry point
CMD ["python", "-m", "src.main"]
