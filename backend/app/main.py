import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import router as api_router
from app.core.config import settings
from app.db.session import SessionLocal
from app.rules.rules_catalog import RULES_FILE
from app.scripts.import_monsters import load_monsters
from app.scripts.import_rules import load_rules
from app.scripts.parse_monsters import MONSTERS_FILE, load_monsters_file
from app.scripts.parse_rules import load_rules_file
from app.services.llm import create_http_client, set_http_client

logger = logging.getLogger(__name__)

MAX_REQUEST_BODY_BYTES = 256 * 1024


class MaxBodySizeMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        for key, value in scope.get("headers", []):
            if key != b"content-length":
                continue
            try:
                length = int(value)
            except ValueError:
                length = None
            if length is not None and length > MAX_REQUEST_BODY_BYTES:
                response = JSONResponse(
                    status_code=413,
                    content={"detail": "Тело запроса слишком большое"},
                )
                await response(scope, receive, send)
                return
            break
        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    client = create_http_client()
    set_http_client(client)
    try:
        rows = load_rules_file(RULES_FILE)
        if not rows:
            raise RuntimeError("Каталог правил персонажа пуст")
        monsters = load_monsters_file(MONSTERS_FILE)
        if not monsters:
            raise RuntimeError("Каталог монстров пуст")
        async with SessionLocal() as db:
            created, updated, deleted = await load_rules(db, rows, prune=True)
            logger.info(
                "Каталог правил загружен: создано %s, обновлено %s, удалено %s",
                created,
                updated,
                deleted,
            )
            created, updated, deleted = await load_monsters(
                db, monsters, prune=True
            )
            logger.info(
                "Каталог монстров загружен: создано %s, обновлено %s, "
                "удалено %s",
                created,
                updated,
                deleted,
            )
        yield
    finally:
        set_http_client(None)
        await client.aclose()


app = FastAPI(title="DnD Master API", version="0.1.0", lifespan=lifespan)

if settings.cors_origin_list:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.add_middleware(MaxBodySizeMiddleware)


@app.middleware("http")
async def reject_foreign_origins(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if origin is not None:
            allowed = set(settings.cors_origin_list)
            host = request.headers.get("host")
            same_origin = bool(host) and origin in {
                f"{request.url.scheme}://{host}",
                f"http://{host}",
                f"https://{host}",
            }
            if origin not in allowed and not same_origin:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Запрос с недопустимого origin"},
                )
    return await call_next(request)


app.include_router(api_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
