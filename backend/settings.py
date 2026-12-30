import os
import re

import yaml
from loguru import logger
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings

from utils.env import load_project_env

# 提前加载项目根目录下的 .env（统一本地与服务器），确保配置项可被环境变量覆盖
load_project_env()

# 各 section 的环境变量前缀与已知字段。
# known_fields 用于纯 .env 模式（数据库无配置）：即使 section_dict 为空，
# 也能按已知字段从环境变量发现配置。
_SECTION_META: dict[str, tuple] = {
    'openai_config':      ('OPENAI',       ['base_url', 'api_key', 'model']),
    'transcription':      ('TRANSCRIPTION', ['base_url', 'api_key', 'model']),
    'hugging_face_config': ('HUGGINGFACE', ['token']),
    'minio_config':       ('',             ['MINIO_ENDPOINT', 'MINIO_ACCESS_KEY', 'MINIO_SECRET_KEY']),
    'dashscope':          ('DASHSCOPE',    ['api_key', 'workspace_id', 'base_url']),
    'rerank':             ('RERANK',       ['model', 'base_url', 'api_key']),
    'chat_model':         ('CHAT_MODEL',    ['model', 'base_url', 'api_key']),
    'llm':                ('LLM',           ['model', 'base_url', 'api_key']),
    'decision_model':     ('DECISION_MODEL', ['model', 'base_url', 'api_key']),
    'embeddings':         ('EMBEDDINGS',    ['model', 'base_url', 'api_key']),
}


class Settings(BaseSettings):
    database_url: str | None = None
    redis_url: str | dict | None = None
    celery_redis_url: str | dict | None = None
    # Browsers need a public STUN server even when TURN relay is disabled.  The
    # production environment overrides this with the co-located coturn URL.
    webrtc_stun_urls: str = "stun:stun.l.google.com:19302"
    webrtc_turn_urls: str | None = None
    coturn_shared_secret: SecretStr | None = None
    coturn_shared_secret_file: str | None = None
    webrtc_require_turn: bool = False
    meeting_chunk_character_limit: int = Field(default=100_000, ge=1_000)
    meeting_chunk_overlap_segments: int = Field(default=1, ge=0, le=20)
    coturn_credential_ttl_seconds: int = Field(default=3600, ge=60, le=86_400)
    # 实时语音识别（DashScope 实时 ASR）
    realtime_asr_model: str = "qwen-audio-3.1-asr-flash-streaming"
    realtime_asr_vad_model: str = "far_field_meeting_16k"
    realtime_asr_max_sentence_silence: int = Field(default=800, ge=200, le=6000)

    @staticmethod
    def get_all_config():
        from core.cache.redis import redis_client
        from core.database.models.config import ConfigDao
        redis_key = 'config:initdb_config'
        cache = redis_client.get(redis_key)
        if cache:
            return yaml.safe_load(cache)
        else:

            initdb_config = ConfigDao.get_init_db_config()
            if initdb_config:
                redis_client.set(redis_key, initdb_config.value, 100)
                return yaml.safe_load(initdb_config.value)
            else:
                raise ConfigNotFoundError('initdb_config not found, please check your system config')

    @staticmethod
    def _merge_env(section_dict: dict, env_prefix: str, known_fields: list | None = None) -> dict:
        """
        用环境变量覆盖 section 配置项，实现「.env 优先、数据库兜底」。

        规则：对每个字段 field，检查环境变量
          - env_prefix 非空：{ENV_PREFIX}_{FIELD}（均大写），如 OPENAI_API_KEY 覆盖 openai_config.api_key
          - env_prefix 为空：直接以字段名（大写）作为环境变量名，适用于字段本身已是 env 风格的 section（如 minio_config）

        字段来源 = section_dict 的 keys ∪ known_fields，确保纯 .env 模式
        （section_dict 为空）时也能按已知字段从环境变量发现配置。
        仅当环境变量存在且非空时覆盖，否则保留数据库原值。
        """
        if not section_dict and not known_fields:
            return {}
        result = dict(section_dict) if section_dict else {}
        fields = set(result.keys())
        if known_fields:
            fields = fields.union(known_fields)
        for field in fields:
            env_name = f"{env_prefix}_{field}".upper() if env_prefix else str(field).upper()
            env_val = os.getenv(env_name)
            if env_val is not None and env_val != "":
                result[field] = env_val
        return result

    def _get_section(self, section_name: str) -> dict:
        """
        取某个 section 的配置字典。
        数据库无配置（ConfigNotFoundError）时返回空字典，此时可完全由 .env 接管。
        """
        try:
            return self.get_all_config().get(section_name, {}) or {}
        except ConfigNotFoundError:
            logger.debug(f"config 表无配置，{section_name} 完全使用环境变量")
            return {}

    def get_openai_config(self):
        prefix, fields = _SECTION_META['openai_config']
        return self._merge_env(self._get_section('openai_config'), prefix, fields)

    def get_transcription_config(self):
        prefix, fields = _SECTION_META['transcription']
        return self._merge_env(self._get_section('transcription'), prefix, fields)

    def get_hugging_face_config(self):
        prefix, fields = _SECTION_META['hugging_face_config']
        return self._merge_env(self._get_section('hugging_face_config'), prefix, fields)

    def get_minio_config(self):
        prefix, fields = _SECTION_META['minio_config']
        return self._merge_env(self._get_section('minio_config'), prefix, fields)

    def get_dashscope_config(self):
        prefix, fields = _SECTION_META['dashscope']
        return self._merge_env(self._get_section('dashscope'), prefix, fields)

    def get_rerank_config(self):
        prefix, fields = _SECTION_META['rerank']
        return self._merge_env(self._get_section('rerank'), prefix, fields)

    def get_chat_model_config(self):
        prefix, fields = _SECTION_META['chat_model']
        return self._merge_env(self._get_section('chat_model'), prefix, fields)

    def get_llm_config(self):
        """纪要与对话统一模型（llm 节），逐字段回退 chat_model 节。"""
        prefix, fields = _SECTION_META['llm']
        llm = self._merge_env(self._get_section('llm'), prefix, fields)
        chat = self.get_chat_model_config()
        return {field: llm.get(field) or chat.get(field) for field in fields}

    def get_decision_model_config(self):
        """
        百炼决策模型（decision_model 节），意图路由专用。
        model 缺省 "decision-model"；base_url/api_key 逐字段回退 dashscope 节。
        dashscope.base_url 为原生 .../api/v1 端点时转换为同 host 的
        /compatible-mode/v1（OpenAI 兼容端点）；无法推导时要求显式配置。
        """
        prefix, fields = _SECTION_META['decision_model']
        decision = self._merge_env(self._get_section('decision_model'), prefix, fields)
        dashscope = self.get_dashscope_config()
        result = {field: decision.get(field) or dashscope.get(field) for field in fields}
        result['model'] = result.get('model') or 'decision-model'
        base_url = (result.get('base_url') or '').rstrip('/')
        # 兼容把完整端点（.../compatible-mode/v1/systemone）写进配置的情况：统一归一为基地址
        if base_url.endswith('/systemone'):
            base_url = base_url[:-len('/systemone')].rstrip('/')
        if base_url.endswith('/compatible-mode/v1'):
            result['base_url'] = base_url
        elif base_url.endswith('/api/v1'):
            # https://{ws}.cn-beijing.maas.aliyuncs.com/api/v1 → https://{ws}.../compatible-mode/v1
            result['base_url'] = base_url[:-len('/api/v1')] + '/compatible-mode/v1'
        elif not base_url:
            raise ConfigNotFoundError(
                'decision_model.base_url 未配置且无法从 dashscope.base_url 推导，请显式配置 DECISION_MODEL_BASE_URL')
        else:
            raise ConfigNotFoundError(
                f'decision_model.base_url 无法推导 OpenAI 兼容端点（{base_url}），请显式配置以 /compatible-mode/v1 结尾的地址')
        return result

    def get_embeddings_config(self):
        prefix, fields = _SECTION_META['embeddings']
        return self._merge_env(self._get_section('embeddings'), prefix, fields)


