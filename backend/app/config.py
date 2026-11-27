"""Application settings, read from the repository-root .env file and the environment."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    # infrastructure
    database_url: str = "postgresql+psycopg://hyperspeed:hyperspeed@127.0.0.1:5433/hyperspeed"
    redis_url: str = "redis://127.0.0.1:6379/0"
    run_id: str = "live"
    process_name: str = "unknown"

    # demo auth
    jwt_secret: str = "dev-only-secret-change-me-0123456789abcdef"
    token_ttl_seconds: int = 900
    dev_controls: bool = False

    # city zone
    city_name: str = "Bengaluru"
    city_center_lat: float = 12.9716
    city_center_lng: float = 77.5946
    city_radius_km: float = 4.0
    timezone: str = "Asia/Kolkata"
    seed: int = 42

    # dispatch
    offer_timeout_seconds: int = 120
    max_orders_per_trip: int = 1

    # safety guard (assumed project limits, not verified legal limits)
    max_planning_speed_kmh: float = 30.0
    max_continuous_work_minutes: int = 240
    required_break_minutes: int = 30
    max_shift_minutes: int = 540
    caution_factor: float = 1.25

    # road routing (Step 2). live = OSRM with matrix/cache fallback; benchmark = matrices only, no network
    routing_mode: str = "live"
    osrm_dry_port: int = 5101
    osrm_rain_port: int = 5102
    osrm_host: str = "127.0.0.1"
    osrm_http_timeout_s: float = 2.0
    osrm_max_table_size: int = 250
    map_dir: str = str(REPO_ROOT / "map")
    data_dir: str = str(REPO_ROOT / "data")

    # travel conditions: ASSUMED values (routing preview, not full Rain Mode)
    travel_tod_windows: str = "08:00-11:00=1.3,17:00-21:00=1.4"
    travel_light_multiplier: float = 1.2
    travel_heavy_multiplier: float = 1.2
    travel_heavy_extra_handover_s: float = 60.0
    max_planning_speed_rain_kmh: float = 20.0

    # fake straight-line routing (unit tests only) and circuit breaker
    routing_detour_factor: float = 1.3
    routing_speed_kmh: float = 20.0
    routing_timeout_ms: int = 300
    routing_slow_ms: int = 1000
    breaker_window: int = 20
    breaker_min_calls: int = 10
    breaker_failure_rate: float = 0.5
    breaker_open_seconds: float = 10.0
    breaker_half_open_trials: int = 3

    # ETA
    eta_pick_minutes: float = 3.0
    eta_handover_minutes: float = 1.0
    eta_assumed_rider_arrival_minutes: float = 3.0

    # reliability
    max_deliveries: int = 5
    claim_idle_ms: int = 15_000
    stall_check_seconds: int = 30
    heartbeat_seconds: float = 5.0
    heartbeat_stale_seconds: float = 20.0
    stream_maxlen: int = 100_000

    # logging
    log_format: str = "console"
    log_level: str = "INFO"

    # test-only fault injection: name of a consumer group that should crash
    # (os._exit) after committing but before XACK. Never set this in .env.
    hs_fault_crash_after_commit: str = Field(default="", alias="HS_FAULT_CRASH_AFTER_COMMIT")


def osrm_urls(s: "Settings") -> dict[str, str]:
    return {"dry": f"http://{s.osrm_host}:{s.osrm_dry_port}", "rain": f"http://{s.osrm_host}:{s.osrm_rain_port}"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
