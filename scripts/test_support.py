"""Shared by the tests: import a script that has no .py suffix. Running this file checks nothing."""

import importlib.machinery
import importlib.util
import sys
from pathlib import Path


def load(name: str, filename: str):
    path = str(Path(__file__).with_name(filename))
    loader = importlib.machinery.SourceFileLoader(name, path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    return module
