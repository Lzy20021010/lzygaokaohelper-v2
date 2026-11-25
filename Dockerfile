# LzyGaokaoHelper-v2 生产镜像（Linux／Docker Compose 编排；单 worker 硬约束见 gunicorn.conf.py 注）
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# mysqlclient 编译依赖（requirements.txt:39）＋ curl（web healthcheck）
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential default-libmysqlclient-dev pkg-config curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN python manage.py collectstatic --noinput

EXPOSE 8001
CMD ["gunicorn", "LzyGaokaoHelper.wsgi:application", "-c", "deploy/gunicorn.conf.py"]
