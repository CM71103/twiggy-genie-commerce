"""Single public Render service with a loopback-only Mastra process."""
import os
from pathlib import Path
import subprocess

import uvicorn

from commerce import import_catalogue
from dataset import official_catalogue
from storage import connect, initialize


def seed(path):
    db = connect()
    try:
        initialize(db)
        counts = (db.restaurants.count_documents({}), db.dishes.count_documents({}))
        if counts == (0, 0):
            import_catalogue(db, official_catalogue(path), only_if_empty=True)
        elif counts != (120, 3000):
            raise RuntimeError("Unexpected catalogue. Use an empty database or the official v1 catalogue.")
    finally:
        db.client.close()


def run():
    for key in ("GEMINI_API_KEY", "TWIGGY_MONGO_URI", "RENDER_EXTERNAL_HOSTNAME"):
        if not os.environ.get(key):
            raise RuntimeError(f"Missing {key}")
    port = int(os.getenv("PORT", "10000"))
    private_port = int(os.getenv("MASTRA_PORT", "8100"))
    os.environ["TWIGGY_ALLOWED_HOSTS"] = os.environ["RENDER_EXTERNAL_HOSTNAME"]
    os.environ["TWIGGY_MCP_URL"] = f"http://127.0.0.1:{port}/mcp"
    os.environ["TWIGGY_MASTRA_URL"] = f"http://127.0.0.1:{private_port}"
    seed(Path(os.getenv("TWIGGY_ARCHIVE", "catalogue.zip")))
    env = {k: v for k, v in os.environ.items() if k in {
        "PATH", "SystemRoot", "SYSTEMROOT", "GENIE_MASTRA_MODEL", "MASTRA_MIN_STEP_INTERVAL_MS"
    }}
    env.update(MASTRA_HOST="127.0.0.1", MASTRA_PORT=str(private_port), GEMINI_API_KEY=os.environ.pop("GEMINI_API_KEY"))
    if os.environ.get("NVIDIA_API_KEY"):
        env["NVIDIA_API_KEY"] = os.environ.pop("NVIDIA_API_KEY")
    agent = subprocess.Popen(["node", "mastra/server.mjs"], env=env)
    try:
        uvicorn.run("main:app", host=os.getenv("TWIGGY_BIND_ADDRESS", "0.0.0.0"), port=port)
    finally:
        agent.terminate()
        try:
            agent.wait(timeout=5)
        except subprocess.TimeoutExpired:
            agent.kill()
            agent.wait()


if __name__ == "__main__":
    run()
