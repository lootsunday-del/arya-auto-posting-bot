FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system arya \
    && useradd --system --gid arya arya
COPY bot.py config.py ./
COPY database/ database/
COPY handlers/ handlers/
COPY keyboards/ keyboards/
COPY services/ services/
COPY templates/ templates/
COPY utils/ utils/
USER arya
CMD ["python", "-m", "bot"]
