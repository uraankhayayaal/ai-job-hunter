"""Конфигурация бэкенда из переменных окружения (pydantic-settings).

Fail-fast: при старте нет обязательной переменной → понятная ошибка.
Единственный источник переменных — .env.example (документация).
"""
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class TokenPackage(BaseModel):
    """Пакет токенов LLM (топ-ап): id, объём токенов, цена в рублях."""

    id: str
    tokens: int
    price_rub: int


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False,
    )

    # --- окружение
    env: Literal["dev", "test", "prod"] = "dev"
    tz: str = "Europe/Moscow"
    log_level: str = "INFO"

    # --- API
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    # --- Postgres
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "jobhunter"
    postgres_password: str = Field(default="jobhunter")
    postgres_db: str = "jobhunter"

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    # --- Redis
    redis_host: str = "localhost"
    redis_port: int = 6379

    @property
    def redis_url(self) -> str:
        return f"redis://{self.redis_host}:{self.redis_port}/0"

    # --- Выполнение джобов (этап 9, инкремент 9): process — in-process раннер
    # (джобы исполняются в процессах API, по умолчанию: self-host/dev);
    # celery — джобы исполняет Celery-воркер (очередь Redis, горизонтальное
    # масштабирование; SSE — pub/sub + фолбэк в опрос БД).
    runner_mode: Literal["process", "celery"] = "process"

    # --- секреты (обязательные в prod; генерация — infra/scripts/gen_secrets.py)
    jwt_secret: str = Field(default="dev-only-secret-change-me")
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 30
    refresh_token_ttl_days: int = 30
    fernet_key: str = Field(default="")

    # --- Правовое (152-ФЗ): версия ToS, с которой фиксируется согласие на
    # обработку ПДн при регистрации (users.consent_tos_version). Совпадает с
    # датой «Обновлено» на странице /tos.
    tos_version: str = "2026-12-25"

    # --- Восстановление пароля (этап 5): TTL токена (минуты) и базовый URL
    # фронтенда для ссылки в письме ({frontend_base_url}/reset-password?token=…).
    # Письма уходят тем же SMTP, что и алерты (ALERTS_SMTP_*).
    password_reset_ttl_minutes: int = 60
    frontend_base_url: str = "http://localhost:3000"

    # --- браузер (CDP)
    browser_cdp_url: str = "http://127.0.0.1:9222"
    # Пул браузеров на пользователя (этап 4): изолированные Playwright-контексты
    # на одном CDP-браузере + персистентный storage_state на диске. По умолчанию
    # выключен, пока не готовы flow «подключить hh.ru» и noVNC (этап 4, tasks 2–3):
    # per-user контексты без сессии hh.ru мутировать не могут.
    browser_pool_enabled: bool = False
    browser_state_dir: str = "~/.hh-saas/browser-state"
    browser_pool_max_active: int = 16
    browser_pool_idle_timeout_minutes: int = 60

    # --- noVNC-sidecar на пользователя (этап 4): control service в browser-контейнере
    # (host-сеть, 127.0.0.1). Юзер логинится в hh.ru / решает капчу через noVNC;
    # состояние экспортируется в пул (BrowserPool.store_state).
    browser_sidecar_control_url: str = "http://127.0.0.1:9230"
    browser_sidecar_control_token: str = ""

    # --- LLM (BYO + дефолтная модель платформы): per-user настройки в таблице
    # user_llm (шифруются Fernet). Приоритет: BYO-ключ пользователя > дефолтная
    # модель платформы (ключ из env). Без доступной модели цикл идёт в
    # детерминированном режиме. Дневной лимит токенов на пользователя
    # (0 = без лимита) действует для обоих источников; при превышении цикл
    # деградирует в детерминированный режим.
    llm_daily_token_limit: int = 0

    # --- Дефолтная модель платформы (этап 9, инкремент 2): платформа держит
    # собственный ключ (из env), токены списываются с баланса пользователя
    # (token_balance). Пустой PLATFORM_LLM_API_KEY = модель платформы недоступна.
    platform_llm_provider: str = "openai"
    platform_llm_base_url: str = ""
    platform_llm_model: str = ""
    platform_llm_api_key: str = ""
    # Разовые начисления токенов (решение по ценообразованию, product_plan.md §5.6):
    # trial — при регистрации, pro — при активации Pro.
    trial_token_grant: int = 100_000
    pro_token_grant: int = 1_000_000

    # --- Биллинг (этап 9): тарифы trial/pro + платёжный шлюз ЮKassa.
    # Цена Pro — решение по ценообразованию (product_plan.md §5.6);
    # лимиты тарифов (1/10 резюме, 1 день) — в core/billing.py, не здесь.
    # billing_enabled=false — режим self-host (open-core): платёжный шлюз не
    # используется, тарифные лимиты не применяются (владелец системы безлимитен),
    # подписка отображается как «Self-host». SaaS (дефолт) — true.
    billing_enabled: bool = True
    pro_price_rub: int = 990
    yookassa_shop_id: str = ""
    yookassa_secret_key: str = ""
    yookassa_base_url: str = "https://api.yookassa.ru/v3"
    # URL возврата после оплаты (страница «Тариф и оплата» в ЛК).
    billing_return_url: str = "http://localhost:3000/lk/billing"
    # Пакеты токенов LLM (топ-апы, этап 9 инкремент 3): цены — решение по
    # ценообразованию (product_plan.md §5.6). Переопределение из env — JSON-массив
    # [{"id": "...", "tokens": N, "price_rub": M}, ...] (TOKEN_PACKAGES).
    token_packages: list[TokenPackage] = Field(
        default_factory=lambda: [
            TokenPackage(id="100k", tokens=100_000, price_rub=290),
            TokenPackage(id="500k", tokens=500_000, price_rub=990),
            TokenPackage(id="2m", tokens=2_000_000, price_rub=3_490),
        ]
    )

    # --- Мониторинг и алерты (этап 9, секция 3): события пишутся в
    # system_events (core/metrics.py); алерты — при превышении порога за окно
    # (с кулдауном на повтор). alerts_enabled=false (дефолт) — только сбор
    # метрик, без отправки. Каналы: Telegram (бот) и/или email (SMTP).
    alerts_enabled: bool = False
    alert_window_minutes: int = 60
    alert_cooldown_minutes: int = 30
    alert_captcha_threshold: int = 3
    alert_source_error_threshold: int = 5
    # Сессия hh.ru истекла (уведомление в ЛК, этап 4): алерт при N+ событиях
    # relogin_required за окно. Порог 1 — любое истечение сессии алертится.
    alert_relogin_threshold: int = 1
    # Давление по RAM пула браузеров (этап 4/9): алерт, когда занятая память
    # превышает этот процент (gauge, не счётчик событий). 0 = выключено.
    alert_ram_percent: int = 85
    # Telegram-бот (ALERTS_TELEGRAM_BOT_TOKEN + ALERTS_TELEGRAM_CHAT_ID).
    alerts_telegram_bot_token: str = ""
    alerts_telegram_chat_id: str = ""
    # Email (SMTP): хост/порт/логин/пароль + отправитель/получатель.
    alerts_smtp_host: str = ""
    alerts_smtp_port: int = 587
    alerts_smtp_user: str = ""
    alerts_smtp_password: str = ""
    alerts_smtp_from: str = ""
    alerts_smtp_to: str = ""

    @model_validator(mode="after")
    def _check_secrets(self) -> "Settings":
        if self.env == "prod":
            if self.jwt_secret in ("", "dev-only-secret-change-me"):
                raise ValueError(
                    "JWT_SECRET не задан: сгенерируйте секреты "
                    "(infra/scripts/gen_secrets.py) и экспортируйте JWT_SECRET"
                )
            if not self.fernet_key:
                raise ValueError(
                    "FERNET_KEY не задан: сгенерируйте секреты "
                    "(infra/scripts/gen_secrets.py)"
                )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
