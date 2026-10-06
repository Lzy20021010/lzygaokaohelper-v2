# 请将代码复制至Python控制台（Django Shell）执行
from rest_framework.authtoken.models import Token

# 列出所有已生成的 Token
for t in Token.objects.all():
    print(f"用户: {t.user.username} | Token: {t.key}")