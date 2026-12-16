"""GEPA config integration with Hermes config system.

Reads the `gepa` section from the active Hermes config to determine whether
GEPA-based optimizations are enabled.
"""


def is_gepa_enabled() -> bool:
    """Check whether GEPA optimization is enabled in hermes config.
    
    Reads `gepa.enabled` from config.yaml. Defaults to True if not set.
    """
    try:
        from hermes_cli.config import load_config
        cfg = load_config()
        gepa_cfg = cfg.get("gepa", {})
        if isinstance(gepa_cfg, dict):
            return gepa_cfg.get("enabled", True)
        return True
    except Exception:
        # If config can't be loaded, default to enabled
        return True


def require_gepa_enabled():
    """Raise if GEPA is disabled in config. Use as a guard in optimization entry points."""
    if not is_gepa_enabled():
        from hermes_constants import display_hermes_home

        raise RuntimeError(
            "GEPA optimization is disabled. Set gepa.enabled: true in "
            f"{display_hermes_home()}/config.yaml to enable."
        )
