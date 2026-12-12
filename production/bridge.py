"""ScriptTrader entry. Trusted scripts receive the observer interface for this run."""


def run(engine):
    if hasattr(engine.observer, "isolated_source"):
        from production.isolated import run as isolated

        return isolated(engine.observer, engine.observer.isolated_source)
    from program import run as strategy

    strategy(engine.observer)
