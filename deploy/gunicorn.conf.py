# LzyGaokaoHelper-v2 gunicorn 配置（生产 Linux；单 worker 硬约束：
# get_search_service() 模块级单例 + Milvus Lite .db 单进程独占无认证 ⇒ 禁 workers>1）
bind = '127.0.0.1:8001'
workers = 1
worker_class = 'gthread'
threads = int(__import__('os').getenv('GUNICORN_THREADS', '8'))
timeout = 120
graceful_timeout = 30
daemon = False
pidfile = None
accesslog = None
errorlog = '-'
proc_name = 'lzygk-gunicorn'
raw_env = ['DJANGO_SETTINGS_MODULE=LzyGaokaoHelper.settings']
