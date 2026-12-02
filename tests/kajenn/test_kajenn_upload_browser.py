"""Exercise the public upload queue through the Kajenn gallery command."""

import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from genro_tytx import from_tytx

from conformance_checks import free_port


@pytest.mark.skipif(not os.getenv("GRAMLOT_CHROMIUM"), reason="requires GRAMLOT_CHROMIUM and Playwright")
def test_gallery_upload_from_browser(tmp_path):
    from playwright.sync_api import expect, sync_playwright

    port = free_port()
    url = f"http://127.0.0.1:{port}/demo/pages/01-uploader/02-upload_queue"
    log = tmp_path / "gallery.log"
    with log.open("w") as stream, subprocess.Popen(
        [str(Path(sys.executable).with_name("gramlot")), "kajenn", "gallery", "--port", str(port), "--mount", "demo"],
        stdout=stream, stderr=subprocess.STDOUT, cwd=tmp_path,
    ) as process:
        try:
            with httpx.Client(timeout=2) as client:
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline:
                    assert process.poll() is None, log.read_text()
                    try:
                        if client.get(url).status_code == 200:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.1)
                else:
                    pytest.fail(log.read_text())
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.environ["GRAMLOT_CHROMIUM"])
                page = browser.new_page()
                page.goto(url)
                expect(page.locator("#upload-notice")).to_have_text("This server accepts uploads.")
                file = b"Kajenn upload queue\n"
                page.locator("#upload-demo input[type=file]").set_input_files(
                    {"name": "sample.txt", "mimeType": "text/plain", "buffer": file}
                )
                with page.expect_response(lambda response: response.url.endswith("/demo/gramlot/upload")) as sent:
                    page.get_by_role("button", name="Upload", exact=True).click()
                assert sent.value.status == 200
                outcome = from_tytx(sent.value.text())
                assert outcome["state"] == "completed" and outcome["result"]["size"] == len(file)
                expect(page.get_by_text("Last completed: sample.txt", exact=True)).to_be_visible()
                browser.close()
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
