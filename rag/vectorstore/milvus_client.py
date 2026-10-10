"""
Milvus 向量库客户端封装（M2-5，Milvus Lite 嵌入式起步）。

设计要点：
- 仅存 向量 + 标量字段（filter/display 组）；【text 全文不入库】，检索命中后经
  admission_data_id 回查语料/DB（text 回查属 M2-10 检索接口层职责）。
- Lite/Standalone/Distributed 同一套 MilvusClient API —— 迁 Standalone 只改
  settings.VECTOR_DB_CONFIG['URI']（或 env MILVUS_URI），本类与业务代码零改动。
- 所有对外方法返回普通 Python 结构（dict/list）；失败一律抛异常，不静默。
"""
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

# 标量落库字段（M2-3 契约分组）：varchar 缺失统一落 ""（不得落 None）
_VARCHAR_FIELDS = {
    'exam_type': 8,
    'candidate_type': 8,
    'target_region': 100,
    'admission_major_code': 16,
    'university_name': 200,
    'major_name': 100,
    'major_direction': 100,
    'candidate_type_display': 50,
    'project_name': 200,
}
_INT_FIELDS = ('admission_year',)
SCALAR_FIELDS = tuple(_VARCHAR_FIELDS) + _INT_FIELDS


class VectorStoreError(RuntimeError):
    pass


class MilvusVectorStore:
    def __init__(self, uri=None, collection=None):
        from pymilvus import MilvusClient, DataType   # 延迟导入：未装依赖时不影响 Django 启动
        self._DataType = DataType
        cfg = settings.VECTOR_DB_CONFIG
        self.uri = uri or cfg['URI']
        self.collection = collection or cfg['COLLECTION']
        self.dim = cfg['DIM']
        self.metric = cfg['METRIC']
        self.index_pref = cfg.get('INDEX_TYPE', 'HNSW')
        self.pk_field = cfg.get('ID_FIELD', 'admission_data_id')
        self._loaded = False  # 进程内 load 状态缓存（D1 修复：load 惰性且幂等）
        try:
            self._client = MilvusClient(uri=self.uri)
        except Exception as e:
            raise VectorStoreError(f'连接 Milvus 失败 uri={self.uri}: {e}') from e
        self.index_used = None

    # ---------- schema / 生命周期 ----------

    def _ensure_loaded(self):
        """D1 修复：对外读方法入口保证集合就绪（幂等；新进程冷启动自动 load）。"""
        if not self._client.has_collection(self.collection):
            raise VectorStoreError(
                f'集合 {self.collection} 不存在，请先运行 build_vector_index 建库')
        if self._loaded:
            return
        try:
            state = self._client.get_load_state(self.collection)
        except Exception as e:
            logger.warning('get_load_state 查询失败，按未加载处理: %s', e)
            state = None
        st = state.get('state') if isinstance(state, dict) else state
        if 'Loaded' in str(st) and 'NotLoad' not in str(st):
            self._loaded = True
            return
        try:
            self._client.load_collection(self.collection)
        except Exception as e:
            raise VectorStoreError(f'load_collection 失败: {e}') from e
        self._loaded = True

    def ensure_collection(self):
        DT = self._DataType
        if self._client.has_collection(self.collection):
            self._ensure_loaded()
            try:  # M2-5-OC-1：既有集合上回填实际索引名（仅展示用途；失败不影响功能）
                desc = self._client.describe_index(self.collection, 'vector')
                self.index_used = desc.get('index_type') or self.index_used
            except Exception as e:
                logger.warning('describe_index 获取索引类型失败（不影响功能）: %s', e)
            return False
        schema = self._client.create_schema(auto_id=False, enable_dynamic_field=False)
        schema.add_field(self.pk_field, DataType := DT.INT64, is_primary=True)
        schema.add_field('vector', DT.FLOAT_VECTOR, dim=self.dim)
        for f, maxlen in _VARCHAR_FIELDS.items():
            schema.add_field(f, DT.VARCHAR, max_length=maxlen)
        for f in _INT_FIELDS:
            schema.add_field(f, DT.INT64)

        ip = self._client.prepare_index_params()
        base = {'field_name': 'vector', 'metric_type': self.metric}
        if self.index_pref == 'HNSW':
            try:
                ip.add_index(**base, index_type='HNSW', params={'M': 16, 'efConstruction': 100})
                self._client.create_collection(collection_name=self.collection,
                                               schema=schema, index_params=ip)
                self.index_used = 'HNSW'
            except Exception as e:
                logger.warning('HNSW 建索引失败，回退 FLAT：%s', e)
                self._client.drop_collection(self.collection)
                ip = self._client.prepare_index_params()
                ip.add_index(**base, index_type='FLAT')
                self._client.create_collection(collection_name=self.collection,
                                               schema=schema, index_params=ip)
                self.index_used = 'FLAT'
        else:
            ip.add_index(**base, index_type='FLAT')
            self._client.create_collection(collection_name=self.collection,
                                           schema=schema, index_params=ip)
            self.index_used = 'FLAT'
        self._client.load_collection(self.collection)
        self._loaded = True
        return True

    def drop_collection(self):
        if self._client.has_collection(self.collection):
            self._client.drop_collection(self.collection)
            return True
        return False

    def close(self):
        try:
            self._client.close()
        except Exception:
            pass

    # ---------- 数据 ----------

    @staticmethod
    def _norm_scalar(meta):
        row = {}
        for f, _ in _VARCHAR_FIELDS.items():
            v = meta.get(f)
            row[f] = str(v).strip() if v is not None and str(v).strip() != '' else ''
        for f in _INT_FIELDS:
            v = meta.get(f)
            row[f] = int(v) if isinstance(v, int) and not isinstance(v, bool) else 0
        return row

    def upsert(self, rows):
        """rows: [{'admission_data_id':int, 'vector': list[float], ...scalars}]，主键幂等。"""
        try:
            res = self._client.upsert(collection_name=self.collection, data=rows)
            return int(res.get('upsert_count', len(rows))) if isinstance(res, dict) else len(rows)
        except Exception as e:
            raise VectorStoreError(f'upsert 失败（batch={len(rows)}）: {e}') from e

    def count(self):
        try:
            return int(self._client.count(self.collection))
        except Exception:
            r = self._client.query(collection_name=self.collection, filter='',
                                   output_fields=['count(*)'])
            return int(r[0]['count(*)'])

    def query_by_id(self, admission_data_id):
        self._ensure_loaded()  # D1 守卫
        r = self._client.get(self.collection, ids=[int(admission_data_id)])
        if not r:
            return None
        item = dict(r[0]) if isinstance(r, list) else dict(r)
        return {k: (list(v) if isinstance(v, (list, tuple)) else v) for k, v in item.items()}

    def search(self, vector, top_k=10, filter_expr=None, output_fields=None):
        """向量检索（COSINE distance 即相似度，越大越相似）。供 M2-8/M2-10 复用。"""
        self._ensure_loaded()  # D1 守卫
        params = {'collection_name': self.collection, 'data': [list(vector)], 'limit': int(top_k)}
        if filter_expr:
            params['filter'] = filter_expr
        if output_fields:
            params['output_fields'] = list(output_fields)
        res = self._client.search(**params)
        out = []
        for hit in (res[0] if res else []):
            d = {'admission_data_id': hit.get('id') or hit.get(self.pk_field),
                 'score': float(hit.get('distance', 0.0))}
            if isinstance(hit.get('entity'), dict):
                d.update(hit['entity'])
            out.append(d)
        return out
