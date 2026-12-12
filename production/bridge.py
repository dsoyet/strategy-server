"""ScriptTrader entry. Trusted scripts receive only the approved read interface."""


def run(engine):
    from program import run as strategy

    strategy(engine.observer)
