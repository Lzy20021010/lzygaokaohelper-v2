# LzyGaokaoHelper-v2 gunicorn 配置（生产 Linux；单 worker 硬约束：
# get_search_service() 模块级单例 + Milvus Lite .db 单进程独占无认证 ⇒ 禁 workers>1）
bind = '0.0.0.0:8001'  # DEPLOY-04：Compose 下 nginx 容器经服务名访问 web，须监听全部接口；端口不对公网发布（compose 只 expose，公网仅 nginx 80/443）
workers = 1
worker_class = 'gthread'
threads = int(__import__('os').getenv('GUNICORN_THREADS', '8'))
timeout = 120
graceful_timeout = 30
daemon = False
pidfile = None
accesslog = None
errorlog = '-'
proc_name = 'lzygaokaohelper-v2-gunicorn'
raw_env = ['DJANGO_SETTINGS_MODULE=LzyGaokaoHelper.settings']
