"""Managed shared foundation for compatibility adapters in the mounted modules."""
_service = None
_standalone = None


def configure(service):
    global _service
    _service = service


def active():
    if _service is not None and not _service.closed and _service.config.mode == "unified":
        return _service
    return None


def configured():
    """CLI adapters in unified mode also read the canonical connection, never JSON."""
    service = active()
    if service:
        return service
    from .config import FoundationConfig
    config = FoundationConfig.from_env()
    if config.mode != 'unified':
        return None
    global _standalone
    if _standalone is None or _standalone.config != config or _standalone.closed:
        if _standalone is not None:
            _standalone.close()
        from .service import FoundationService
        import atexit
        _standalone = FoundationService(config, config.sync_client())
        atexit.register(_standalone.close)
    return _standalone
