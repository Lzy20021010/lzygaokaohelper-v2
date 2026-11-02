from rest_framework.authentication import TokenAuthentication


class BearerTokenAuthentication(TokenAuthentication):
    """接受前端 `Authorization: Bearer <token>` 的 DRF Token 鉴权。

    原 TokenAuthentication 的 keyword='Token'，导致前端发的 Bearer 头
    从未被识别（真实鉴权长期依赖 sessionid），本类补上这一环。
    """

    keyword = 'Bearer'

    def authenticate_header(self, request):
        """返回 None ⇒ 无凭证请求由 DRF 强制为 403（与既有 SessionAuthentication 语义一致）
        （TokenAuthentication 默认返回 'Token' 会把无凭证 401，破坏 V5.3 判据）"""
        return None
