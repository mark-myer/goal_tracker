import asyncio
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI

load_dotenv(override=False)
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from questlog import auth, connector
from questlog.assets import page
from questlog.database import init_db
from questlog.routers import events, gpi, habits, income, metrics, odoo, quests, streaks
from questlog.services.poller import start_scheduler, stop_scheduler


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    auth.ensure_secrets()
    events.set_event_loop(asyncio.get_running_loop())
    start_scheduler()
    manager = connector.session_manager()
    if manager:
        async with manager.run():
            yield
    else:
        yield
    stop_scheduler()


app = FastAPI(title="QuestLog", lifespan=lifespan)
app.add_middleware(auth.AuthMiddleware)

app.add_api_route("/login", auth.login_form, methods=["GET"], include_in_schema=False)
app.add_api_route("/login", auth.login_submit, methods=["POST"], include_in_schema=False)
app.add_api_route("/logout", auth.logout, methods=["GET", "POST"], include_in_schema=False)

app.include_router(quests.router)
app.include_router(metrics.router)
app.include_router(odoo.router)
app.include_router(gpi.router)
app.include_router(income.router)
app.include_router(habits.router)
app.include_router(streaks.router)
app.include_router(events.router)
app.include_router(connector.router)

app.mount("/static", StaticFiles(directory="questlog/static"), name="static")


@app.get("/")
def income_page():
    return page("income.html")


@app.get("/habits")
def habits_page():
    return page("habits.html")


@app.get("/streaks")
def streaks_page():
    return page("streaks.html")


@app.get("/board")
def quest_board_page():
    return page("index.html")


@app.get("/income-settings")
def income_settings_page():
    return page("income-settings.html")


@app.get("/new-quest")
def new_quest_page():
    return page("new-quest.html")


@app.get("/quest/{quest_id}")
def quest_detail_page(quest_id: int):
    return page("quest.html")


@app.get("/odoo-settings")
def odoo_settings_page():
    return page("odoo-settings.html")


FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
    '<text y=".9em" font-size="90">⚔️</text></svg>'
)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(content=FAVICON_SVG, media_type="image/svg+xml")


@app.get("/health")
def health():
    return {"app": "QuestLog", "status": "ok"}


# Claude connector (MCP + OAuth). Mounted last so every route above takes precedence.
_connector_app = connector.build()
if _connector_app is not None:
    app.mount("/", _connector_app)
