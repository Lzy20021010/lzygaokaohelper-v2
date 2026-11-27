# LzyGaokaoHelper-v2 生产镜像（Linux／Docker Compose 编排；单 worker 硬约束见 gunicorn.conf.py 注）
# 构建期源国内化（2026-11-26 r5 教训：deb.debian.org 直连 9948s／files.pythonhosted.org 断连）
#   默认＝阿里云 VPC 内网镜像（限阿里云实例内构建）；外部构建＝
#   --build-arg APT_MIRROR=mirrors.aliyun.com --build-arg PIP_MIRROR=mirrors.aliyun.com
FROM python:3.12-slim

ARG APT_MIRROR=mirrors.cloud.aliyuncs.com
ARG PIP_MIRROR=mirrors.cloud.aliyuncs.com

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_INDEX_URL=http://${PIP_MIRROR}/pypi/simple/ \
    PIP_TRUSTED_HOST=${PIP_MIRROR}

# mysqlclient 编译依赖（requirements.txt:39）＋ curl（web healthcheck）
#   （11-26 注：psycopg2 v1 遗留驱动已同笔清出 requirements，libpq-dev 随之撤除）
# apt 源替换兼容 deb822（.sources）与传统 sources.list 两种布局
RUN if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
      sed -i "s|http://deb.debian.org/debian|http://${APT_MIRROR}/debian|g; s|http://deb.debian.org/debian-security|http://${APT_MIRROR}/debian-security|g; s|http://security.debian.org|http://${APT_MIRROR}/debian-security|g" /etc/apt/sources.list.d/debian.sources; \
    else \
      sed -i "s|http://deb.debian.org|http://${APT_MIRROR}|g; s|http://security.debian.org|http://${APT_MIRROR}|g" /etc/apt/sources.list; \
    fi \
    && apt-get update && apt-get install -y --no-install-recommends \
    build-essential default-libmysqlclient-dev pkg-config curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --timeout 60 --retries 5 -r requirements.txt

COPY . .
# r7 修复（11-27）：.dockerignore 排除 logs/ ⇒ 镜像无 /app/logs，而 collectstatic 触发
# django.setup() 实例化 LOGGING FileHandler（logging 不建父目录）必炸。目录随镜像预建。
RUN mkdir -p logs && python manage.py collectstatic --noinput

EXPOSE 8001
CMD ["gunicorn", "LzyGaokaoHelper.wsgi:application", "-c", "deploy/gunicorn.conf.py"]
