from common.utils.CacheManager import CacheManager
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.sessions.models import Session
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.generics import RetrieveUpdateAPIView, ListAPIView
from rest_framework.authtoken.models import Token
from .serializers import LoginSerializer, UserDetailSerializer, CounselorSerializer
import logging

logger = logging.getLogger(__name__)

class BaseUserRoleView(APIView):
    """
    AI分析模块的基础视图类
    包含AI分析模块中所有视图共用的方法和属性
    """

    def _get_client_ip(self, request):
        """
        获取客户端真实IP地址
        支持 X-Forwarded-For 头部
        """
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip

class LoginView(BaseUserRoleView, APIView):
    permission_classes = []  # 登录接口不需要认证
    authentication_classes = []  # 登录接口不需要认证

    def post(self, request):
        logger.info("收到用户登录请求", extra={
            'username': request.data.get('username'),
            'client_ip': self._get_client_ip(request),
            'user_agent': request.META.get('HTTP_USER_AGENT', '')[:100]
        })
        
        serializer = LoginSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.validated_data['user']
            
            # 登录用户
            login(request, user)
            
            # 获取或创建Token
            token, created = Token.objects.get_or_create(user=user)
            
            # 序列化用户信息
            user_serializer = UserDetailSerializer(user)
            
            logger.info("用户登录成功", extra={
                'user_id': user.id,
                'username': user.username,
                'role': getattr(user, 'role', None),
                'token_created': created,
                'login_method': 'credentials'
            })
            
            return Response({
                'success': True,
                'message': '登录成功',
                'token': token.key,
                'user': user_serializer.data
            }, status=status.HTTP_200_OK)
        else:
            logger.warning("用户登录失败", extra={
                'username': request.data.get('username'),
                'client_ip': self._get_client_ip(request),
                'errors': serializer.errors
            })
            return Response({
                'success': False,
                'message': '登录失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

class LogoutView(BaseUserRoleView, APIView):
    def post(self, request):
        user = request.user
        
        logger.info("收到用户登出请求", extra={
            'user_id': user.id if user.is_authenticated else None,
            'username': getattr(user, 'username', None),
            'client_ip': self._get_client_ip(request)
        })
        
        # 删除用户的Token
        try:
            request.user.auth_token.delete()
        except AttributeError:
            pass
        
        # 清除用户的所有会话数据
        if user.is_authenticated:
            # 删除用户的所有活动会话
            for session in Session._default_manager.all():
                if str(session.get_decoded().get('_auth_user_id')) == str(user.pk) and session.expire_date > timezone.now():
                    session.delete()
            
            # Django内置登出 - 同步清除session和认证状态
            logout(request)
        
        logger.info("用户登出成功", extra={
            'user_id': user.id,
            'username': user.username
        })
        
        return Response({
            'success': True,
            'message': '登出成功'
        }, status=status.HTTP_200_OK)

class UserProfileView(BaseUserRoleView, RetrieveUpdateAPIView):
    serializer_class = UserDetailSerializer
    
    def get_object(self):
        return self.request.user
    
    def get(self, request):
        user = request.user
        
        logger.info("收到获取用户资料请求", extra={
            'user_id': user.id,
            'username': user.username,
            'client_ip': self._get_client_ip(request)
        })
        
        # 尝试从缓存获取用户信息
        cache_key = CacheManager.get_key('user_role', 'user', user.id)
        cached_data = CacheManager.get(cache_key)
        
        if cached_data:
            logger.info("用户资料命中缓存", extra={'user_id': user.id})
            # 缓存命中，直接返回
            return Response({
                'success': True,
                'data': cached_data,
                'from_cache': True
            })
        
        # 缓存未命中，使用序列化器
        serializer = UserDetailSerializer(user)
        
        # 更新缓存（使用模块默认超时时间）
        user_data = serializer.data
        timeout = CacheManager.get_module_timeout('user_role')
        CacheManager.set(cache_key, user_data, timeout=timeout)
        
        logger.info("用户资料未命中缓存，已更新缓存", extra={'user_id': user.id})
        
        return Response({
            'success': True,
            'data': user_data,
            'from_cache': False
        })
    
    def put(self, request):
        user = request.user
        
        logger.info("收到更新用户资料请求", extra={
            'user_id': user.id,
            'username': user.username,
            'client_ip': self._get_client_ip(request)
        })
        
        serializer = UserDetailSerializer(user, data=request.data, partial=False)
        if serializer.is_valid():
            serializer.save()
            
            # 清除缓存（下次获取时会重新缓存最新数据）
            cache_key = CacheManager.get_key('user_role', 'user', user.id)
            CacheManager.delete(cache_key)
            
            logger.info("用户资料更新成功", extra={
                'user_id': user.id,
                'updated_fields': list(request.data.keys())
            })
            
            return Response({
                'success': True,
                'message': '更新成功',
                'data': serializer.data
            }, status=status.HTTP_200_OK)
        else:
            logger.warning("用户资料更新失败", extra={
                'user_id': user.id,
                'errors': serializer.errors
            })
            return Response({
                'success': False,
                'message': '更新失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)
    
    def patch(self, request):
        user = request.user
        
        logger.info("收到部分更新用户资料请求", extra={
            'user_id': user.id,
            'username': user.username,
            'client_ip': self._get_client_ip(request)
        })
        
        serializer = UserDetailSerializer(user, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            
            # 清除缓存（下次获取时会重新缓存最新数据）
            cache_key = CacheManager.get_key('user_role', 'user', user.id)
            CacheManager.delete(cache_key)
            
            logger.info("用户资料部分更新成功", extra={
                'user_id': user.id,
                'updated_fields': list(request.data.keys())
            })
            
            return Response({
                'success': True,
                'message': '更新成功',
                'data': serializer.data
            }, status=status.HTTP_200_OK)
        else:
            logger.warning("用户资料部分更新失败", extra={
                'user_id': user.id,
                'errors': serializer.errors
            })
            return Response({
                'success': False,
                'message': '更新失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)


class ChangePasswordView(BaseUserRoleView, APIView):
    def post(self, request):
        user = request.user

        logger.info("收到修改密码请求", extra={
            'user_id': user.id,
            'username': user.username,
            'client_ip': self._get_client_ip(request)
        })

        old_password = request.data.get('old_password')
        new_password = request.data.get('new_password')
        confirm_password = request.data.get('confirm_password')

        # 验证必填字段
        if not old_password or not new_password:
            logger.warning("修改密码失败：缺少必填字段", extra={
                'user_id': user.id
            })
            return Response({
                'success': False,
                'message': '请提供旧密码和新密码',
                'errors': {
                    'old_password': ['旧密码为必填项'] if not old_password else [],
                    'new_password': ['新密码为必填项'] if not new_password else []
                }
            }, status=status.HTTP_400_BAD_REQUEST)

        # 验证新密码一致性
        if new_password != confirm_password:
            logger.warning("修改密码失败：两次输入的新密码不一致", extra={
                'user_id': user.id
            })
            return Response({
                'success': False,
                'message': '两次输入的新密码不一致',
                'errors': {
                    'confirm_password': ['两次输入的密码不一致']
                }
            }, status=status.HTTP_400_BAD_REQUEST)

        # 验证旧密码
        if not user.check_password(old_password):
            logger.warning("修改密码失败：旧密码错误", extra={
                'user_id': user.id
            })
            return Response({
                'success': False,
                'message': '旧密码错误',
                'errors': {
                    'old_password': ['旧密码错误']
                }
            }, status=status.HTTP_400_BAD_REQUEST)

        # 设置新密码
        user.set_password(new_password)
        user.save()

        # 更新会话认证哈希，避免用户被登出
        update_session_auth_hash(request, user)

        logger.info("用户密码修改成功", extra={
            'user_id': user.id,
            'username': user.username
        })

        return Response({
            'success': True,
            'message': '密码修改成功'
        }, status=status.HTTP_200_OK)

class CounselorListView(BaseUserRoleView, ListAPIView):
    """
    咨询师列表视图
    根据当前用户角色返回可供选择的咨询师列表：
    - SA（超级管理员）：可以看到所有 CS、IA、SA
    - IA（机构管理员）：只能看到 CS 和 IA，不能选择 SA
    - CS（高考咨询师）：不适用，无法访问此接口
    """
    serializer_class = CounselorSerializer
    
    def get_queryset(self):
        from .models import SystemUser
        user = self.request.user
        
        # CS（高考咨询师）不允许访问此接口
        if getattr(user, 'role', None) == 'CS':
            return SystemUser.objects.none()
        
        # 默认返回活跃的 CS（高考咨询师）和 IA（机构管理员）
        queryset = SystemUser.objects.filter(
            role__in=['CS', 'IA'],
            is_active=True
        )
        
        # 如果是超级管理员，也可以看到其他 SA
        if user.is_superuser or getattr(user, 'role', None) == 'SA':
            queryset = SystemUser.objects.filter(
                role__in=['CS', 'IA', 'SA'],
                is_active=True
            )
        
        return queryset.order_by('last_name', 'first_name')
    
    def get(self, request):
        logger.info("收到获取咨询师列表请求", extra={
            'client_ip': self._get_client_ip(request),
            'user_id': request.user.id if request.user.is_authenticated else None
        })
        
        queryset = self.get_queryset()
        serializer = CounselorSerializer(queryset, many=True)
        
        logger.info(f"咨询师列表查询成功，共{queryset.count()}条记录", extra={
            'count': queryset.count()
        })
        
        return Response({
            'success': True,
            'data': serializer.data,
            'total': queryset.count()
        }, status=status.HTTP_200_OK)