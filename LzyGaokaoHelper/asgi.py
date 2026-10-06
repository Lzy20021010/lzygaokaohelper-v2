"""
Lzy高招咨询业务智能平台 ASGI配置文件
"""
import os
from django.core.asgi import get_asgi_application

#以下为Django项目配置，如无需要请勿修改
"""
ASGI config for LzyGaokaoHelper project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/asgi/
"""
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "LzyGaokaoHelper.settings")
application = get_asgi_application()
