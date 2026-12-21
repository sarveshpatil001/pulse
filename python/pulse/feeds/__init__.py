from .base import Feed, FeedEvent
from .demo import DemoFeed

__all__ = ["Feed", "FeedEvent", "DemoFeed", "create_feeds"]


def create_feeds(settings):
    """Build the feed objects for every symbol in settings.

    Returns (feeds, notes) where notes maps symbol -> reason when the
    requested live feed is not available and demo data is used instead.
    """
    from .delta import DeltaFeed
    from .mt5 import MT5Feed

    notes: dict[str, str] = {}
    demo_symbols = []
    delta_symbols = []
    mt5_symbols = []

    for cfg in settings.symbols.values():
        if cfg.feed == "delta":
            delta_symbols.append(cfg)
        elif cfg.feed == "mt5":
            mt5_symbols.append(cfg)
        else:
            demo_symbols.append(cfg)

    feeds = []
    if mt5_symbols:
        try:
            feeds.append(MT5Feed(mt5_symbols))
        except RuntimeError as exc:
            for cfg in mt5_symbols:
                notes[cfg.symbol] = f"MT5 not available ({exc}). Using demo data."
                demo_symbols.append(cfg)
    if delta_symbols:
        feeds.append(DeltaFeed(delta_symbols, settings))
    if demo_symbols:
        feeds.append(DemoFeed(demo_symbols, speed=settings.demo_speed))
    return feeds, notes
