"""Gramlot login bootstrap after Kajenn has dispatched the request to a worker."""
import httpx
import pytest
from kajenn import AsgiConfigBuilder, AsgiServer
from kajenn.config.transport import dump_configuration, load_configuration
from kajenn.remote.parent import RemoteParent
from gramlot_py_server.kajenn import Application


@pytest.mark.asyncio
@pytest.mark.parametrize("settings", [None, {"dialogUrl": "/accounts/ui/login", "logoutUrl": "/accounts/logout"}])
async def test_worker_bootstrap(tmp_path, settings):
    (tmp_path / "hello.py").write_text("from gramlot import Page as Base\nclass Page(Base):\n    def main(self, root): root.h1('Hello')\n")

    class Recipe(AsgiConfigBuilder):
        def main(self, root):
            root.configuration().applications().application(
                code="a2", mount="a2", pages=str(tmp_path), app_class=Application,
                spawner="subprocess").request(body="raw")

    payload = dump_configuration(AsgiServer(config=Recipe).config, "a2", login_settings=settings)
    parent = RemoteParent(load_configuration(payload), "a2", None)
    app = parent.application
    await app.on_startup()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, root_path="/a2"),
                                     base_url="http://test") as client:
            response = await client.get("/hello")
            assert response.status_code == 200
            assert app.login_settings == settings
            assert ("serverAdapter" in response.text) == (settings is not None)
            module = await client.get("/gramlot/kajenn-login.js")
            assert module.status_code == (200 if settings else 404)
            if settings:
                assert all(url in module.text for url in settings.values())
    finally:
        await app.on_shutdown()
