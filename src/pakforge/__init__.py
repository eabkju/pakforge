"""PakForge — install Linux software packages and register them in the app list."""

from .util import APP_ID, APP_NAME, APP_SUMMARY, APP_VERSION, APP_WEBSITE

__version__ = APP_VERSION

__all__ = ["APP_ID", "APP_NAME", "APP_SUMMARY", "APP_VERSION", "APP_WEBSITE", "__version__"]
