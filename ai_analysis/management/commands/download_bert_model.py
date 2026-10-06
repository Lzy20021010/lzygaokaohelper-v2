"""
BERT模型预下载管理命令

使用方法:
    python manage.py download_bert_model
    
或者指定缓存目录:
    python manage.py download_bert_model --cache_dir ./ai_models/bert_cache
"""
from django.core.management.base import BaseCommand, CommandError
from transformers import BertTokenizer, BertModel
import os

class Command(BaseCommand):
    help = '预下载 BERT模型到本地缓存目录'
    
    def add_arguments(self, parser):
        parser.add_argument(
            '--model_name',
            type=str,
            default='bert-base-chinese',
            help='模型名称 (默认：bert-base-chinese)'
        )
        parser.add_argument(
            '--cache_dir',
            type=str,
            default=None,
            help='模型缓存目录 (默认：使用 settings.py 中配置的路径)'
        )
    
    def handle(self, *args, **options):
        model_name = options['model_name']
        cache_dir = options['cache_dir']
        
        # 如果没有指定 cache_dir，使用 settings.py 中的配置
        if not cache_dir:
            from django.conf import settings
            bert_config = settings.AI_ANALYSIS_CONFIG.get('bert', {})
            cache_dir = bert_config.get('cache_dir')
        
        if not cache_dir:
            raise CommandError('未指定模型缓存目录，请在 settings.py 中配置或传入 --cache_dir 参数')
        
        # 创建缓存目录
        os.makedirs(cache_dir, exist_ok=True)
        
        self.stdout.write(f'开始下载模型：{model_name}')
        self.stdout.write(f'缓存目录：{cache_dir}')
        self.stdout.write('-' * 60)
        
        try:
            # 下载 tokenizer
            self.stdout.write('[1/2] 下载 Tokenizer...')
            tokenizer = BertTokenizer.from_pretrained(
                model_name,
                cache_dir=cache_dir,
                force_download=False,  # 如果已存在则不重新下载
                resume_download=True,   # 支持断点续传
            )
            self.stdout.write(self.style.SUCCESS('✓ Tokenizer 下载完成'))
            
            # 下载模型
            self.stdout.write('[2/2] 下载 BERT模型...')
            model = BertModel.from_pretrained(
                model_name,
                cache_dir=cache_dir,
                force_download=False,
                resume_download=True,
            )
            self.stdout.write(self.style.SUCCESS('✓ BERT模型下载完成'))
            
            # 验证下载
            self.stdout.write('\n验证模型文件...')
            required_files = [
                'config.json',
                'pytorch_model.bin',
                'vocab.txt',
                'tokenizer_config.json',
                'special_tokens_map.json'
            ]
            
            missing_files = []
            for file in required_files:
                file_path = os.path.join(cache_dir, file)
                if os.path.exists(file_path):
                    file_size = os.path.getsize(file_path) / (1024 * 1024)  # MB
                    self.stdout.write(f'  ✓ {file} ({file_size:.2f} MB)')
                else:
                    missing_files.append(file)
                    self.stdout.write(f'  ✗ {file} (缺失)', ending='')
                    self.stdout.write(self.style.WARNING(' - 可能位于子目录中'))
            
            if missing_files and all('tokenizer' in f or 'special' in f for f in missing_files):
                # tokenizer 文件可能在子目录中
                self.stdout.write('\n注意：部分 tokenizer 文件可能位于子目录中，这是正常的')
            
            # 计算总大小
            total_size = 0
            for root, dirs, files in os.walk(cache_dir):
                for file in files:
                    total_size += os.path.getsize(os.path.join(root, file))
            
            self.stdout.write('\n' + '=' * 60)
            self.stdout.write(self.style.SUCCESS(f'✓ 模型下载完成！'))
            self.stdout.write(f'总占用空间：{total_size / (1024 * 1024):.2f} MB')
            self.stdout.write(f'存储位置：{cache_dir}')
            self.stdout.write('=' * 60)
            
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'\n❌ 下载失败：{str(e)}'))
            self.stdout.write(self.style.WARNING('\n建议:'))
            self.stdout.write(self.style.WARNING('  1. 检查网络连接'))
            self.stdout.write(self.style.WARNING('  2. 使用镜像源：export HF_ENDPOINT=https://hf-mirror.com'))
            self.stdout.write(self.style.WARNING('  3. 手动下载后放到指定目录'))
            raise CommandError(f'模型下载失败：{e}')