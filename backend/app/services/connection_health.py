import logging

from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import engine
from app.core.redis_client import redis_client

logger = logging.getLogger("sentinelai")


def check_database() -> bool:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        logger.exception("PostgreSQL connection check failed")
        return False


def check_redis() -> bool:
    try:
        return bool(redis_client.ping())
    except RedisError:
        logger.exception("Redis connection check failed")
        return False
