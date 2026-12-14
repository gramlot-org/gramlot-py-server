"""Through the actual Kajenn handler and the shared Gramlot DbPage."""
import re

import httpx
import pytest
from kajenn_support import running_kajenn
from kajenn import AsgiServer
from kajenn.config.templates import DefaultConfiguration
from kajenn_db.asqueel import AsqueelDbHandler

from selector_fixture import create_database
from gramlot_py_server.kajenn import Application
from rpc_checks import RPC_HEADERS, envelope, server_message


@pytest.mark.parametrize("mount", ["", "mounted"])
async def test_kajenn_data_rpc_uses_real_asqueel_database(tmp_path, mount):
    recipe = create_database(tmp_path / "customers.sqlite")
    (tmp_path / "index.py").write_text("""from gramlot_py_server.db.asqueel import AsqueelPage

class Page(AsqueelPage):
    def main(self, root):
        root.dbSelect(value='^.customer', table='demo.customer')
""")
    prefix = f"/{mount}" if mount else ""

    class Site(DefaultConfiguration):
        def applications_section(self, cfg):
            cfg.databases(handler_class=AsqueelDbHandler).database(code='default', source=recipe)
            cfg.applications().application(code="pages", mount=mount, app_class=Application,
                                           pages=tmp_path).request(body="raw")

    server = AsgiServer(config=Site)
    transport = httpx.ASGITransport(app=server, raise_app_exceptions=False)
    async with running_kajenn(server), httpx.AsyncClient(transport=transport, base_url="http://test" + prefix) as client:
        document = await client.get("/")
        assert document.status_code == 200
        page_id = re.search(r'"pageId":"([^"]+)"', document.text).group(1)
        source = await client.post("/gramlot/rpc", headers=RPC_HEADERS, content=envelope(page_id))
        assert "gramlot-db-select" in source.text

        async def select(**parameters):
            response = await client.post("/gramlot/rpc", headers=RPC_HEADERS,
                content=envelope(page_id, "dbSelect", {"table": "demo.customer", **parameters}, content_type="data"))
            assert response.status_code == 200
            return server_message(response.text)

        first = await select(select_id=0)
        assert first['value']['rows'] == [{'id':0, 'name':'Ada Rossi'}]
        result = await select(select_qs="mario", hiddenColumns="city")
        assert [row["city"] for row in result["value"]["rows"]] == ["Roma", "Firenze"]
        result = await select(select_qs="bianchi")
        assert result["value"]["rows"] == [{"id":3, "name":"Elena Bianchi"}]
        assert (await select(select_id=0, caption_field="city"))["value"]["caption"] == "city"
        result = await select(select_qs="", condition="$active=:flag", flag=1, limit=None)
        assert len(result["value"]["rows"]) == 6
        assert 'error' in await select(select_qs='', auxColumns='missing_column')
        async with httpx.AsyncClient(transport=transport, base_url="http://test" + prefix) as stranger:
            response = await stranger.post("/gramlot/rpc", headers=RPC_HEADERS,
                content=envelope(page_id, "dbSelect", {"table": "demo.customer", "select_id": 0}, content_type="data"))
            assert "error" in server_message(response.text)
