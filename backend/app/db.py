"""Supabase client (service-role key, backend only).

The sync Supabase client is not safe to share between threads, and FastAPI runs
normal `def` endpoints in a thread pool. So we keep one client per thread.
"""
import threading

from fastapi import HTTPException
from supabase import Client, ClientOptions, create_client

from app.config import get_settings

_local = threading.local()


def _client_for_this_thread() -> Client:
    client = getattr(_local, "client", None)
    if client is None:
        settings = get_settings()
        client = create_client(
            settings.supabase_url,
            settings.supabase_service_role_key,
            options=ClientOptions(auto_refresh_token=False, persist_session=False),
        )
        _local.client = client
    return client


class _Database:
    """Forwards .table() / .auth / .storage to the current thread's client."""

    def __getattr__(self, name: str):
        return getattr(_client_for_this_thread(), name)


def get_db():
    """FastAPI dependency. Tests replace this with an in-memory fake."""
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(503, "Backend is not configured: set SUPABASE_URL and "
                                 "SUPABASE_SERVICE_ROLE_KEY in backend/.env")
    return _Database()
