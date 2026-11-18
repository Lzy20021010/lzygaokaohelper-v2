from rest_framework import exceptions, status
from rest_framework.authentication import TokenAuthentication


class InvalidToken(exceptions.APIException):
    """登录凭证无效或已过期。

    刻意不继承 AuthenticationFailed：DRF 在认证头为空时会把「未认证」类异常
    一律改成 403，导致前端只认 401 的重新登录逻辑永远不会触发。本异常不是那两个
    类的子类，因此可以稳定返回 401，与「无凭证仍是 403」的既有口径并存。
    """

    status_code = status.HTTP_401_UNAUTHORIZED
    default_detail = '登录状态已失效，请重新登录。'
    default_code = 'token_invalid'


class BearerTokenAuthentication(TokenAuthentication):
    """接受前端 `Authorization: Bearer <token>` 的 DRF Token 鉴权。

    原 TokenAuthentication 的 keyword='Token'，导致前端发的 Bearer 头
    从未被识别（真实鉴权长期依赖 sessionid），本类补上这一环。
    """

    keyword = 'Bearer'

    def authenticate(self, request):
        """有凭证但无效/过期 ⇒ 401；完全没有凭证由 authenticate_header 决定（403）。"""
        try:
            return super().authenticate(request)
        except exceptions.AuthenticationFailed as exc:
            raise InvalidToken() from exc

    def authenticate_header(self, request):
        """返回 None ⇒ 无凭证请求由 DRF 强制为 403（与既有 SessionAuthentication 语义一致）
        （TokenAuthentication 默认返回 'Token' 会把无凭证 401，破坏 V5.3 判据）"""
        return None
