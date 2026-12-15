"""Each adapter forwards reload to the server of a folder gallery."""
import importlib

import pytest


@pytest.mark.parametrize('engine', ['uvicorn', 'flask', 'fastapi', 'django', 'kajenn'])
def test_all_adapters_forward_reload(engine, tmp_path):
    module = importlib.import_module('gramlot_py_server.' + engine)
    # Construction only: the same existing core option is forwarded by every adapter.
    if engine == 'kajenn':
        app = module.Application(tmp_path, reload=True, mount='')
        assert app.gramlot_server.reload is True
    else:
        app = module.Application(tmp_path, reload=True) if engine == 'uvicorn' else module.Pages(tmp_path, reload=True)
        assert app.gramlot_server.reload is True
