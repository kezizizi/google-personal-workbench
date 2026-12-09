"""Patch a name in every module carved out of the former single-file server.py.

Before the split every handler and helper read its globals from `server`, so one
`patch.object(server, name, ...)` reached all of them. The code now lives in
domain and route modules that each bind the same name; these helpers patch each
binding so the patch reaches exactly the code it reached before.
"""

import importlib
from contextlib import ExitStack, contextmanager
from unittest.mock import DEFAULT, MagicMock, patch

from config import SERVER_MODULES

SPLIT_MODULES = (*SERVER_MODULES, "store")


def split_modules():
    return [importlib.import_module(name) for name in SPLIT_MODULES]


def bindings(name):
    """Return the split modules that bind `name`; they must all bind the same object."""
    found = [module for module in split_modules() if name in vars(module)]
    if not found:
        raise AttributeError(f"no split server module binds {name!r}")
    first = vars(found[0])[name]
    stray = [module.__name__ for module in found if vars(module)[name] is not first]
    if stray:
        raise AssertionError(f"{name!r} is bound to different objects in {stray}")
    return found


class _SplitPatch:
    def __init__(self, name, new=DEFAULT, **kwargs):
        self.name, self.new, self.kwargs = name, new, kwargs
        self._stack = None

    def start(self):
        new = MagicMock(**self.kwargs) if self.new is DEFAULT else self.new
        self._stack = ExitStack()
        for module in bindings(self.name):
            self._stack.enter_context(patch.object(module, self.name, new))
        return new

    def stop(self):
        stack, self._stack = self._stack, None
        if stack is not None:
            stack.close()

    __enter__ = start

    def __exit__(self, *exc_info):
        self.stop()
        return False


def patch_server(name, new=DEFAULT, **kwargs):
    """Drop-in for the former `patch.object(server, name, new, **kwargs)`."""
    return _SplitPatch(name, new, **kwargs)


class _SplitPatchMultiple:
    def __init__(self, values):
        self.values = values
        self._stack = None

    def start(self):
        self._stack = ExitStack()
        for name, value in self.values.items():
            self._stack.enter_context(patch_server(name, value))
        return self.values

    def stop(self):
        stack, self._stack = self._stack, None
        if stack is not None:
            stack.close()

    __enter__ = start

    def __exit__(self, *exc_info):
        self.stop()
        return False


def patch_server_multiple(**values):
    """Drop-in for the former `patch.multiple(server, **values)` with explicit values."""
    return _SplitPatchMultiple(values)


def server_attr(name):
    """The (possibly patched) value the split server code sees for `name`."""
    return vars(bindings(name)[0])[name]


@contextmanager
def patch_google_sync(name, new=DEFAULT, **kwargs):
    """Patch the same test double into each Google sync module that binds it."""
    import google_sync
    import google_drive_cards
    import google_drive_transfer
    import google_source_write

    modules = [module for module in (google_sync, google_drive_cards, google_drive_transfer, google_source_write)
               if name in vars(module)]
    if not modules:
        raise AttributeError(name)
    with ExitStack() as stack:
        value = stack.enter_context(patch.object(modules[0], name, new, **kwargs))
        if new is not DEFAULT:
            value = new
        for module in modules[1:]:
            stack.enter_context(patch.object(module, name, value))
        yield value


@contextmanager
def patch_google_sync_multiple(**values):

    with ExitStack() as stack:
        for name, value in values.items():
            stack.enter_context(patch_google_sync(name, value))
        yield
