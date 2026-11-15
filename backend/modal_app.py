"""xlang lens gateway on Modal: the FastAPI app (xl/app.py), talking to MariaDB Cloud, the Modal embedder
(embed_app.py) and the LLM (Gemini 3.8 Flash on AI Studio; Kimi on Verda with XL_PROVIDER=kimi).

  modal deploy modal_app.py
Secrets: `xlang-gemini` (GEMINI_API_KEY), `xlang-verda` (VERDA_API_KEY), `xlang-mariadb` (MDB_HOST, MDB_PORT, MDB_USER, MDB_PASSWORD, MDB_DATABASE and
MDB_CA_PEM or MDB_SSL=1), optional `xlang-exa` (EXA_API_KEY, used if it exists).
"""
import modal

app = modal.App("xlang-lens")
image = (modal.Image.debian_slim(python_version="3.12")
         .pip_install("fastapi", "httpx[http2]", "selectolax", "pymysql", "numpy", "certifi", "modal")
         .add_local_python_source("xl")
         .add_local_file("../viz/index.html", "/root/atlas.html"))  # the atlas page, served at /atlas


# optional `xlang-exa` (EXA_API_KEY): the source check searches with Exa instead of scraping DuckDuckGo
try:
    exa = [modal.Secret.from_name("xlang-exa").hydrate()]
except Exception:
    exa = []


@app.function(image=image, secrets=[modal.Secret.from_name("xlang-gemini"), modal.Secret.from_name("xlang-verda"),
                                    modal.Secret.from_name("xlang-mariadb")] + exa,
              min_containers=1, max_containers=1, scaledown_window=900,  # one container: one Wikimedia rate limiter (xl/wiki.py)
              timeout=600, region="us-east")
@modal.concurrent(max_inputs=64)
@modal.asgi_app(label="xlang")
def web():
    from xl.app import app as fastapi_app
    return fastapi_app