class ConfigNotFoundError(Exception):
    pass


def _substitute_env_vars(value):
    """递归替换字符串中的 ${VAR_NAME} 或 ${VAR_NAME:-default} 为环境变量值。"""
    if isinstance(value, str):
        def _replacer(m):
            var_name = m.group(1)
            default = m.group(2)
            return os.getenv(var_name, default)
        return re.sub(r'\$\{(\w+)(?::-([^}]*))?\}', _replacer, value)
    elif isinstance(value, dict):
        return {k: _substitute_env_vars(v) for k, v in value.items()}
    elif isinstance(value, list):
        return [_substitute_env_vars(v) for v in value]
    return value


def load_settings_from_yaml(file_path: str) -> Settings:
    # Get current path
    current_path = os.path.dirname(os.path.abspath(__file__))
    # Check if a string is a valid path or a file name
    if '/' not in file_path:
        file_path = os.path.join(current_path, file_path)

    with open(file_path, 'r', encoding='utf-8') as f:
        raw = f.read()

    # 替换 ${ENV_VAR} 语法为实际环境变量值
    raw = re.sub(r'\$\{(\w+)(?::-([^}]*))?\}', lambda m: os.getenv(m.group(1), m.group(2) or ''), raw)

    settings_dict = yaml.safe_load(raw)

    # 本地开发模式：自动将 Docker 服务名换回 127.0.0.1
    if os.getenv('LOCAL_DEV', '').lower() in ('true', '1', 'yes'):
        for key in ('database_url', 'redis_url', 'celery_redis_url'):
            if key in settings_dict and isinstance(settings_dict[key], str):
                settings_dict[key] = settings_dict[key].replace('@mysql:', '@127.0.0.1:')
                settings_dict[key] = settings_dict[key].replace('@redis:', '@127.0.0.1:')
                settings_dict[key] = settings_dict[key].replace('redis://redis:', 'redis://127.0.0.1:')

    for key in settings_dict:
        if key not in Settings.__fields__.keys():
            raise KeyError(f'Key {key} not found in settings')
        logger.debug(f'Loading {len(settings_dict[key])} {key} from {file_path}')

    return Settings(**settings_dict)


config_file = os.getenv('config', 'config.yaml')
settings = load_settings_from_yaml(config_file)

