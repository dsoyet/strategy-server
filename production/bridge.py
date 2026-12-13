"""ScriptTrader reloads this module. Execute the actual strategy exactly once."""
import runpy


def run(engine):
    runpy.run_path(str(engine.program_path))["run"](engine)
