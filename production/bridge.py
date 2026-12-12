"""ScriptTrader entry. Trusted scripts receive the observer interface for this run."""


def run(engine):
    from program import run as strategy

    strategy(engine.observer)
