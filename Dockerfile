FROM python:3.12-slim

# Non-root user for safety
RUN useradd -m appuser

WORKDIR /app

# Install dependencies first (layer caching)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source — chown so the non-root user can read the files
COPY --chown=appuser:appuser app.py youtube_wrap.py ./

# Switch to non-root
USER appuser

EXPOSE 5052

ENV PYTHONUNBUFFERED=1 \
    FLASK_ENV=production \
    PORT=5052

CMD ["python", "app.py"]
