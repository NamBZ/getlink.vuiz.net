from pathlib import Path
from typing import Literal

from pydantic import Field, HttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from redis import Redis
from rq import Queue
from rq.serializers import JSONSerializer


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    api_key: SecretStr = Field(min_length=32)
    public_base_url: HttpUrl = HttpUrl("http://localhost:8080")
    redis_url: str = "redis://localhost:6379/0"
    data_dir: Path = Path("/data")
    x_accel: bool = False
    docs_enabled: bool = False
    extract_cache_ttl: int = Field(300, ge=0)
    extract_ttl: int = Field(1800, ge=30)
    extract_timeout: int = Field(45, ge=5)
    extract_concurrency: int = Field(3, ge=1)
    job_timeout: int = Field(1800, ge=30)
    job_max_retries: int = Field(2, ge=0, le=5)
    job_max_per_user: int = Field(3, ge=1)
    queue_limit: int = Field(100, ge=1)
    file_ttl: int = Field(3600, ge=1)
    cleanup_interval: int = Field(300, ge=1)
    max_file_size_mb: int = Field(1024, ge=1)
    min_free_space_mb: int = Field(512, ge=0)
    max_duration_seconds: int = Field(7200, ge=1)
    max_video_height: int = Field(2160, ge=1)
    ffmpeg_threads: int = Field(2, ge=1, le=16)
    mp4_video_mode: Literal["auto", "h264"] = "auto"

    @property
    def max_bytes(self):
        return self.max_file_size_mb * 1024 * 1024

    @property
    def downloads(self):
        return self.data_dir / "downloads"

    @property
    def temp(self):
        return self.data_dir / "temp"


cfg = Settings()
db = Redis.from_url(cfg.redis_url, socket_connect_timeout=3, socket_timeout=5)
queue = Queue("media", connection=db, serializer=JSONSerializer)
