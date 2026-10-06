"""
Lzy高招咨询业务智能平台 WSGI配置文件
"""
import os
from django.core.wsgi import get_wsgi_application

#以下为Django项目配置，如无需要请勿修改
"""
WSGI config for LzyGaokaoHelper project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/wsgi/
"""
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "LzyGaokaoHelper.settings")
application = get_wsgi_application()
